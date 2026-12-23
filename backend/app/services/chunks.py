"""Build a safe persistence payload; caller supplies a DB transaction later."""
import math
from uuid import UUID

from app.adapters.dashscope import EmbeddingResult
from app.config import Settings
from app.errors import ServiceError


def chunk_payload(settings: Settings, result: EmbeddingResult, *, chunk_id: UUID,
                  document_id: UUID, city_code: str, ordinal: int, content: str, vector_index: int = 0) -> dict:
    if (result.embedding_model != settings.embedding_model_name
            or result.index_version != settings.embedding_index_version):
        raise ServiceError("EMBEDDING_INDEX_MISMATCH", "Embedding provenance differs from the active index")
    if vector_index < 0 or vector_index >= len(result.vectors):
        raise ServiceError("VALIDATION_ERROR", "Invalid embedding batch index")
    vector = result.vectors[vector_index]
    if len(vector) != settings.embedding_dimensions or any(not math.isfinite(v) for v in vector):
        raise ServiceError("EMBEDDING_DIMENSION_MISMATCH", "Cannot persist an incompatible vector")
    if len(city_code) != 6 or not city_code.isascii() or not city_code.isdigit() or ordinal < 0 or not content.strip():
        raise ServiceError("VALIDATION_ERROR", "Invalid chunk metadata")
    return {"id": chunk_id, "document_id": document_id, "city_code": city_code,
            "ordinal": ordinal, "content": content, "embedding": vector,
            "embedding_model": settings.embedding_model_name, "index_version": settings.embedding_index_version}
