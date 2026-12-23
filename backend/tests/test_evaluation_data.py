"""评测数据文件的结构校验。

这些 JSONL 是文档（docs/测试计划.md）与实现之间的契约：编号、分组、名额和字段
必须与《需求与设计文档》3.1、9.5 一致，否则测试计划中的统计口径无法成立。
本测试只校验数据形状，不调用模型、不访问网络。
"""
import json
import re
from pathlib import Path

import pytest

from app.schemas import TripRequest

ROOT = Path(__file__).resolve().parents[2]
PLANNING = ROOT / "evaluation" / "planning_cases.jsonl"
RETRIEVAL = ROOT / "evaluation" / "retrieval_queries.jsonl"

CORE_FIELDS = ("city_code", "days", "people", "budget_fen")


def load(path):
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


@pytest.fixture(scope="module")
def planning():
    return load(PLANNING)


@pytest.fixture(scope="module")
def retrieval():
    return load(RETRIEVAL)


def test_planning_case_counts_and_ids(planning):
    assert len(planning) == 30, "规划样例必须为 30 条"
    ids = [c["case_id"] for c in planning]
    assert len(ids) == len(set(ids)), "case_id 必须唯一"
    groups = {g: sum(1 for c in planning if c["group"] == g) for g in ("local", "no_guide", "missing", "conflict")}
    assert groups["local"] == 15, "本地城市样例 15 条"
    assert groups["no_guide"] == 10, "无攻略城市样例 10 条"
    assert groups["missing"] + groups["conflict"] == 5, "缺失或冲突需求 5 条"


def test_plan_cases_are_valid_requests(planning):
    plans = [c for c in planning if c["kind"] == "plan"]
    assert len(plans) == 25
    for case in plans:
        request = TripRequest.model_validate(case["request"])  # extra=forbid 会拒绝未知字段
        assert request.city_code == case["request"]["city_code"]
        assert case["expect"]["generatable"] is True
        assert case["expect"]["must_cover_all_days"] is True


def test_parse_cases_are_consistent(planning):
    parses = [c for c in planning if c["kind"] == "parse"]
    assert len(parses) == 5
    for case in parses:
        assert 1 <= len(case["text"]) <= 2000
        fields = case["expect"]["fields"]
        missing = set(case["expect"]["missing_fields"])
        actual_missing = {name for name in CORE_FIELDS if fields.get(name) is None}
        assert missing == actual_missing, f"{case['case_id']} 的 missing_fields 与字段实际为空不一致"
        assert set(fields) == set(CORE_FIELDS), "parse 样例必须给出四个核心字段的取值或 null"
        for conflict in case["expect"]["conflicts"]:
            assert conflict["field"] in CORE_FIELDS


def test_retrieval_queries_structure(retrieval):
    assert len(retrieval) == 37, "检索查询必须为 37 条（含双演示城市与一条宽泛查询）"
    ids = [q["query_id"] for q in retrieval]
    assert len(ids) == len(set(ids))
    for query in retrieval:
        assert len(query["city_code"]) == 6 and query["city_code"].isdigit()
        assert query["query"].strip()
        assert isinstance(query["relevant_topics"], list)
        assert query["has_relevant"] == bool(query["relevant_topics"]), "has_relevant 必须与标注一致"
        assert query["label_status"] == "final", "检索标注已按真实语料定稿"


def test_retrieval_covers_cross_city_and_empty_cases(retrieval):
    cities = {q["city_code"] for q in retrieval}
    assert "350100" in cities and len(cities) >= 5, "需覆盖本地城市与至少 4 个其他城市"
    assert any(not q["has_relevant"] for q in retrieval), "需保留无相关片段的查询用于单独统计"
    # 错城场景：本地库不得召回其他城市的主题。
    local = [q for q in retrieval if q["city_code"] == "350100"]
    assert any(not q["has_relevant"] for q in local), "本地城市需有错城污染检查样例"
    # 双演示城市都必须有正例，否则评测只能证明单城可用。
    for demo in ("350100", "350200"):
        assert any(q["city_code"] == demo and q["has_relevant"] for q in retrieval), f"{demo} 缺少正例"


def test_eval_cities_are_seeded(planning, retrieval):
    """评测样例用到的城市必须在迁移种子里置为 enabled，否则跑评测会因城市未启用而失败。"""
    seeds = "".join(
        migration.read_text(encoding="utf-8")
        for migration in sorted((ROOT / "database/migrations").glob("*.sql"))
    )
    seeded = set(re.findall(r"\('(\d{6})'", seeds))
    assert seeded, "未从迁移文件解析到城市种子"
    used = {case["request"]["city_code"] for case in planning if case["kind"] == "plan"}
    used |= {query["city_code"] for query in retrieval}
    missing = used - seeded
    assert not missing, f"以下城市出现在评测数据但未在迁移中种子化: {sorted(missing)}"
