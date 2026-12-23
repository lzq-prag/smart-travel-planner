"""A 档行程读取接口测试：分页、归属隔离（404 不枚举）、版本列表与详情。全部打桩 store。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import auth_store, itinerary_store


def make_user():
    return {
        "session_id": "s-1",
        "user_id": "u-1",
        "username": "alice",
        "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
        "last_login_at": None,
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TestClient(main.app)


def login(client, monkeypatch):
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: make_user())
    client.cookies.set("session", "token")


def summary():
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "title": "厦门三日",
        "city_code": "350200",
        "status": "confirmed",
        "current_revision_id": "22222222-2222-2222-2222-222222222222",
        "updated_at": "2026-12-03T10:00:00+00:00",
        "start_date": "2026-12-12",
    }


def detail():
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "title": "厦门三日",
        "city_code": "350200",
        "status": "confirmed",
        "current_revision_id": "22222222-2222-2222-2222-222222222222",
        "latest_candidate_revision_id": None,
        "request": None,
        "created_at": "2026-12-03T10:00:00+00:00",
        "updated_at": "2026-12-03T10:00:00+00:00",
    }


def revision_summary():
    return {
        "id": "22222222-2222-2222-2222-222222222222",
        "revision_no": 1,
        "status": "confirmed",
        "summary": "",
        "total_fen": 90000,
        "created_at": "2026-12-03T10:00:00+00:00",
        "is_current": True,
    }


def revision_detail():
    return {
        "id": "22222222-2222-2222-2222-222222222222",
        "revision_no": 1,
        "parent_revision_id": None,
        "status": "confirmed",
        "summary": "",
        "request": {"city_code": "350200", "days": 2, "people": 2, "budget_fen": 300000,
                    "currency": "CNY", "excluded_costs": ["intercity_transport"],
                    "preferences": [], "pace": "normal", "notes": "", "start_date": None},
        "days": [],
        "budget": {"total_fen": 0, "by_day": [], "by_category": []},
        "evidence": [],
        "warnings": [],
        "created_at": "2026-12-03T10:00:00+00:00",
    }


def test_list_itineraries_shape(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "list_itineraries", lambda u, p, ps, city, sort: ([summary()], 1))
    response = client.get("/api/v1/itineraries")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data == {"items": [summary()], "page": 1, "page_size": 20, "total": 1}


def test_list_itineraries_requires_session(client):
    assert client.get("/api/v1/itineraries").status_code == 401


def test_list_itineraries_rejects_page_size_over_limit(client, monkeypatch):
    login(client, monkeypatch)
    response = client.get("/api/v1/itineraries", params={"page_size": 99})
    assert response.status_code == 422


def test_detail_returns_for_owner(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "get_itinerary", lambda u, i: detail())
    response = client.get("/api/v1/itineraries/11111111-1111-1111-1111-111111111111")
    assert response.status_code == 200
    assert response.json()["data"]["title"] == "厦门三日"


def test_detail_404_when_not_owner(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "get_itinerary", lambda u, i: None)
    response = client.get("/api/v1/itineraries/11111111-1111-1111-1111-111111111111")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_detail_404_for_invalid_uuid(client, monkeypatch):
    login(client, monkeypatch)
    response = client.get("/api/v1/itineraries/not-a-uuid")
    assert response.status_code == 404


def test_revisions_list_shape(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "list_revisions", lambda u, i, p, ps: ([revision_summary()], 1))
    response = client.get("/api/v1/itineraries/11111111-1111-1111-1111-111111111111/revisions")
    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["is_current"] is True


def test_revisions_404_when_not_owner(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "list_revisions", lambda u, i, p, ps: None)
    response = client.get("/api/v1/itineraries/11111111-1111-1111-1111-111111111111/revisions")
    assert response.status_code == 404


def test_revision_detail_shape(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "get_revision", lambda u, i, r: revision_detail())
    response = client.get(
        "/api/v1/itineraries/11111111-1111-1111-1111-111111111111/revisions/"
        "22222222-2222-2222-2222-222222222222"
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["budget"]["total_fen"] == 0
    assert data["days"] == [] and data["evidence"] == []


def test_revision_detail_404_when_not_owner(client, monkeypatch):
    login(client, monkeypatch)
    monkeypatch.setattr(itinerary_store, "get_revision", lambda u, i, r: None)
    response = client.get(
        "/api/v1/itineraries/11111111-1111-1111-1111-111111111111/revisions/"
        "22222222-2222-2222-2222-222222222222"
    )
    assert response.status_code == 404


def test_place_photos_upgrade_only_verified_amap_host():
    photos = [
        {"title": "old", "url": "http://store.is.autonavi.com/showpic/example"},
        {"title": "secure", "url": "https://store.is.autonavi.com/showpic/another"},
        {"title": "other", "url": "http://example.org/photo.jpg"},
        {"title": "lookalike", "url": "http://store.is.autonavi.com.example.org/photo.jpg"},
    ]
    result = itinerary_store._place_of("poi", "景点", "", "350100", 119.3, 26.08, None, None, photos)
    assert result["photos"] == [
        {**photos[0], "url": "https://store.is.autonavi.com/showpic/example"},
        *photos[1:],
    ]
    assert photos[0]["url"].startswith("http://")
    assert itinerary_store._place_of("poi", "景点", "", "350100", 119.3, 26.08, None, None, None)["photos"] == []
