"""M2 闭环验证：真实嵌入 → 写入 chunks(vector) → 近邻查询，最后整体回滚。

用法（在 backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.check_embedding_db

验证四点：
1. 适配器按配置调用嵌入接口，返回维度等于设定维度（1024）；
2. PostgreSQL 的 chunks.embedding vector(1024) 能接收该向量；
3. 距离运算符 <-> 可用，能按相似度排序；
4. embedding_model 与 index_version 随向量一起落库，供后续按索引版本过滤。
所有写入都在一个事务内完成并回滚，不留测试数据。
"""
import asyncio
import os
import sys
import uuid
from pathlib import Path

import httpx
import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters.dashscope import DashScopeAdapter  # noqa: E402
from app.config import ROOT, load_settings  # noqa: E402

TEXTS = [
    "三坊七巷是福州保存最完整的历史街区，适合慢走和拍照。",
    "福州鱼丸和锅边糊是当地最有代表性的小吃。",
    "鼓山适合半日登山，山顶可俯瞰福州城区。",
]


async def embed(settings, texts):
    async with httpx.AsyncClient(trust_env=False) as client:
        return await DashScopeAdapter(settings, client).embed(texts)


def vec_literal(vector):
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


def main() -> int:
    settings = load_settings()
    env = dotenv_values(ROOT / ".env")
    dsn = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not dsn:
        print("缺少 DATABASE_URL，无法验证入库")
        return 2

    result = asyncio.run(embed(settings, TEXTS))
    dim = len(result.vectors[0])
    print(f"嵌入: {len(result.vectors)} 条 | 维度={dim} | 模型={result.embedding_model} | 索引={result.index_version} | 耗时={result.call.elapsed_seconds}s")
    if dim != settings.embedding_dimensions:
        print(f"维度不符：期望 {settings.embedding_dimensions}，实际 {dim}")
        return 1

    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("insert into cities (code, name, enabled) values ('990001', 'M2 验证占位', true) on conflict (code) do nothing")
        doc_id = uuid.uuid4()
        cur.execute(
            "insert into documents (id, city_code, title, content_hash, status) values (%s, '990001', %s, %s, 'active')",
            (doc_id, "M2 冒烟文档（回滚）", f"smoke-{doc_id}"),
        )
        for ordinal, (text, vector) in enumerate(zip(TEXTS, result.vectors)):
            cur.execute(
                """insert into chunks (id, document_id, city_code, ordinal, content, embedding, embedding_model, index_version)
                   values (%s, %s, '990001', %s, %s, %s::vector, %s, %s)""",
                (uuid.uuid4(), doc_id, ordinal, text, vec_literal(vector), result.embedding_model, result.index_version),
            )
        print(f"写入: documents 1 行 + chunks {len(TEXTS)} 行（city_code=990001，事务内临时数据）")

        query = vec_literal(result.vectors[0])
        cur.execute(
            """select content, embedding_model, index_version, round((embedding <-> %s::vector)::numeric, 4) as dist
               from chunks where city_code = '990001' order by embedding <-> %s::vector limit 3""",
            (query, query),
        )
        print("近邻查询（以第 1 条文本为查询向量）:")
        for content, model, version, dist in cur.fetchall():
            print(f"  dist={dist:<8} {content[:22]}… | {model} | {version}")

        cur.execute("select count(*) from chunks where city_code = '990001'")
        stored = cur.fetchone()[0]
        conn.rollback()
        print(f"回滚: 撤销 {stored} 条临时向量，库内无残留")

    print("M2 闭环验证通过：接口返回 1024 维，vector(1024) 可写，<-> 距离可排序")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
