"""OpenAI-compatible HTTP adapter; no fallback provider or SDK retries."""
import asyncio
import json
import math
from dataclasses import dataclass
from time import perf_counter
from typing import Generic, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.budget_text import MONEY_RULE
from app.config import Settings
from app.errors import ServiceError
from app.observability import log_event, valid_token_counts

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class CallRecord:
    requested_model: str
    returned_model: str
    elapsed_seconds: float
    request_id: str | None


@dataclass(frozen=True)
class StructuredResult(Generic[T]):
    value: T
    calls: tuple[CallRecord, ...]


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    embedding_model: str
    index_version: str
    call: CallRecord


def extract_usage(data: dict) -> dict[str, int]:
    usage = data.get("usage")
    return valid_token_counts(usage) if isinstance(usage, dict) else {}


class DashScopeAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client

    async def _post(self, path: str, payload: dict, timeout: float) -> tuple[dict, CallRecord]:
        start = perf_counter()
        try:
            # Enforce wall-clock timeout, not merely socket inactivity timeout.
            response = await asyncio.wait_for(self.client.post(
                self.settings.base_url.rstrip("/") + path,
                headers={"Authorization": "Bearer " + self.settings.api_key.get_secret_value()},
                json=payload, timeout=timeout, follow_redirects=False,
            ), timeout=timeout)
        except (TimeoutError, httpx.TimeoutException):
            messages = payload.get("messages", [])
            log_event("model_timeout", endpoint=path, model=payload["model"],
                      elapsed_ms=round((perf_counter() - start) * 1000, 1),
                      prompt_chars=sum(len(message["content"]) for message in messages),
                      **({"web_search": True} if payload.get("enable_search") else {}))
            raise ServiceError("MODEL_TIMEOUT", "Model request timed out") from None
        except httpx.RequestError:
            raise ServiceError("DEPENDENCY_UNAVAILABLE", "Model service connection failed") from None
        if response.status_code >= 300:
            code = {401: "MODEL_AUTH_FAILED", 403: "MODEL_ACCESS_DENIED", 404: "MODEL_NOT_AVAILABLE",
                    429: "RATE_LIMITED"}.get(response.status_code, "MODEL_REQUEST_FAILED")
            raise ServiceError(code, "Model service rejected the request; no fallback was attempted")
        try:
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("model"), str) or not data["model"]:
                raise ValueError
        except (ValueError, TypeError):
            raise ServiceError("INVALID_PROVIDER_RESPONSE", "Missing JSON response or model provenance") from None
        usage = extract_usage(data)
        log_event("model_call", endpoint=path, model=payload["model"],
                  returned_model=data.get("model"),
                  elapsed_ms=round((perf_counter() - start) * 1000, 1), **usage,
                  **({"web_search": True} if payload.get("enable_search") else {}))
        return data, CallRecord(payload["model"], data["model"], round(perf_counter() - start, 4),
                                response.headers.get("x-request-id"))

    async def generate(self, system: str, user: str, schema: type[T]) -> StructuredResult[T]:
        if schema.__name__ in ("PlanRows", "DayEditResult"):
            system += MONEY_RULE
        messages = [
            {"role": "system", "content": system + "\n只返回 JSON 对象，必须符合此 Schema：\n"
             + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
            {"role": "user", "content": user},
        ]
        records = []
        deadline = perf_counter() + self.settings.total_timeout_seconds
        for attempt in range(self.settings.repair_attempts + 1):
            remaining = deadline - perf_counter()
            if remaining <= 0:
                raise ServiceError("MODEL_TIMEOUT", "Structured generation deadline exceeded")
            data, record = await self._post("/chat/completions", {
                "model": self.settings.llm_model_name, "messages": messages,
                "response_format": {"type": "json_object"}, "temperature": self.settings.temperature,
                # 关闭深度思考：该模型默认会先生成数千 token 的推理内容，单次调用实测 130 秒以上，
                # 超出设计文档冻结的 60 秒单次预算；关闭后同提示词约 30 秒。
                "enable_thinking": False,
            }, min(self.settings.timeout_seconds, remaining))
            records.append(record)
            content = None
            try:
                choice = data["choices"][0]
                content = choice["message"]["content"]
                if choice.get("finish_reason") != "stop" or not isinstance(content, str) or not content.strip():
                    raise ValueError
                # Strict Pydantic validation: JSON syntax is necessary, never sufficient.
                value = schema.model_validate_json(content, strict=True)
                # Share the existing repair budget and deadline with schema-specific checks.
                # On exhaustion the downstream business validator retains its original error code.
                hint = getattr(value, "repair_hint", None)
                if hint and attempt < self.settings.repair_attempts:
                    reason = hint()
                    if reason:
                        messages.append({"role": "assistant", "content": content[:24000]})
                        messages.append({"role": "user", "content": reason})
                        continue
                return StructuredResult(value, tuple(records))
            except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
                details = ""
                if isinstance(exc, ValidationError) and schema.__name__ == "PlanRows":
                    # Pydantic loc can contain model-generated field names. Only keep fixed names and numeric indexes.
                    allowed = {"activities", "daily", "warnings", "duration_min", "start_time", "end_time", "amount_fen", "basis"}
                    issues = [".".join(str(part) for part in error["loc"] if type(part) is int or part in allowed)
                              + ":" + error["type"] for error in exc.errors(include_input=False, include_context=False)[:5]]
                    log_event("model_schema_rejected", schema=schema.__name__, issues=issues)
                    if schema.__name__ == "PlanRows":
                        details = " 校验位置：" + "；".join(issues) + "。起止时间必须成对且时长精确等于分钟差；住宿时间为null。"
                if attempt == self.settings.repair_attempts:
                    raise ServiceError("INVALID_MODEL_OUTPUT", "Output failed Schema validation after limited repair") from None
                # Never log raw model text or include validation errors containing user data.
                if isinstance(content, str):
                    messages.append({"role": "assistant", "content": content[:24000]})
                messages.append({"role": "user", "content": "上次输出为空、截断或不符合 Schema。保留原始需求，重新返回完整且严格符合上述 Schema 的 JSON 对象，不要解释。" + details})
        raise AssertionError("Unreachable")

    async def embed(self, texts: list[str]) -> EmbeddingResult:
        if not texts or len(texts) > 20 or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ServiceError("VALIDATION_ERROR", "Embedding requires 1 to 20 nonempty texts")
        data, record = await self._post("/embeddings", {
            "model": self.settings.embedding_model_name, "input": texts,
            "dimensions": self.settings.embedding_dimensions, "encoding_format": "float",
        }, self.settings.timeout_seconds)
        try:
            items = data["data"]
            if not isinstance(items, list) or len(items) != len(texts):
                raise ValueError
            by_index = {}
            for item in items:
                idx = item["index"]
                vector = item["embedding"]
                if type(idx) is not int or idx < 0 or idx >= len(texts) or idx in by_index:
                    raise ValueError
                if not isinstance(vector, list) or len(vector) != self.settings.embedding_dimensions:
                    raise ServiceError("EMBEDDING_DIMENSION_MISMATCH", "Expected approved vector dimension; stop and confirm before changing schema")
                if any(type(v) not in (int, float) or not math.isfinite(v) for v in vector):
                    raise ValueError
                by_index[idx] = [float(v) for v in vector]
            vectors = [by_index[i] for i in range(len(texts))]
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ServiceError("INVALID_EMBEDDING_RESPONSE", "Invalid embedding response") from None
        return EmbeddingResult(vectors, self.settings.embedding_model_name,
                               self.settings.embedding_index_version, record)
