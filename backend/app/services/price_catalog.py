"""经核验的消费参考价。地图只核验地点，报价快照单独保存。"""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from math import ceil, cos, radians, hypot
from pathlib import Path
from typing import Literal
import re

import psycopg
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator, TypeAdapter

from app.adapters.maps import Place
from app.db import database_url
from app.schemas import Activity, BudgetItem, Plan, TripRequest

DATA = Path(__file__).resolve().parents[2] / "data" / "prices"
Category = Literal["stay", "food", "ticket"]


class PriceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    city_code: str = Field(pattern=r"^\d{6}$")
    name: str
    category: Category
    unit: Literal["person", "room_night", "room_package"]
    amount_fen: int = Field(ge=0)
    currency: Literal["CNY"]
    quote_kind: Literal["from", "historical_from", "historical_regular",
                        "platform_average", "published_menu", "published_ticket", "restricted"]
    source_url: HttpUrl
    source_name: str
    checked_on: date
    conditions: str
    poi_names: tuple[str, ...] = Field(min_length=1)
    address_terms: tuple[str, ...] = ()
    season_months: tuple[int, ...] = ()
    reference_from: date | None = None
    source_date: date | None = None
    source_age_note: str = ""
    planning_enabled: bool = True
    original_amount_minor: int | None = None
    original_currency: Literal["HKD", "MOP", "TWD"] | None = None
    fx_rate: Decimal | None = None
    fx_date: date | None = None
    fx_source_url: HttpUrl | None = None
    secondary_source_url: HttpUrl | None = None
    meal_slot: Literal["breakfast", "lunch", "main"] | None = None
    weekdays: tuple[int, ...] = ()
    title_terms: tuple[str, ...] = ()
    exclusive_group: str | None = None

    @model_validator(mode="after")
    def validate_record(self):
        if self.original_currency:
            if None in (self.original_amount_minor, self.fx_rate, self.fx_date, self.fx_source_url):
                raise ValueError("Foreign currency requires auditable conversion")
            expected = int((Decimal(self.original_amount_minor) * self.fx_rate).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP))
            if expected != self.amount_fen:
                raise ValueError("Incorrect currency conversion")
        if self.planning_enabled and (self.unit == "room_package" or self.quote_kind == "restricted"):
            raise ValueError("Restricted or package price requires explicit booking conditions")
        if self.category == "stay" and self.unit not in ("room_night", "room_package"):
            raise ValueError("Accommodation has room-based units")
        if self.category != "stay" and self.unit != "person":
            raise ValueError("Admission and meals have person-based units")
        if self.category == "ticket" and not self.title_terms:
            raise ValueError("Ticket must identify the purchased product")
        if not self.conditions or not self.source_name:
            raise ValueError("Price provenance and conditions are required")
        if any(month not in range(1,13) for month in self.season_months):
            raise ValueError("Invalid season month")
        if any(day not in range(7) for day in self.weekdays):
            raise ValueError("Invalid weekday")
        return self

    def quantity(self, people: int) -> int:
        # 住宿以两人一间暂估，人数和房型需要订前确认。
        return ceil(people / 2) if self.unit == "room_night" else people


def normalize(name: str) -> str:
    return re.sub(r"[\s（）()·《》]", "", name).casefold()


def load_catalog(city_code: str) -> tuple[PriceRecord, ...]:
    if not re.fullmatch(r"\d{6}", city_code):
        return ()
    file = DATA / (city_code + ".json")
    if not file.exists():
        return ()
    records = TypeAdapter(tuple[PriceRecord, ...]).validate_json(file.read_bytes())
    if any(record.city_code != city_code for record in records) or len({r.id for r in records}) != len(records):
        raise ValueError("Price catalog city mismatch or duplicate id")
    return records


def active_records(city_code: str, today: date | None = None) -> tuple[PriceRecord, ...]:
    today = today or date.today()
    # 这里是人工核验日期的更新窗口，不是确保实际成交价有效的日期。
    return tuple(r for r in load_catalog(city_code) if r.planning_enabled
                 and 0 <= (today - r.checked_on).days <= 90)


def matches(record: PriceRecord, place: Place) -> bool:
    return place.city_code == record.city_code and normalize(place.name) in {
        normalize(name) for name in record.poi_names} and (
            not record.address_terms or any(normalize(term) in normalize(place.address) for term in record.address_terms))


