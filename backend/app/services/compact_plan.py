"""仅用于生成请求的紧凑传输格式。对外和入库仍使用严格校验的 Plan。"""
import json
import re
from collections import Counter
from datetime import time
from typing import Literal

from pydantic import PrivateAttr, model_validator

from app.adapters.dashscope import StructuredResult
from app.budget_text import budget_guidance
from app.schemas import Plan, StrictObject, TripRequest
from app.adapters.maps import Place
from app.services.price_catalog import prompt_quotes, apply_catalog
from app.services.ai import JsonGenerator

FORMAT = (
    "仅按紧凑格式输出。places 中 P 编号同时是地点和地图证据，G 编号为攻略或联网检索证据。"
    "activities 每行严格11列：[天序号,kind,标题,P编号或null,start_time,end_time,duration_min,"
    "证据编号数组,简短交通说明,该活动全员费用分,估价依据]。activity_key与顺序由系统按行生成。"
    "景点费用为门票，餐食为餐费，住宿为房费，free为其他费用。"
    "daily 每行：[天序号,transport或other,全员费用分,估价依据]，每天单列交通，勿重复计费。"
    "每天覆盖游览和用餐，通常D天只需D-1晚住宿：第1至D-1天每天恰好一项stay，即使连住同一酒店也分别列房费；"
    "末日退房不列stay或房费。仅当用户明确要求另计住宿或已有住宿时例外，并在warnings说明。"
    "stay的duration_min=30仅表示入住办理。先预留全部房费、每餐和市内交通，再选付费体验。"
    "尊重指定地点、节奏、出发时间和预算。轻松节奏优先每天2至3个景点，正常3至4个，紧凑按需求增加，"
    "勿拆分同一地点为多个活动凑数量；有指定景点时优先覆盖。未安排的指定景点逐项说明实际原因。"
    "attraction第4列严禁null，必须提供places已有的P编号且名称与该地点相符；酒店和餐馆仅用于对应餐宿活动，"
    "不把它们充作景点。不重复游览同一景点，除非用户要求。没有候选的景点不得编造编号，"
    "只可在warnings提示。用餐与住宿没有对应地点用null。逐日检查时段不重叠、衔接顺路。"
    "预算是上限，不凑满。逐日核对餐次、住宿夜数、门票和市内交通；金额按全员计算，"
    "单价乘人数或间数须与合计相符。完整日安排早餐、午餐、晚餐，首末日按实际出发返程安排；"
    "酒店含早餐仅在来源适用条件明确时免单列。未含早餐、返程日正餐等必要开销时在warnings说明。"
    "预算参考额度均为整数分，仅供挑选档次，不是报价；未达到参考值先检查漏项或选择偏低，无法提升时说明原因，不虚增费用。"
    "交通建议及估价依据各尽量在12字内，保留必要换乘信息和人数。营业时间未知则提醒出发前核对，勿猜测；不虚构评分。"
    "输出只包含 activities、daily、warnings 三个字段，费用列必须是整数分。"
)
CATEGORIES = {"attraction": "ticket", "meal": "food", "stay": "stay", "free": "other"}
ActivityRow = tuple[int, Literal["attraction", "meal", "stay", "free"], str, str | None,
                    time | None, time | None, int, list[str], str, int, str]


class PlanRows(StrictObject):
    activities: list[ActivityRow]
    daily: list[tuple[int, Literal["transport", "other"], int, str]]
    warnings: list[str]
    _plan: Plan = PrivateAttr()

    @model_validator(mode="after")
    def check_plan(self):
        # 校验留在适配器的有限修复范围内。
        self._plan = self.expand()
        return self

    def repair_hint(self) -> str | None:
        if any(a.kind == "attraction" and not a.poi_id for a in self.plan.activities):
            return ("景点行缺少地点。每行 attraction 第4列必须填写 places 内与标题匹配的 P 编号，"
                    "不能为 null，也不能只写在证据数组里。无匹配时改选候选内的景点。"
                    "保留原始需求，重新返回完整且符合 Schema 的 JSON 对象。")
        timed = [activity for activity in self.plan.activities if activity.start_time is not None]
        for previous, current in zip(timed, timed[1:]):
            if previous.day_index == current.day_index and current.start_time < previous.end_time:
                return (f"第{current.day_index}天活动时段重叠：{previous.start_time:%H:%M}–{previous.end_time:%H:%M}与"
                        f"{current.start_time:%H:%M}–{current.end_time:%H:%M}。"
                        "重新规划该日，景点和用餐逐项按顺序安排，后项开始时间必须晚于或等于前项结束时间，"
                        "保留交通缓冲并重新计算每项时长。其他日期和预算也必须完整，返回完整JSON。")
        return None

    @property
    def plan(self) -> Plan:
        return self._plan

    def expand(self) -> Plan:
        order = Counter()
        activities, costs = [], []
        rows = sorted(self.activities, key=lambda row: (row[0], row[4] is None, row[4] or time.max))
        for day, kind, title, poi, start, end, minutes, refs, note, price, basis in rows:
            # 住宿没有起止时间，duration_min 是办理入住的安排时长，
            # 不能把跨日的实际住房时长传给不跨日的 Activity。
            if kind == "stay" and start is None and end is None and minutes > 1440:
                minutes = 30
            order[day] += 1
            key = f"d{day}a{order[day]}"
            activities.append(dict(day_index=day, order_index=order[day], activity_key=key,
                                   kind=kind, title=title, poi_id=poi, start_time=start, end_time=end,
                                   duration_min=minutes, evidence_ids=refs, transport_note=note))
            costs.append(dict(day_index=day, activity_key=key, category=CATEGORIES[kind],
                              amount_fen=price, basis=basis))
        for day, category, price, basis in self.daily:
            costs.append(dict(day_index=day, category=category, amount_fen=price, basis=basis))
        return Plan.model_validate(dict(activities=activities, budget_items=costs, warnings=self.warnings),
                                   strict=True)


