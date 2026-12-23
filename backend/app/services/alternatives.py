"""多方案的顺序和生成偏好仅由服务端定义。"""

ALTERNATIVE_STYLES = (
    {
        "key": "budget",
        "label": "省钱版",
        "instruction": "在满足用户需求与全部约束的前提下优先控制花费：优先免费或低价景点与餐饮、"
                       "经济型住宿，减少收费项目，但仍要保证每天活动完整、费用估算齐全。可参考预算30%至50%，按实际估算，不凑金额。",
    },
    {
        "key": "relaxed",
        "label": "轻松版",
        "instruction": "安排更宽松的节奏：每天活动数量更少、时间衔接从容、预留休息或自由活动时段，"
                       "避免过早出发和跨区奔波。可选中档住宿和地方餐馆，参考预算50%至75%，不凑金额。",
    },
    {
        "key": "comfort",
        "label": "舒适版",
        "instruction": "优先舒适体验：选择评价好、交通方便的地点与品质住宿餐饮，衔接从容，"
                       "优先选择有可核验资料且符合日期的品质酒店和特色餐饮，预算允许时优先安排用户感兴趣的付费体验，按人数、间夜数列出估价依据，参考预算75%至95%，有依据才升级，严禁凑金额。",
    },
)


def styles_for(count: int) -> tuple[dict, ...]:
    if type(count) is not int or count not in (2, 3):
        raise ValueError("Expected two or three alternatives")
    return tuple(style.copy() for style in ALTERNATIVE_STYLES[:count])