def catalog_places(city_code: str) -> list[Place]:
    records = active_records(city_code)
    if not records:
        return []
    names = sorted({name for record in records for name in record.poi_names})
    with psycopg.connect(database_url()) as conn:
        rows = conn.execute(
            """select id, city_code, name, address, lng, lat from pois
               where city_code=%s and name=any(%s)
                 and fetched_at >= now() - interval '90 days'
               order by fetched_at desc""", (city_code, names)).fetchall()
    found = [Place(poi_id=str(row[0]), city_code=row[1], name=row[2],
                   address=row[3] or "", lng=float(row[4]), lat=float(row[5])) for row in rows]
    # 每条报价只绑定唯一同名地点，歧义时不使用。
    return [p for p in found if any(
        matches(record, p) and sum(matches(record, other) for other in found) == 1
        for record in records)]


def evidence_for(request: TripRequest, places: list[Place], *, today: date | None = None) -> dict[str, dict]:
    evidence = {}
    for record in active_records(request.city_code, today):
        trip_dates = [(request.start_date or today or date.today()) + timedelta(days=offset) for offset in range(request.days)]
        if record.season_months and not any(day.month in record.season_months for day in trip_dates):
            continue
        if request.start_date and record.reference_from and all(day < record.reference_from for day in trip_dates):
            continue
        matched = [p for p in places if matches(record, p)]
        if len(matched) != 1:
            continue
        if record.weekdays and request.start_date is None:
            continue
        quantity = record.quantity(request.people)
        unit_label = "间夜（两人一间暂估）" if record.unit == "room_night" else "人"
        name = record.name
        snippet = (f"{name}：参考{record.amount_fen / 100:.2f}元/{unit_label}；"
                   f"{record.source_name}，核对日期{record.checked_on}。{record.conditions}")
        snapshot = record.model_dump(mode="json")
        snapshot.update(poi_id=matched[0].poi_id, quantity=quantity,
                        total_fen=record.amount_fen * quantity)
        evidence["price:" + record.id] = {
            "source_type": "estimate", "title": name, "snippet": snippet,
            "source_url": str(record.source_url), "price_quote": snapshot,
        }
    return evidence


def prompt_quotes(evidence: dict, poi_aliases: dict[str, str], request: dict,
                  guidance: dict) -> tuple[dict[str, list], dict[str, list[str]]]:
    """将商品与对应 P 地点绑定；按分类额度挑选适合的候选，不填造价格。"""
    prices = {}
    ranked: dict[str, list[tuple[int, str]]] = {}
    room_budget = guidance["stay_nightly_all_rooms_fen"]
    meal_budget = guidance["food_per_person_day_fen"] * request["people"] // 2
    target = {"stay": room_budget, "food": meal_budget,
              "ticket": guidance["category_targets_fen"]["ticket_and_other"]}
    for key, meta in evidence.items():
        quote = meta.get("price_quote")
        if not quote or quote["poi_id"] not in poi_aliases:
            continue
        alias = f"C{len(prices)+1}"
        conditions = "、".join(quote["title_terms"]) if quote["category"] == "ticket" else quote["quote_kind"]
        prices[alias] = [poi_aliases[quote["poi_id"]], quote["name"], quote["category"],
                         quote["total_fen"], quote["meal_slot"], quote["weekdays"], conditions]
        category = quote["category"]
        if category == "stay" and request["days"] == 1:
            continue
        if quote["total_fen"] <= request["budget_fen"]:
            bucket = "breakfast" if quote["meal_slot"] == "breakfast" else category
            score = abs(target[category]-quote["total_fen"])
            if category == "stay" and guidance["style"] == "balanced" and request["days"] > 1:
                nights = request["days"]-1
                available = room_budget + guidance["unallocated_reserve_fen"] // nights
                if room_budget <= quote["total_fen"] <= available:
                    score -= request["budget_fen"]
            ranked.setdefault(bucket, []).append((score, alias))
    recommended = {category: [alias for _, alias in sorted(items)[:4 if category == "food" else 3]]
                   for category, items in ranked.items()}
    selected = {alias for aliases in recommended.values() for alias in aliases}
    return {alias: row for alias, row in prices.items() if alias in selected}, recommended


def _distance(a: Place, b: Place) -> float:
    return 111 * hypot(a.lat - b.lat, (a.lng - b.lng) * cos(radians((a.lat+b.lat)/2)))


