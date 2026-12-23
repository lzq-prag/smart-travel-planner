import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from app.adapters import dashscope
from app.adapters.dashscope import DashScopeAdapter, extract_usage
from app.config import (APPROVED_BASE_URL, APPROVED_DIMENSIONS, APPROVED_EMBEDDING,
                        APPROVED_LLM, ROOT, Settings, load_settings)
from app.errors import ServiceError
from app.services.chunks import chunk_payload


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int


@pytest.fixture
def settings():
    return Settings(api_key="test-placeholder", base_url=APPROVED_BASE_URL,
                    llm_model_name=APPROVED_LLM, embedding_model_name=APPROVED_EMBEDDING,
                    embedding_dimensions=APPROVED_DIMENSIONS, embedding_index_version="test-v1")


def chat(content, model=APPROVED_LLM):
    return {"model": model, "choices": [{"finish_reason": "stop", "message": {"content": content}}]}


def test_exact_request_and_single_schema_repair(settings):
    requests = []
    def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert str(request.url) == APPROVED_BASE_URL + "/chat/completions"
        assert payload["model"] == APPROVED_LLM
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["temperature"] == 0.4
        assert "JSON" in payload["messages"][0]["content"]
        return httpx.Response(200, json=chat('{"days":"3"}' if len(requests) == 1 else '{"days":3}'))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DashScopeAdapter(settings, client).generate("test", "需求", Answer)
    result = asyncio.run(run())
    assert result.value.days == 3 and len(requests) == len(result.calls) == 2
    assert requests[1]["messages"][-2]["role"] == "assistant"


@pytest.mark.parametrize("content", ['not JSON', '{}', '{"days":3,"unexpected":true}', '[1,2]'])
def test_repair_exhaustion_stops_after_two_calls(settings, content):
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(200, json=chat(content))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await DashScopeAdapter(settings, client).generate("test", "需求", Answer)
    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "INVALID_MODEL_OUTPUT" and count == 2


def test_timeout_is_safe_and_does_not_retry(settings):
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        raise httpx.ReadTimeout("secret-provider-text", request=request)
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await DashScopeAdapter(settings, client).generate("test", "需求", Answer)
    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "MODEL_TIMEOUT" and count == 1
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("status,code", [(401, "MODEL_AUTH_FAILED"), (404, "MODEL_NOT_AVAILABLE"),
                                         (429, "RATE_LIMITED"), (500, "MODEL_REQUEST_FAILED")])
def test_no_fallback_and_no_raw_error_exposure(settings, status, code):
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(status, text="secret-provider-error")
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await DashScopeAdapter(settings, client).embed(["攻略"])
    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == code and count == 1
    assert "secret" not in str(error.value)


