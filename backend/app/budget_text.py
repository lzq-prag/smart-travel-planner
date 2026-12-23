"""预算汇总由结构化明细提供。仅保留模型的非汇总提示。"""
import re

MONEY_RULE = (
    "budget_fen 和所有费用均为全员人民币整数分，1元=100分。"
    "总额、人均、余款、超支与占比由程序计算，禁止在文字中复述预算或汇总金额。"
    "保留未计入的费用、天气与预约提醒。仅将带核验日期且条件匹配的资料用作价格证据，其他金额注明估算。未知价格不得冒充免费。检查住宿晚数、含早与套餐重复计费，优先服从预算上限。"
)

_SUMMARY = re.compile(
    r"(?:预算|总计|合计|总额|总费用|总花费|总开销|全程费用|人均花费|余款|结余|超支|实际花费|实际估算|全员估算)"
    r"[^。；]{0,35}(?:\d|[零一二三四五六七八九十百千万]+元)|"
    r"\d[\d,.，]*\s*(?:万|千)?元.{0,8}(?:上限|预算)|预算(?:充足|有余)"
)


def clean_warnings(items: list[str]) -> list[str]:
    result = []
    for item in items:
        if not _SUMMARY.search(item):
            result.append(item)
            continue
        for clause in re.split(r"[。；;，,](?!\d{3})", item):
            text = clause.strip()
            if text and not _SUMMARY.search(text) and not text.startswith(("符合", "占预算")):
                result.append(text)
    return list(dict.fromkeys(result))


def plan_warnings(days, plan):
    items = [item.model_dump() for item in plan.budget_items]
    notes = [w for w in plan.warnings if not w.startswith("以下项目未单列正金额")]
    for day in range(1, days + 1):
        stays = [a for a in plan.activities if a.day_index == day and a.kind == "stay"]
        if len(stays) > 1 or (day == days and stays):
            notes.append(f"第{day}天列有{'多项' if len(stays) > 1 else '末日'}住宿，请核对实际间夜及是否重复计费。")
    return clean_warnings(notes) + coverage_notes(days, items)


def coverage_notes(days: int, items: list[dict]) -> list[str]:
    """根据有金额记录的日期检查覆盖范围，费用空缺时不自动填价。"""
    if not items:
        return []
    covered = {(item["day_index"], item["category"]) for item in items if item["amount_fen"] > 0}
    missing = []
    for kind, label, end in (("stay", "住宿", days), ("food", "餐饮", days + 1),
                             ("transport", "市内交通", days + 1)):
        indices = [str(i) for i in range(1, end) if (i, kind) not in covered]
        if indices:
            missing.append("第" + "、".join(indices) + "天" + label)
    if not missing:
        return []
    return ["以下项目未单列正金额，请核对是否免费、已包含或需另付：" + "，".join(missing)]


# 规划参考额度是用户预算的分配建议，以分为单位，不是市场报价。
def budget_guidance(request: dict, system: str) -> dict:
    from app.services.alternatives import ALTERNATIVE_STYLES

    presets = (
        ("budget", 45, (35, 39, 12, 14)),
        ("relaxed", 65, (40, 34, 15, 11)),
        ("comfort", 85, (42, 33, 16, 9)),
    )
    selected = None
    for style, preset in zip(ALTERNATIVE_STYLES, presets, strict=True):
        if style["instruction"] in system:
            selected = preset
            break
    if selected is None:
        preference = request.get("notes", "")
        if "预算偏好：尽量省钱" in preference:
            selected = presets[0]
        elif "预算偏好：优先提升体验" in preference:
            selected = presets[2]
        else:
            selected = ("balanced", 80, (40, 34, 15, 11))

    style, ratio, weights = selected
    cap = int(request["budget_fen"])
    days = int(request["days"])
    people = int(request["people"])
    target = cap * ratio // 100
    categories = ("stay", "food", "ticket_and_other", "transport")
    if days == 1:
        weights = (0, weights[1] + weights[0] * 2 // 3,
                   weights[2] + weights[0] - weights[0] * 2 // 3, weights[3])
    amounts = {name: target * weight // 100 for name, weight in zip(categories, weights, strict=True)}
    amounts["transport"] += target - sum(amounts.values())
    return {
        "style": style,
        "recommended_total_fen": target,
        "unallocated_reserve_fen": cap - target,
        "category_targets_fen": amounts,
        "stay_nightly_all_rooms_fen": amounts["stay"] // (days - 1) if days > 1 else 0,
        "food_per_person_day_fen": amounts["food"] // (people * days),
    }
