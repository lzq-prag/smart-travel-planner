from app.budget_text import clean_warnings


def test_historical_summary():
    assert clean_warnings(["预算总计约9.4万元（含住宿），远低于50万元上限，符合经济型偏好。",
                           "有雨，携带雨具", "未含早餐", "门票50元以现场为准"]) == [
        "有雨，携带雨具", "未含早餐", "门票50元以现场为准"]


def test_mixed_warning():
    assert clean_warnings(["合计 ¥5,000，未含往返车票。"]) == ["未含往返车票"]
    assert clean_warnings(["实际估算约19.4万元，提前预约景点。", "G3 提示需核实"]) == ["提前预约景点", "G3 提示需核实"]


def test_coverage_and_amounts():
    from app.budget_text import coverage_notes
    from app.itinerary_store import _build_budget

    budget = _build_budget([(i, day, kind, price, "", None, None)
                            for i, (day, kind, price) in enumerate([
                                (1, "stay", 40000), (1, "food", 49000), (1, "transport", 7000)])])
    total = budget["total_fen"]
    assert total == 96000 and total // 2 == 48000
    assert 500000 - total == 404000 and total * 100 / 500000 == 19.2
    assert not coverage_notes(1, budget["items"])
    note, = coverage_notes(2, budget["items"])
    assert "第2天餐饮" in note and "第2天市内交通" in note and "住宿" not in note



def test_category_targets_are_allocation_not_prices():
    from app.budget_text import budget_guidance
    from app.services.alternatives import styles_for

    request = {"budget_fen": 500000, "days": 3, "people": 2}
    for style, expected in zip(styles_for(3), (225000, 325000, 425000), strict=True):
        guide = budget_guidance(request, "rules " + style["instruction"])
        assert guide["recommended_total_fen"] == expected
        assert guide["unallocated_reserve_fen"] + expected == 500000
        assert sum(guide["category_targets_fen"].values()) == expected
        assert guide["stay_nightly_all_rooms_fen"] == guide["category_targets_fen"]["stay"] // 2
    preferred = budget_guidance(dict(request, notes="预算偏好：优先提升体验", days=1), "rules")
    assert preferred["recommended_total_fen"] == 425000
    assert preferred["category_targets_fen"]["stay"] == 0
    assert sum(preferred["category_targets_fen"].values()) == 425000



def test_balanced_single_plan_uses_larger_reference_allocation():
    from app.budget_text import budget_guidance
    guide = budget_guidance({"budget_fen":500000,"days":2,"people":2}, "")
    assert guide["recommended_total_fen"] == 400000
    assert guide["stay_nightly_all_rooms_fen"] == 160000
    assert guide["unallocated_reserve_fen"] == 100000
