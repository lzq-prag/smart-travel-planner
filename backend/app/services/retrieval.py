"""F02 检索服务：查询改写 + 同城向量召回。

三条过滤缺一不可（这是「城市隔离」和「不召回归档语料」的实现）：
1. `chunks.city_code = 目标城市`；
2. `documents.status = 'active'`（内容更新后旧文档会归档，不能重复召回）；
3. `embedding_model` 与 `index_version` 与当前配置一致（混用索引会让距离失去意义）。
"""
import asyncio
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx
import psycopg

from app.adapters.dashscope import DashScopeAdapter
from app.config import ROOT, load_settings
from app.db import database_url

RULES_PATH = ROOT / "backend" / "data" / "retrieval_rules.json"


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document_title: str
    content: str
    distance: float
    evidence_id: str


@dataclass(frozen=True)
class RetrievalResult:
    city_code: str
    query: str
    rewritten_query: str
    matched_keywords: tuple[str, ...]
    chunks: tuple[RetrievedChunk, ...]

    @property
    def is_empty(self) -> bool:
        return not self.chunks


@lru_cache(maxsize=1)
def load_rules(path: str | None = None) -> dict:
    target = Path(path) if path else RULES_PATH
    if not target.exists():
        return {"global_rules": [], "destinations": {}}
    return json.loads(target.read_text(encoding="utf-8"))


def _match(city_name: str, destinations: dict) -> list[dict]:
    """城市名可能带后缀（大理白族自治州 / 福州市），按前缀匹配规则键。"""
    rules = []
    for key, block in destinations.items():
        if city_name.startswith(key) or key.startswith(city_name):
            rules.extend(block.get("rules", []))
    return rules


def rewrite_query(query: str, city_name: str, rules: dict | None = None) -> tuple[str, tuple[str, ...]]:
    """命中触发词时追加关键词：读的是语料里真实出现的词，不引入外部知识。"""
    rules = rules or load_rules()
    matched: list[str] = []
    for rule in list(rules.get("global_rules", [])) + _match(city_name, rules.get("destinations", {})):
        if any(trigger in query for trigger in rule.get("triggers", [])):
            matched.extend(rule.get("keywords", []))
    # 去重且保持顺序
    unique = tuple(dict.fromkeys(matched))
    if not unique:
        return query, ()
    return f"{query} {' '.join(unique)}", unique


def _city_name(city_code: str) -> str:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select name from cities where code = %s", (city_code,))
        row = cur.fetchone()
    return row[0] if row else ""


def _query_chunks(city_code: str, vector: str, model: str, index_version: str, limit: int) -> list[tuple]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select c.id, c.document_id, d.title, c.content,
                      round((c.embedding <-> %s::vector)::numeric, 4) as distance
               from chunks c
               join documents d on d.id = c.document_id
               where c.city_code = %s
                 and d.status = 'active'
                 and c.embedding_model = %s
                 and c.index_version = %s
               order by c.embedding <-> %s::vector
               limit %s""",
            (vector, city_code, model, index_version, vector, limit),
        )
        return cur.fetchall()


def _vec_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in values) + "]"


async def retrieve(city_code: str, query: str, limit: int = 6, rewrite: bool = True) -> RetrievalResult:
    settings = load_settings()
    city_name = await asyncio.to_thread(_city_name, city_code)
    if rewrite:
        rewritten, keywords = rewrite_query(query, city_name)
    else:
        # 评估对照：只用原始查询，验证查询改写带来的增益。
        rewritten, keywords = query, ()

    async with httpx.AsyncClient(trust_env=False) as client:
        embedded = await DashScopeAdapter(settings, client).embed([rewritten])

    rows = await asyncio.to_thread(
        _query_chunks,
        city_code,
        _vec_literal(embedded.vectors[0]),
        settings.embedding_model_name,
        settings.embedding_index_version,
        limit,
    )
    chunks = tuple(
        RetrievedChunk(
            chunk_id=str(row[0]),
            document_id=str(row[1]),
            document_title=row[2],
            content=row[3],
            distance=float(row[4]),
            # 证据 ID 沿用 chunk 主键，写入 revisions 后由 evidence 表固化快照
            evidence_id=str(row[0]),
        )
        for row in rows
    )
    return RetrievalResult(city_code, query, rewritten, keywords, chunks)


async def semantic_rerank(result: RetrievalResult, limit: int) -> list[RetrievedChunk]:
    """用原始问题的语义向量重排改写召回的候选。"""
    if not result.chunks:
        return []
    if result.query == result.rewritten_query:
        return list(result.chunks[:limit])
    settings = load_settings()
    async with httpx.AsyncClient(trust_env=False) as client:
        embedding = await DashScopeAdapter(settings, client).embed([result.query])
    candidates = {chunk.chunk_id: chunk for chunk in result.chunks}
    ids = await asyncio.to_thread(_semantic_order, result.city_code, list(candidates),
                                  _vec_literal(embedding.vectors[0]), limit)
    return [candidates[chunk_id] for chunk_id in ids]


def _semantic_order(city_code: str, candidates: list[str], vector: str, limit: int) -> list[str]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """select c.id from chunks c join documents d on d.id = c.document_id
               where c.city_code = %s and c.id = any(%s::uuid[]) and d.status = 'active'
               order by c.embedding <-> %s::vector, c.id limit %s""",
            (city_code, candidates, vector, limit),
        )
        return [str(row[0]) for row in cur.fetchall()]
