"""F01 需求解析接口：POST /api/v1/requirements/parse。

契约见 docs/openapi.yaml（ParseRequest / ParsedRequirements）。
- 需要会话（GET /cities 同款 current_user 依赖）；
- 按账号 + 来源限流，15 分钟窗口 5 次调用（parse 每次都是真实模型调用，按次数计）；
- 只读解析，不创建行程、不写库，因此不要求 CSRF。
"""
import asyncio

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app import rate_limit
from app.api.auth import current_user
from app.errors import ServiceError
from app.main_helpers import envelope
from app.services.planning import parse_requirements

router = APIRouter(prefix="/api/v1", tags=["planning"])


class ParseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)


def _source(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/requirements/parse")
async def parse(body: ParseRequest, request: Request, user: dict = Depends(current_user)):
    wait = rate_limit.remaining_wait("parse", user["username"], _source(request))
    if wait:
        raise ServiceError("RATE_LIMITED", "Too many parse requests", {"retry_after": wait})

    rate_limit.hit("parse", user["username"], _source(request))
    result = await parse_requirements(body.text)
    return envelope(result.value.model_dump(mode="json"), request)
