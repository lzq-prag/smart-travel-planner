"""服务错误码与 HTTP 状态映射。

错误码的权威清单是《需求与设计文档》附录 A；新增错误码必须先登记文档，再改这里，
否则前端会拿到未定义的分支。映射规则见文档 8.1：

- 供应商侧 401/403/404 一律转成 503 配置类错误，避免前端误判为登录失效；
- 异步任务内的错误通过 GET /jobs/{id} 的 error 字段返回（HTTP 200），不在这里映射。

目前只登记 HTTP 同步返回的部分；任务内错误码（INVALID_PLAN、EDIT_SCOPE_VIOLATION、
INSUFFICIENT_POIS、MAP_UNAVAILABLE、WORKER_INTERRUPTED、EXPORT_FAILED）不参与映射。
"""


class ServiceError(Exception):
    """Only safe messages cross the adapter boundary; never provider response text."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code = code
        self.details = details or {}
        super().__init__(message)


# 与文档附录 A 的 HTTP 列一致；未登记的码按 500 处理（视为实现缺陷）。
ERROR_STATUS: dict[str, int] = {
    # 认证与会话
    "AUTH_FAILED": 401,
    "AUTH_REQUIRED": 401,
    "SESSION_EXPIRED": 401,
    "USERNAME_TAKEN": 409,
    "WEAK_PASSWORD": 422,
    "CSRF_REJECTED": 403,
    # 通用
    "RESOURCE_NOT_FOUND": 404,
    "RATE_LIMITED": 429,
    "VALIDATION_ERROR": 422,
    "IDEMPOTENCY_CONFLICT": 409,
    "VERSION_CONFLICT": 409,
    "JOB_ALREADY_RUNNING": 409,
    "REPLAN_REQUIRED": 422,
    # 导出
    "EXPORT_EXPIRED": 410,
    "EXPORT_NOT_READY": 409,
    "FORMAT_NOT_ENABLED": 422,
    # 模型与依赖
    "MODEL_TIMEOUT": 504,
    "MODEL_AUTH_FAILED": 503,
    "MODEL_ACCESS_DENIED": 503,
    "MODEL_NOT_AVAILABLE": 503,
    "MODEL_REQUEST_FAILED": 502,
    "INVALID_MODEL_OUTPUT": 502,
    "INVALID_PROVIDER_RESPONSE": 502,
    "DEPENDENCY_UNAVAILABLE": 503,
    "INVALID_EMBEDDING_RESPONSE": 502,
    "EMBEDDING_DIMENSION_MISMATCH": 500,
    "EMBEDDING_INDEX_MISMATCH": 500,
    # 配置
    "CONFIGURATION_MISSING": 503,
    "CONFIGURATION_INVALID": 503,
}
