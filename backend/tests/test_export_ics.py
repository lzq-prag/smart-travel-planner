"""iCalendar rendering and export entry points, without network access."""
import asyncio
import re
from datetime import date, datetime, time, timezone

import pytest
from fastapi.testclient import TestClient

from app import auth_store, revision_store
from app.api import exports as exports_api
from app.errors import ServiceError
from app.main import app
from app.schemas import TripRequest
from app.services import exporting


ITINERARY = "11111111-1111-1111-1111-111111111111"
REVISION = "22222222-2222-2222-2222-222222222222"
EXPORT = "33333333-3333-3333-3333-333333333333"


def sample_data(start_date=date(2026, 12, 31)):
    return {
        "id": REVISION, "title": "厦门两天行程", "city_code": "350200", "revision_no": 1, "status": "confirmed",
        "request": TripRequest(city_code="350200", start_date=start_date, days=2, people=2, budget_fen=300000),
        "activities": [
            (2, 1, "stay", "住宿", None, None, 60, None),
            (1, 2, "meal", "午餐", time(12), time(13), 60, None),
            (1, 1, "attraction", "鼓浪屿", time(9), time(11, 30), 150, "坐船前往"),
        ],
        "budget": [], "evidence": [], "warnings": [],
    }


def unfold(calendar):
    return calendar.replace("\r\n ", "").split("\r\n")


def test_ics_calendar_structure_timezone_and_order_across_year():
    calendar = exporting.render_ics(sample_data())
    assert calendar.startswith("BEGIN:VCALENDAR\r\n") and calendar.endswith("END:VCALENDAR\r\n")
    assert "\n" not in calendar.replace("\r\n", "") and "\r" not in calendar.replace("\r\n", "")
    lines = unfold(calendar)
    assert {"VERSION:2.0", "PRODID:-//Travel Planner//Itinerary//CN", "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH", "X-WR-CALNAME:厦门两天行程", "BEGIN:VTIMEZONE", "TZID:Asia/Shanghai",
            "BEGIN:STANDARD", "DTSTART:19700101T000000", "TZOFFSETFROM:+0800", "TZOFFSETTO:+0800",
            "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE"} <= set(lines)
    assert [line for line in lines if line.startswith("SUMMARY:")] == ["SUMMARY:鼓浪屿", "SUMMARY:午餐", "SUMMARY:住宿"]
    assert "DTSTART;TZID=Asia/Shanghai:20261231T090000" in lines
    assert "DTEND;TZID=Asia/Shanghai:20261231T113000" in lines
    assert "DTSTART;TZID=Asia/Shanghai:20261231T120000" in lines
    assert "DTSTART;VALUE=DATE:20270101" in lines
    assert "DTEND;VALUE=DATE:20270102" in lines
    assert "DESCRIPTION:景点 / 150 分钟\\n坐船前往" in lines
    assert lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT") == 3
    assert not any(line.startswith(("LOCATION:", "BEGIN:VALARM")) for line in lines)


@pytest.mark.parametrize("start,duration,expected_end", [
    (time(10), 30, "20261231T103000"),
    (time(10), 0, "20261231T100100"),
    (time(23, 45), 120, "20261231T235959"),
    (time(23, 59, 59), 1, "20270101T000000"),
])
def test_ics_infers_missing_end_time(start, duration, expected_end):
    data = sample_data()
    data["activities"] = [(1, 1, "free", "自由活动", start, None, duration, "")]
    lines = unfold(exporting.render_ics(data))
    assert f"DTSTART;TZID=Asia/Shanghai:20261231T{start:%H%M%S}" in lines
    assert f"DTEND;TZID=Asia/Shanghai:{expected_end}" in lines


