"""Provider policy is centralized here, never in business code."""
import os
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.errors import ServiceError

ROOT = Path(__file__).resolve().parents[2]
APPROVED_LLM = "qwen3.7-plus-2026-05-26"
APPROVED_EMBEDDING = "qwen3.7-text-embedding-flash"
APPROVED_DIMENSIONS = 1024
APPROVED_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
APPROVED_AMAP_URL = "https://restapi.amap.com/v3"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    api_key: SecretStr
    base_url: str
    llm_model_name: str
    embedding_model_name: str
    embedding_dimensions: int
    embedding_index_version: str = Field(min_length=1, max_length=100)
    temperature: float = Field(default=0.4, ge=0.3, le=0.5)
    timeout_seconds: float = 60
    repair_attempts: int = Field(default=1, ge=0, le=1)
    total_timeout_seconds: float = Field(default=90, gt=0, le=90)
    amap_api_key: SecretStr = SecretStr("")
    amap_base_url: str = APPROVED_AMAP_URL

    @model_validator(mode="after")
    def enforce_policy(self):
        if (self.base_url.rstrip("/") != APPROVED_BASE_URL
                or self.llm_model_name != APPROVED_LLM
                or self.embedding_model_name != APPROVED_EMBEDDING):
            raise ValueError("Provider or model differs from the approved policy")
        if self.embedding_dimensions != APPROVED_DIMENSIONS:
            raise ValueError("Dimension change requires user confirmation and a DB migration")
        if self.timeout_seconds != 60:
            raise ValueError("Model request timeout must be 60 seconds")
        if self.amap_base_url.rstrip("/") != APPROVED_AMAP_URL:
            raise ValueError("Unapproved map endpoint")
        return self


def load_settings(env_file: Path | None = None) -> Settings:
    # Environment wins; dotenv values are not copied into the process environment.
    values = {**dotenv_values(env_file or ROOT / ".env"), **os.environ}
    fields = {
        "api_key": "DASHSCOPE_API_KEY", "base_url": "DASHSCOPE_BASE_URL",
        "llm_model_name": "LLM_MODEL_NAME", "embedding_model_name": "EMBEDDING_MODEL_NAME",
        "embedding_dimensions": "EMBEDDING_DIMENSIONS",
        "embedding_index_version": "EMBEDDING_INDEX_VERSION",
        "temperature": "LLM_TEMPERATURE", "timeout_seconds": "MODEL_TIMEOUT_SECONDS",
        "repair_attempts": "MODEL_REPAIR_ATTEMPTS",
        "total_timeout_seconds": "MODEL_TOTAL_TIMEOUT_SECONDS",
        "amap_api_key": "AMAP_API_KEY", "amap_base_url": "AMAP_BASE_URL",
    }
    required = list(fields)[:6]
    if any(not values.get(fields[name]) for name in required):
        raise ServiceError("CONFIGURATION_MISSING", "Missing required configuration; check .env.example")
    try:
        return Settings(**{name: values[key] for name, key in fields.items() if values.get(key) is not None})
    except ValueError:
        # Pydantic errors can contain raw input values. Do not expose those.
        raise ServiceError("CONFIGURATION_INVALID", "Configuration violates the approved model policy") from None
