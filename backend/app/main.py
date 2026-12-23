"""FastAPI 应用入口。

- 统一错误响应 {error:{code,message,details}, request_id}，错误码映射见 errors.py；
- 每个响应带 request_id，便于和日志、任务记录关联；
- /health 返回数据库、模型、地图三项依赖状态（契约见 docs/openapi.yaml HealthView）；
- 账号与会话路由见 app/api/auth.py（F00：注册/登录/登出/改密/CSRF）。
"""
import logging
import os
import time
import uuid

from dotenv import dotenv_values
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import auth, catalog, exports, itineraries, jobs, planning, routes, share_links
from app.config import ROOT
from app.db import check_database, is_configured as database_configured
from app.errors import ERROR_STATUS, ServiceError
from app.observability import ShareAccessLogFilter, elapsed_ms, log_event, redact_path
from app.main_helpers import error_response, request_id_of

FRONTEND_ORIGIN = os.environ.get("FRONTEND_ORIGIN", "http://127.0.0.1:5173")
logging.getLogger("uvicorn.access").addFilter(ShareAccessLogFilter())


def _secret_present(name: str) -> bool:
    """密钥是否已配置：进程环境优先，其次 .env。只判断存在性，不读取具体值。"""
    if os.environ.get(name):
        return True
    return bool(dotenv_values(ROOT / ".env").get(name))



def register_handlers(app: FastAPI) -> None:
    """集中注册异常处理；单独成函数便于测试复用。"""

    @app.exception_handler(ServiceError)
    async def handle_service_error(request: Request, exc: ServiceError):
        status = ERROR_STATUS.get(exc.code, 500)
        log_event("error", code=exc.code, status=status,
                  path=redact_path(request.url.path), request_id=getattr(request.state, "request_id", "-"))
        response = error_response(request, status, exc.code, str(exc), exc.details or None)
        # 429 必须带 Retry-After（设计文档 8.2）。
        if status == 429 and isinstance(exc.details, dict) and exc.details.get("retry_after"):
            response.headers["Retry-After"] = str(exc.details["retry_after"])
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        log_event("error", code="VALIDATION_ERROR", status=422,
                  path=redact_path(request.url.path), request_id=getattr(request.state, "request_id", "-"))
        # 字段级细节可以给前端定位，但不回显原始输入（可能含用户数据）。
        fields = [
            {"loc": [str(part) for part in error.get("loc", [])], "type": error.get("type", "")}
            for error in exc.errors()
        ]
        return error_response(request, 422, "VALIDATION_ERROR", "Request fields are invalid", {"fields": fields})

    # 注册基类 StarletteHTTPException：路由层的 404 与代码里主动抛的 FastAPI HTTPException
    # 都是它的子类，只注册子类会漏掉框架自己抛的 404。
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException):
        code = {401: "AUTH_REQUIRED", 403: "CSRF_REJECTED", 404: "RESOURCE_NOT_FOUND", 429: "RATE_LIMITED"}.get(
            exc.status_code, "INTERNAL_ERROR" if exc.status_code >= 500 else "VALIDATION_ERROR"
        )
        return error_response(request, exc.status_code, code, "Request failed")

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):
        # 不把异常文本返回给客户端；类型与位置写入事件日志，便于复现。
        log_event("error", code="INTERNAL_ERROR", status=500, path=redact_path(request.url.path),
                  error_type=type(exc).__name__,
                  request_id=getattr(request.state, "request_id", "-"))
        return error_response(request, 500, "INTERNAL_ERROR", "Unexpected server error")


def create_app() -> FastAPI:
    app = FastAPI(title="智能旅行规划系统 API", version="0.4.0")

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        started = time.perf_counter()
        request.state.request_id = uuid.uuid4().hex[:16]
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith("/api/v1/shared/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        log_event(
            "http",
            request_id=request.state.request_id,
            method=request.method,
            path=redact_path(request.url.path),
            status=response.status_code,
            duration_ms=elapsed_ms(started, time.perf_counter()),
        )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[FRONTEND_ORIGIN],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_handlers(app)
    app.include_router(auth.router)
    app.include_router(catalog.router)
    app.include_router(planning.router)
    app.include_router(itineraries.router)
    app.include_router(jobs.router)
    app.include_router(exports.router)
    app.include_router(routes.router)
    app.include_router(share_links.router)

    @app.get("/api/v1/health")
    async def health():
        database_ok = await check_database()
        dependencies = {
            "database": "ok" if database_ok else "down",
            "model": "ok" if _secret_present("DASHSCOPE_API_KEY") else "unconfigured",
            "map": "ok" if _secret_present("AMAP_API_KEY") else "unconfigured",
        }
        # 数据库不可用等于无法服务，返回 503；密钥缺失只降级，不阻断进程启动。
        if not database_ok:
            return JSONResponse(status_code=503, content={"status": "degraded", "dependencies": dependencies})
        healthy = dependencies["model"] == "ok" and dependencies["map"] == "ok"
        return {"status": "ok" if healthy else "degraded", "dependencies": dependencies}

    return app


app = create_app()
