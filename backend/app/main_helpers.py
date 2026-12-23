"""响应信封与 request_id 工具，供 main.py 与各路由共用。"""
import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from app.errors import ServiceError


def request_id_of(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def uuid_or_404(value: str) -> str:
    """路径参数不是合法 UUID 时按「资源不存在」处理，避免 500 与枚举差异。"""
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ServiceError("RESOURCE_NOT_FOUND", "Resource not found") from None
    return value


def envelope(data: Any, request: Request, warnings: list | None = None, status: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"data": data, "request_id": request_id_of(request), "warnings": warnings or []},
    )


def error_response(
    request: Request, status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}, "request_id": request_id_of(request)}
    if details:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body)