def test_ics_escapes_text_and_folds_utf8_by_byte_length():
    data = sample_data()
    text = "逗号,分号;反斜杠\\换行\r\n" + "中文😀" * 40
    escaped = "逗号\\,分号\\;反斜杠\\\\换行\\n" + "中文😀" * 40
    data["title"] = text
    data["activities"] = [(1, 1, "free", text, None, None, 0, text)]
    calendar = exporting.render_ics(data)
    physical = calendar.split("\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in physical)
    assert any(line.startswith(" ") for line in physical)
    assert f"X-WR-CALNAME:{escaped}" in unfold(calendar)
    assert f"SUMMARY:{escaped}" in unfold(calendar)
    assert f"DESCRIPTION:自由活动 / 0 分钟\\n{escaped}" in unfold(calendar)


def test_ics_requires_departure_date():
    with pytest.raises(ServiceError) as error:
        exporting.render_ics(sample_data(None))
    assert error.value.code == "VALIDATION_ERROR"
    assert str(error.value) == "ics export requires a start date"


def test_ics_stable_unique_uids_except_timestamp():
    first, second = (unfold(exporting.render_ics(sample_data())) for _ in range(2))
    uids = [line for line in first if line.startswith("UID:")]
    assert uids == [f"UID:{REVISION}-{day}-{order}@travel-planner.local" for day, order in [(1, 1), (1, 2), (2, 1)]]
    assert len(set(uids)) == 3
    stamps = [line for line in first if line.startswith("DTSTAMP:")]
    assert len(stamps) == 3 and len(set(stamps)) == 1
    assert re.fullmatch(r"DTSTAMP:\d{8}T\d{6}Z", stamps[0])
    assert [line for line in first if not line.startswith("DTSTAMP:")] == [line for line in second if not line.startswith("DTSTAMP:")]


def test_export_ics_dispatches_to_renderer_and_publishes_utf8(monkeypatch):
    data = sample_data()
    published = []
    stages = []

    def publish(export_id, content, suffix, job_id, attempt):
        assert attempt == 1
        assert export_id == EXPORT and job_id == "test-job" and suffix == "ics"
        published.append(content)
        return f"{export_id}.{suffix}"

    monkeypatch.setattr(revision_store, "load_revision_full", lambda *args: data)
    monkeypatch.setattr(exporting, "_publish", publish)
    payload = {"export_id": EXPORT, "revision_id": REVISION, "itinerary_id": ITINERARY, "format": "ics"}
    result = asyncio.run(exporting.run_export(payload, stages.append, "owner-1", job_id="test-job"))
    assert result == {"export_id": EXPORT, "storage_key": f"{EXPORT}.ics"}
    assert stages == ["render"]
    assert published[0].decode("utf-8").startswith("BEGIN:VCALENDAR\r\n")
    assert "SUMMARY:鼓浪屿" in published[0].decode("utf-8")


def test_export_ics_without_date_does_not_publish(monkeypatch):
    monkeypatch.setattr(revision_store, "load_revision_full", lambda *args: sample_data(None))
    monkeypatch.setattr(exporting, "_publish", lambda *args: pytest.fail("Unexpected publish"))
    payload = {"export_id": EXPORT, "revision_id": REVISION, "itinerary_id": ITINERARY, "format": "ics"}
    with pytest.raises(ServiceError) as error:
        asyncio.run(exporting.run_export(payload, lambda stage: None, "owner-1", job_id="test-job"))
    assert error.value.code == "VALIDATION_ERROR"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    user = {"session_id": "s-1", "user_id": "u-1", "username": "alice",
            "created_at": datetime(2026, 12, 3, tzinfo=timezone.utc), "last_login_at": None}
    monkeypatch.setattr(auth_store, "find_session_user", lambda token_hash: user)
    with TestClient(app, headers={"Origin": "http://testserver"}) as client:
        client.cookies.set("session", "session-token")
        yield client


@pytest.mark.parametrize("fmt,expected_status", [("ics", 202), ("ics2", 422)])
def test_export_ics_api_accepts_only_supported_format(client, monkeypatch, fmt, expected_status):
    calls = []
    monkeypatch.setattr(revision_store, "enqueue_export", lambda *args: calls.append(args) or "test-job")
    token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    response = client.post(f"/api/v1/itineraries/{ITINERARY}/exports",
                           json={"revision_id": REVISION, "format": fmt},
                           headers={"X-CSRF-Token": token, "Idempotency-Key": "test-ics-key"})
    assert response.status_code == expected_status
    if fmt == "ics":
        assert calls == [("u-1", ITINERARY, REVISION, "ics", "test-ics-key")]
        assert response.json()["data"]["job_id"] == "test-job"
    else:
        assert calls == [] and response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_download_ics_preserves_crlf_content_type_and_extension(client, monkeypatch, tmp_path):
    file = tmp_path / "sample.ics"
    content = exporting.render_ics(sample_data()).encode("utf-8")
    file.write_bytes(content)
    monkeypatch.setattr(revision_store, "get_export_for_download",
                        lambda *args: {"status": "ready", "format": "ics", "storage_key": "sample.ics"})
    monkeypatch.setattr(exports_api, "resolve_path", lambda key: file)
    response = client.get(f"/api/v1/exports/{EXPORT}/download")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/calendar; charset=utf-8"
    assert f"itinerary-{EXPORT}.ics" in response.headers["content-disposition"]
    assert response.content == content