def _eligible(quote: dict, activity, request: TripRequest) -> bool:
    if quote["category"] != {"stay":"stay", "meal":"food", "attraction":"ticket"}.get(activity.kind):
        return False
    if quote["category"] == "stay":
        return activity.day_index < request.days
    if quote["category"] == "ticket":
        day = (request.start_date or date.today()) + timedelta(days=activity.day_index-1)
        if quote.get("season_months") and day.month not in quote["season_months"]:
            return False
        if request.start_date and quote.get("reference_from") and day < date.fromisoformat(quote["reference_from"]):
            return False
        return any(term in activity.title for term in quote["title_terms"])
    if quote["weekdays"]:
        if request.start_date is None or (request.start_date + timedelta(days=activity.day_index-1)).weekday() not in quote["weekdays"]:
            return False
    if not activity.start_time:
        return False
    hour = activity.start_time.hour + activity.start_time.minute / 60
    slot = quote["meal_slot"]
    return (slot == "breakfast" and hour < 10.5) or (slot == "lunch" and 11 <= hour < 14) or (
        slot == "main" and 10.5 <= hour < 21)


def apply_catalog(plan: Plan, request: TripRequest, places: list[Place], evidence: dict,
                  guidance: dict) -> None:
    """按实际餐宿/票务绑定目录价；对未指定地点的通用活动按距离与预算选择。"""
    priced = {key: meta["price_quote"] for key, meta in evidence.items() if "price_quote" in meta}
    if not priced:
        return
    by_poi = {p.poi_id:p for p in places}
    costs = {a.activity_key: [b for b in plan.budget_items if b.activity_key == a.activity_key]
             for a in plan.activities}
    targets = guidance["category_targets_fen"]
    total = sum(b.amount_fen for b in plan.budget_items)
    food_count = max(1, sum(a.kind == "meal" for a in plan.activities))
    planned_stays = max(1, request.days - 1)
    category_target = {"stay": targets["stay"] // planned_stays,
                       "food": targets["food"] // food_count, "ticket": targets["ticket_and_other"]}
    user_text = " ".join([request.notes, *request.preferences])
    # 明确指定住宿宗教饮食过敏以及饮食限制时，不替用户换地点。
    flexible = not any(word in user_text for word in ("指定","必须","不要换","过敏","清真","素食","不吃","忌口","自带","已订","已预订","酒店"))
    def requested(quote):
        return any(normalize(name) in normalize(user_text) for name in quote["poi_names"]) or (
            normalize(quote["name"]) in normalize(user_text))

    def replace_provider(activity, cost, key, quote):
        nonlocal total
        total += quote["total_fen"] - cost.amount_fen
        activity.poi_id = quote["poi_id"]
        activity.title = quote["name"] + ("住宿" if activity.kind == "stay" else "特色餐饮")
        activity.evidence_ids = [key]
        activity.transport_note = "核对与当日相邻活动的交通"
        cost.amount_fen = quote["total_fen"]
        cost.basis = (f"价格库参考：{quote['amount_fen']/100:.2f}元×{quote['quantity']}"
                      + ("间（两人一间暂估）" if quote["unit"] == "room_night" else "人")
                      + "；请下单前核对")

    selected_lodging = None
    selected_ticket_groups = set()
    fixed_stays = {a.poi_id for a in plan.activities if a.kind == "stay" and a.poi_id}
    for a in plan.activities:
        prior_refs = set(a.evidence_ids)
        a.evidence_ids = [ref for ref in a.evidence_ids if ref not in priced]
        item_list = costs[a.activity_key]
        if len(item_list) != 1:
            continue
        cost = item_list[0]
        options = [(key,q) for key,q in priced.items() if q["poi_id"] in by_poi and _eligible(q,a,request)
                   and q["category"] == cost.category]
        matching = [(key,q) for key,q in options if q["poi_id"] == a.poi_id]
        if not matching and a.poi_id is None and a.kind in ("meal","stay") and flexible:
            # 只为完全通用的无地点安排补足真实地点。模型明确命名的店不替换。
            generic = (a.kind == "stay" and bool(re.fullmatch(
                r"(?:入住|返回|就近|附近|市区|鼓楼区|台江区|三坊七巷附近|经济型|舒适型|中档|品质|高档|酒店|住宿|休息|办理入住|安排|入住手续|一晚|过夜|自由)+",
                a.title)) and any(word in a.title for word in ("酒店", "住宿")))
            generic = generic or (a.kind == "meal" and bool(re.fullmatch(
                r"(?:就近|附近|市区|当地|特色|福州|简单|闽菜|自由|酒店|用餐|享用|安排|早餐|午餐|晚餐|用餐|餐饮|小吃|餐厅|美食|午饭|晚饭|早饭|地道|选择|社区|在|吃)+", a.title)))
            if generic:
                adjacent = [b for b in plan.activities if b.day_index == a.day_index and b.poi_id in by_poi]
                anchor = min(adjacent,key=lambda b:abs(b.order_index-a.order_index),default=None)
                nearby = [(key,q) for key,q in options if anchor and
                          _distance(by_poi[anchor.poi_id],by_poi[q["poi_id"]]) <= (3 if a.kind=="stay" else 1.5)]
                if a.kind == "stay" and fixed_stays:
                    nearby = [(key,q) for key,q in nearby if q["poi_id"] in fixed_stays and len(fixed_stays)==1]
                matching = nearby
        if a.kind == "stay" and a.poi_id is None and selected_lodging:
            matching = [(key,q) for key,q in matching if q["poi_id"] == selected_lodging]
        if not matching:
            continue
        matching.sort(key=lambda pair: (pair[0] not in prior_refs,
                    abs(pair[1]["total_fen"]-category_target.get(cost.category,0)),pair[0]))
        key, quote = matching[0]
        if quote["category"] == "ticket":
            group = quote["exclusive_group"] or key
            if key in selected_ticket_groups or (group == "minjiang_cruise" and group in selected_ticket_groups):
                plan.warnings.append("同一项目可能涉及重复购票，请核对票种。")
                continue
            if group == "sanfang" and (("price:ticket_sanfang" in selected_ticket_groups) or
                                       (key == "price:ticket_sanfang" and group in selected_ticket_groups)):
                plan.warnings.append("三坊七巷联票与单票可能重复，请核对包含项目。")
                continue
            selected_ticket_groups.update((key, group))
        changed = total - cost.amount_fen + quote["total_fen"]
        if changed > request.budget_fen and changed > total and a.poi_id != quote["poi_id"]:
            continue
        total = changed
        if a.poi_id is None:
            a.poi_id = quote["poi_id"]
            a.title = quote["name"] + ("入住" if a.kind == "stay" else "用餐")
        a.evidence_ids.append(key)
        cost.amount_fen = quote["total_fen"]
        cost.basis = (f"价格库参考：{quote['amount_fen']/100:.2f}元×{quote['quantity']}"
                      + ("间（两人一间暂估）" if quote["unit"]=="room_night" else "人")
                      + "；请下单前核对")
        if a.kind == "stay":
            selected_lodging = quote["poi_id"]
    # If a multi-day itinerary has already chosen a verified hotel, reuse it for omitted
    # nights when the traveler has not asked for separate lodging. Reserve the actual
    # sourced cost before the budget rebalance below.
    if flexible and request.days > 1 and selected_lodging and len(fixed_stays) <= 1:
        lodging = next(((key,q) for key,q in priced.items()
                        if q["poi_id"] == selected_lodging and q["category"] == "stay"), None)
        if lodging:
            key, quote = lodging
            for day in range(1, request.days):
                if any(a.kind == "stay" and a.day_index == day for a in plan.activities):
                    continue
                orders = [a.order_index for a in plan.activities if a.day_index == day]
                if not orders:
                    continue
                order = max(orders) + 1
                activity_key = f"d{day}a{order}"
                if any(a.activity_key == activity_key for a in plan.activities):
                    continue
                plan.activities.append(Activity(activity_key=activity_key, day_index=day,
                    order_index=order, kind="stay", title=quote["name"]+"住宿", poi_id=quote["poi_id"],
                    duration_min=30, evidence_ids=[key], transport_note="沿用已选住宿，核对返程交通"))
                plan.budget_items.append(BudgetItem(day_index=day, activity_key=activity_key,
                    category="stay", amount_fen=quote["total_fen"],
                    basis=f"价格库参考：{quote['amount_fen']/100:.2f}元×{quote['quantity']}间（两人一间暂估）；请下单前核对"))
                total += quote["total_fen"]
            plan.activities.sort(key=lambda a: (a.day_index, a.order_index))
    # When verified prices exceed the model estimate, choose eligible nearby
    # providers before rejecting the plan. Source amounts are never reduced.
    if flexible and total > request.budget_fen:
        stays = [a for a in plan.activities if a.kind == "stay"]
        stay_costs = [next((b for b in plan.budget_items if b.activity_key == a.activity_key
                           and b.category == "stay"), None) for a in stays]
        if stays and len({a.poi_id for a in stays}) == 1 and all(stay_costs):
            old = next((priced[ref] for ref in stays[0].evidence_ids if ref in priced), None)
            if old and not requested(old):
                cheaper = [(key, q) for key, q in priced.items() if q["category"] == "stay"
                           and q["total_fen"] < min(b.amount_fen for b in stay_costs)
                           and _distance(by_poi[old["poi_id"]], by_poi[q["poi_id"]]) <= 3
                           and all(_eligible(q, a, request) for a in stays)]
                if cheaper:
                    key, quote = min(cheaper, key=lambda pair: pair[1]["total_fen"])
                    for activity, cost in zip(stays, stay_costs, strict=True):
                        replace_provider(activity, cost, key, quote)
        for activity in plan.activities:
            if total <= request.budget_fen:
                break
            if activity.kind != "meal" or activity.poi_id not in by_poi:
                continue
            cost = next((b for b in plan.budget_items if b.activity_key == activity.activity_key
                         and b.category == "food"), None)
            old = next((priced[ref] for ref in activity.evidence_ids if ref in priced), None)
            if not cost or not old or requested(old):
                continue
            cheaper = [(key, q) for key, q in priced.items() if q["category"] == "food"
                       and q["total_fen"] < cost.amount_fen and _eligible(q, activity, request)
                       and _distance(by_poi[activity.poi_id], by_poi[q["poi_id"]]) <= 1.5]
            if cheaper:
                key, quote = min(cheaper, key=lambda pair: pair[1]["total_fen"])
                replace_provider(activity, cost, key, quote)
    # Comfort plans may prefer a higher-quality, sourced accommodation and one
    # local signature meal. Only swap model-selected priced providers when the
    # user did not request a named provider and the replacement is nearby.
    if flexible and guidance["style"] == "comfort" and total < guidance["recommended_total_fen"]:
        stays = [a for a in plan.activities if a.kind == "stay" and a.day_index < request.days]
        if len(stays) == request.days - 1 and len({a.poi_id for a in stays}) == 1 and stays:
            old = next((priced[ref] for ref in stays[0].evidence_ids if ref in priced), None)
            stay_costs = [next((b for b in plan.budget_items if b.activity_key == a.activity_key and b.category=="stay"),None)
                          for a in stays]
            if old and not requested(old) and all(b and b.amount_fen == old["total_fen"] for b in stay_costs):
                quality = [(key,q) for key,q in priced.items() if q["category"] == "stay" and
                           old["total_fen"] < q["total_fen"] <= category_target["stay"] and
                           _distance(by_poi[old["poi_id"]], by_poi[q["poi_id"]]) <= 3 and
                           total + (q["total_fen"]-old["total_fen"])*len(stays) <= request.budget_fen]
                if quality:
                    key, quote = max(quality, key=lambda pair: pair[1]["total_fen"])
                    for activity,cost in zip(stays,stay_costs,strict=True):
                        replace_provider(activity,cost,key,quote)
        # A single local signature meal is a meaningful experience upgrade.
        # Don't repeat an already selected high-end restaurant or touch user-specified eateries.
        if total < guidance["recommended_total_fen"] and not any(
                b.category == "food" and b.amount_fen >= 50000 for b in plan.budget_items):
            options = []
            for activity in plan.activities:
                if activity.kind != "meal" or activity.poi_id not in by_poi or not activity.start_time:
                    continue
                if activity.start_time.hour < 11:
                    continue
                old = next((priced[ref] for ref in activity.evidence_ids if ref in priced),None)
                cost = next((b for b in plan.budget_items if b.activity_key == activity.activity_key and b.category=="food"),None)
                if not old or not cost or requested(old):
                    continue
                for key,quote in priced.items():
                    if (quote["category"] == "food" and quote["meal_slot"] == "main" and
                            quote["total_fen"] >= 50000 and quote["total_fen"] > cost.amount_fen and
                            quote["poi_id"] != activity.poi_id and _eligible(quote,activity,request) and
                            _distance(by_poi[activity.poi_id],by_poi[quote["poi_id"]]) <= 1.5 and
                            total-cost.amount_fen+quote["total_fen"] <= request.budget_fen):
                        options.append((activity,cost,key,quote))
            if options:
                activity,cost,key,quote = min(options,key=lambda entry: (
                    abs(guidance["recommended_total_fen"]-total+entry[1].amount_fen-entry[3]["total_fen"]),
                    entry[0].day_index,entry[0].order_index))
                replace_provider(activity,cost,key,quote)
    if any(ref in priced for a in plan.activities for ref in a.evidence_ids):
        plan.warnings.append("价格库包含历史起价、平台人均及公开票价参考，非指定入住日即时成交价；请核对库存、早餐、税费和门票优惠条件。")