def test_embedding_order_dimensions_and_provenance(settings):
    def handler(request):
        payload = json.loads(request.content)
        assert payload == {"model": APPROVED_EMBEDDING, "input": ["甲", "乙"],
                           "dimensions": 1024, "encoding_format": "float"}
        return httpx.Response(200, json={"model": APPROVED_EMBEDDING, "data": [
            {"index": 1, "embedding": [0.2] * 1024}, {"index": 0, "embedding": [0.1] * 1024}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DashScopeAdapter(settings, client).embed(["甲", "乙"])
    result = asyncio.run(run())
    assert result.vectors[0][0] == 0.1 and result.vectors[1][0] == 0.2
    payload = chunk_payload(settings, result, chunk_id=uuid4(), document_id=uuid4(),
                            city_code="350100", ordinal=0, content="甲")
    assert payload["embedding_model"] == APPROVED_EMBEDDING
    assert payload["index_version"] == "test-v1" and len(payload["embedding"]) == 1024
    assert "vector(1024)" in (ROOT / "database/migrations/001_knowledge_base.sql").read_text(encoding="utf-8")


def test_wrong_embedding_dimension_stops(settings):
    async def run():
        handler = lambda request: httpx.Response(200, json={"model": APPROVED_EMBEDDING,
                    "data": [{"index": 0, "embedding": [0.1] * 768}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await DashScopeAdapter(settings, client).embed(["攻略"])
    with pytest.raises(ServiceError) as error:
        asyncio.run(run())
    assert error.value.code == "EMBEDDING_DIMENSION_MISMATCH"


@pytest.mark.parametrize("field,value", [("embedding_dimensions", 768), ("llm_model_name", "other"),
                                        ("base_url", "https://other.example/v1"), ("timeout_seconds", 30)])
def test_policy_rejects_unauthorized_changes(settings, field, value):
    values = settings.model_dump()
    values[field] = value
    with pytest.raises(ValidationError):
        Settings(**values)


def test_env_configuration_error_redacts_input(tmp_path, monkeypatch):
    # A present process key must not appear in error messages or evidence.
    monkeypatch.setenv("DASHSCOPE_API_KEY", "not-a-real-secret")
    env = tmp_path / ".env"
    env.write_text(
        (ROOT / ".env.example").read_text(encoding="utf-8").replace("EMBEDDING_DIMENSIONS=1024", "EMBEDDING_DIMENSIONS=768"),
        encoding="utf-8",
    )
    with pytest.raises(ServiceError) as error:
        load_settings(env)
    assert error.value.code == "CONFIGURATION_INVALID"
    assert "not-a-real-secret" not in str(error.value)


@pytest.mark.parametrize("data,expected", [
    ({"usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}},
     {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}),
    ({"usage": {"prompt_tokens": 8, "total_tokens": 8}}, {"prompt_tokens": 8, "total_tokens": 8}),
    ({"usage": {"total_tokens": 9}}, {"total_tokens": 9}),
    ({}, {}),
    ({"usage": None}, {}),
    ({"usage": [10, 4, 14]}, {}),
    ({"usage": "10"}, {}),
    ({"usage": {"prompt_tokens": True, "completion_tokens": -1, "total_tokens": "5"}}, {}),
    ({"usage": {"prompt_tokens": 0, "completion_tokens": 2.0, "total_tokens": None, "extra_tokens": 80}},
     {"prompt_tokens": 0}),
])
def test_extract_usage_keeps_only_supplied_nonnegative_integers(data, expected):
    assert extract_usage(data) == expected


@pytest.mark.parametrize("extra,expected", [
    ({"usage": {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20}},
     {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20}),
    ({}, {}),
    ({"usage": {"prompt_tokens": True, "total_tokens": 0, "extra_tokens": 5}}, {"total_tokens": 0}),
])
def test_chat_logs_only_valid_usage_fields(settings, monkeypatch, extra, expected):
    events = []
    monkeypatch.setattr(dashscope, "log_event", lambda event, **fields: events.append((event, fields)))

    async def run():
        handler = lambda request: httpx.Response(200, json={**chat('{"days":3}'), **extra})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DashScopeAdapter(settings, client).generate("test", "需求", Answer)

    result = asyncio.run(run())
    assert result.value.days == 3 and len(result.calls) == 1
    assert len(events) == 1
    event, fields = events[0]
    assert event == "model_call"
    assert fields.pop("elapsed_ms") >= 0
    assert fields == {"endpoint": "/chat/completions", "model": APPROVED_LLM,
                      "returned_model": APPROVED_LLM, **expected}


def test_embedding_logs_partial_usage_without_inventing_completion_tokens(settings, monkeypatch):
    events = []
    monkeypatch.setattr(dashscope, "log_event", lambda event, **fields: events.append((event, fields)))

    async def run():
        handler = lambda request: httpx.Response(200, json={
            "model": APPROVED_EMBEDDING, "data": [{"index": 0, "embedding": [0.1] * 1024}],
            "usage": {"prompt_tokens": 18, "total_tokens": 18}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DashScopeAdapter(settings, client).embed(["攻略"])

    result = asyncio.run(run())
    assert len(result.vectors[0]) == 1024
    assert len(events) == 1
    event, fields = events[0]
    assert event == "model_call"
    assert fields.pop("elapsed_ms") >= 0
    assert fields == {"endpoint": "/embeddings", "model": APPROVED_EMBEDDING,
                      "returned_model": APPROVED_EMBEDDING, "prompt_tokens": 18, "total_tokens": 18}


def test_schema_repair_logs_each_actual_model_call(settings, monkeypatch):
    events = []
    monkeypatch.setattr(dashscope, "log_event", lambda event, **fields: events.append((event, fields)))
    responses = iter([
        {**chat('{"days":"3"}'), "usage": {"total_tokens": 12}},
        {**chat('{"days":3}'), "usage": {"total_tokens": 19}},
    ])

    async def run():
        handler = lambda request: httpx.Response(200, json=next(responses))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DashScopeAdapter(settings, client).generate("test", "需求", Answer)

    result = asyncio.run(run())
    assert result.value.days == 3 and len(result.calls) == 2
    assert [(event, fields["total_tokens"]) for event, fields in events] == [
        ("model_call", 12), ("model_call", 19)]