class CompactPlanGenerator:
    def __init__(self, adapter: JsonGenerator):
        self.adapter = adapter

    async def generate(self, system: str, user: str, schema: type[Plan]) -> StructuredResult[Plan]:
        if schema is not Plan:
            raise TypeError("Only full itinerary generation supports compact rows")
        data = json.loads(user)
        original_places = [Place.model_validate(place) for place in data["places"]]
        original_evidence = data["evidence"]
        places, guides, refs = {}, {}, {}
        for i, place in enumerate(data["places"], 1):
            alias = f"P{i}"
            refs[alias] = place.pop("poi_id")
            # All candidates have already passed the same-city filter.
            place.pop("city_code")
            place["lng"] = round(place["lng"], 4)
            place["lat"] = round(place["lat"], 4)
            places[alias] = place
        for key, item in data["evidence"].items():
            if item["source_type"] in ("guide", "web"):
                alias = f"G{len(guides) + 1}"
                refs[alias] = key
                guides[alias] = [item["title"], item["snippet"]]
        guidance = budget_guidance(data["request"], system)
        targets = guidance["category_targets_fen"]
        budget_instruction = (
            f"参考总额{guidance['recommended_total_fen']}分，其中住宿{targets['stay']}分、"
            f"餐饮{targets['food']}分、门票及体验{targets['ticket_and_other']}分、"
            f"交通{targets['transport']}分。预算建议用于选择体验档次。"
            "优先按人数和间夜安排有质量的住宿、地方餐饮及有依据的体验，避免高预算仍默认廉价旅馆或漏列餐宿。"
            "若实际有依据的费用明显低于参考额度，说明原因，不得凭空抬价或重复计费。"
        )
        data.update(places=places, evidence=guides)
        if any("price_quote" in item for item in original_evidence.values()):
            aliases = {ref: alias for alias, ref in refs.items() if alias.startswith("P")}
            prices, recommendations = prompt_quotes(original_evidence, aliases, data["request"], guidance)
            for i, key in enumerate((key for key, item in original_evidence.items()
                                     if "price_quote" in item and item["price_quote"]["poi_id"] in aliases), 1):
                refs[f"C{i}"] = key
            data.update(prices=prices, recommended_prices=recommendations)
            budget_instruction += (
                "prices的C编号是[P地点,商品,类别,全员参考分,餐次,适用星期,票型关键词或报价类型]。"
                "优先从recommended_prices及prices挑选与用户需求和每日路线相符的住宿、餐饮和体验；均衡方案优先考虑recommended_prices.stay中的第一项，若符合路线和全员预算则围绕该酒店安排交通及景点；预算允许的品质住宿可高于住宿分类参考额，结合全程费用接近目标，"
                "在activity的P地点与证据数组同时使用对应P和C。全员参考价已乘人数/房间，不再乘。"
                "历史起价、人均消费均为参考，不能当作实时价格。仅安排付费体验时写具体票型，街区免费步行不能套联票。遵守餐次、适用星期及房费含餐限制。"
                "用户未明确要求省钱或免费且预算充足时，应优先安排符合日期和兴趣的本地代表性、有明确票价依据的付费体验，避免全部游览免费景点；冬季项目需提示实际开闭园日期待核验。"
            )
        result = await self.adapter.generate(
            system + FORMAT + budget_instruction, json.dumps(data, ensure_ascii=False, separators=(",", ":")), PlanRows
        )
        plan = result.value.plan
        for activity in plan.activities:
            if activity.poi_id is not None and activity.poi_id in places:
                activity.poi_id = refs[activity.poi_id]
            activity.evidence_ids = [refs.get(key, key) for key in activity.evidence_ids]
        if any("price_quote" in item for item in original_evidence.values()):
            apply_catalog(plan, TripRequest.model_validate(data["request"]), original_places,
                          original_evidence, guidance)
        # Internal compact identifiers have no meaning to the traveler.
        def expand_aliases(value):
            return re.sub(r"(?<![A-Za-z0-9])[PGC][0-9]+(?![0-9])",
                          lambda match: original_evidence.get(refs.get(match.group(), ""), {}).get(
                              "title", "资料参考"), value)
        plan.warnings = [expand_aliases(warning) for warning in plan.warnings]
        for cost in plan.budget_items:
            cost.basis = expand_aliases(cost.basis)
        # TravelAIService 随后对原始同城地点、证据、日期、时段及费用执行完整检查。
        return StructuredResult(plan, result.calls)
