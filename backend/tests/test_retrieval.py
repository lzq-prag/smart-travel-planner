"""F02 查询改写与城市目录接口测试（不访问网络与数据库）。"""
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store
from app.api import catalog
from app.services.retrieval import load_rules, rewrite_query

RULES = {
    "global_rules": [{"triggers": ["拍照"], "keywords": ["打卡"]}],
    "destinations": {
        "福州": {"rules": [{"triggers": ["小吃", "美食"], "keywords": ["鱼丸", "肉燕"]}]},
        "大理": {"rules": [{"triggers": ["日落"], "keywords": ["洱海"]}]},
    },
}


def test_rewrite_appends_city_keywords():
    rewritten, keywords = rewrite_query("福州有什么小吃", "福州市", RULES)
    assert keywords == ("鱼丸", "肉燕")
    assert rewritten.startswith("福州有什么小吃")
    assert "鱼丸" in rewritten


def test_rewrite_uses_global_rules():
    rewritten, keywords = rewrite_query("哪里适合拍照", "厦门市", RULES)
    assert keywords == ("打卡",)
    assert "打卡" in rewritten


def test_rewrite_keeps_query_when_no_trigger():
    rewritten, keywords = rewrite_query("福州三坊七巷开放时间", "福州市", RULES)
    assert rewritten == "福州三坊七巷开放时间"
    assert keywords == ()


def test_rewrite_matches_long_city_name():
    """cities 里是「大理白族自治州」，规则键是「大理」，要能匹配上。"""
    rewritten, keywords = rewrite_query("大理看日落", "大理白族自治州", RULES)
    assert keywords == ("洱海",)


def test_rules_file_covers_demo_cities():
    rules = load_rules(str(load_rules.__wrapped__.__globals__["RULES_PATH"]))
    for city in ("福州", "厦门", "西安", "成都", "大理", "三亚", "北京"):
        assert city in rules["destinations"], f"{city} 缺少改写规则"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TestClient(main.app)


def login(client, monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setattr(
        auth_store,
        "find_session_user",
        lambda token_hash: {
            "session_id": "s-1",
            "user_id": "u-1",
            "username": "alice",
            "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
            "last_login_at": None,
        },
    )
    client.cookies.set("session", "token")


def test_cities_requires_session(client):
    response = client.get("/api/v1/cities")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_cities_reports_has_local_guides(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(
        catalog,
        "fetch_cities",
        lambda: [("350100", "福州市", True, True), ("350500", "泉州市", True, False)],
    )
    response = client.get("/api/v1/cities")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data == [
        {"code": "350100", "name": "福州市", "has_local_guides": True, "enabled": True},
        {"code": "350500", "name": "泉州市", "has_local_guides": False, "enabled": True},
    ]
