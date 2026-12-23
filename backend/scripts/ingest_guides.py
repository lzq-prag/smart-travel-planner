"""把 backend/data 下的城市攻略切分、嵌入并写入 documents/chunks。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.ingest_guides
    ..\\.venv\\Scripts\\python.exe -m scripts.ingest_guides --force   # 同内容也重新入库

切分规则：以 `###` 小节为一个 chunk（标题拼进正文，保留检索上下文），
单段超过 MAX_CHARS 时按空行再切。同一城市文件内容未变则跳过（按 content_hash 判断）。
"""
import argparse
import asyncio
import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters.dashscope import DashScopeAdapter  # noqa: E402
from app.config import ROOT, load_settings  # noqa: E402

DATA_DIR = ROOT / "backend" / "data"
MAX_CHARS = 900
BATCH = 16
LICENSE_NOTE = "见 backend/data/SOURCES.md：他人项目数据经许可用于学习演示；福州部分为公开资料整理"

# 文件名 → (市级 adcode, 城市名)；码已用高德行政区接口核验
CITY_FILES = {
    "xiamen_guide.md": ("350200", "厦门市"),
    "beijing_guide.md": ("110000", "北京市"),
    "chengdu_guide.md": ("510100", "成都市"),
    "dali_guide.md": ("532900", "大理白族自治州"),
    "sanya_guide.md": ("460200", "三亚市"),
    "xian_guide.md": ("610100", "西安市"),
    "fuzhou_guide.md": ("350100", "福州市"),
}


def parse_sections(path: Path):
    """返回 (标题, [chunk 文本])。

    兼容两种来源格式：
    - Markdown：`# 标题` / `## 小节` / `### 条目`；
    - 纯文本编号：首行标题，`1. 小节` / `2.1 条目`（福州那份就是这种）。
    切分单位统一为最细一级标题（`###` 或 `x.y`）。
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    markdown = any(line.startswith("#") for line in lines)

    title = ""
    h2 = ""
    h3 = ""
    body: list[str] = []
    chunks: list[str] = []

    def flush():
        text = "\n".join(line for line in body if line.strip()).strip()
        if not text:
            return
        prefix = "·".join(part for part in (strip_number(h2), h3) if part)
        for piece in split_long(text):
            chunks.append(f"{prefix}\n{piece}" if prefix else piece)

    for index, raw in enumerate(lines):
        line = raw.rstrip()
        stripped = line.strip()
        if markdown:
            if line.startswith("# "):
                title = line[2:].strip()
            elif line.startswith("## "):
                flush()
                h2, h3, body = line[3:].strip(), "", []
            elif line.startswith("### "):
                flush()
                h3, body = line[4:].strip(), []
            else:
                body.append(line)
            continue

        level2 = re.match(r"^(\d+)\.\s*(.+)$", stripped)
        level3 = re.match(r"^(\d+\.\d+)\s*(.+)$", stripped)
        if level3:
            flush()
            h3, body = f"{level3.group(1)} {level3.group(2)}", []
        elif level2:
            flush()
            h2, h3, body = f"{level2.group(1)}. {level2.group(2)}", "", []
        elif index == 0 and stripped:
            title = stripped
        else:
            body.append(line)
    flush()
    return title, chunks


def strip_number(text: str) -> str:
    return re.sub(r"^\d+\.\s*", "", text).strip()


def split_long(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    pieces, current = [], ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= MAX_CHARS:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = paragraph
    if current:
        pieces.append(current)
    return pieces


async def embed_all(settings, texts):
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = DashScopeAdapter(settings, client)
        vectors, dims, model, index = [], 0, "", ""
        for start in range(0, len(texts), BATCH):
            result = await adapter.embed(texts[start:start + BATCH])
            vectors.extend(result.vectors)
            dims, model, index = len(result.vectors[0]), result.embedding_model, result.index_version
        return vectors, dims, model, index


def vec_literal(vector):
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="内容未变也重新入库")
    args = parser.parse_args()

    settings = load_settings()
    env = dotenv_values(ROOT / ".env")
    dsn = env.get("DATABASE_URL")
    if not dsn:
        print("缺少 DATABASE_URL")
        return 2

    files = [p for p in sorted(DATA_DIR.glob("*.md")) if p.name in CITY_FILES]
    if not files:
        print("没有找到可入库的攻略文件")
        return 1

    total_chunks = 0
    with psycopg.connect(dsn) as conn:
        for path in files:
            city_code, city_name = CITY_FILES[path.name]
            title, chunks = parse_sections(path)
            content_hash = hashlib.sha256(path.read_bytes()).hexdigest()

            with conn.cursor() as cur:
                cur.execute("select 1 from cities where code = %s", (city_code,))
                if not cur.fetchone():
                    print(f"跳过 {path.name}：cities 表没有 {city_code}，请先执行 005 迁移")
                    continue
                cur.execute(
                    "select id from documents where city_code = %s and content_hash = %s",
                    (city_code, content_hash),
                )
                existing = cur.fetchone()

            if existing and not args.force:
                print(f"跳过 {city_name}：内容未变（{len(chunks)} 段）")
                continue

            vectors, dims, model, index = asyncio.run(embed_all(settings, chunks))
            if dims != settings.embedding_dimensions:
                print(f"{city_name}: 维度 {dims} 与配置 {settings.embedding_dimensions} 不符，已中止")
                return 1

            with conn.cursor() as cur:
                if existing:
                    doc_id = existing[0]
                    cur.execute("delete from chunks where document_id = %s", (doc_id,))
                    cur.execute(
                        "update documents set title = %s, updated_at = now() where id = %s",
                        (title, doc_id),
                    )
                else:
                    # 内容变了：旧版本归档，避免同城出现两份 active 文档造成召回重复。
                    cur.execute(
                        "update documents set status = 'archived' where city_code = %s and status = 'active'",
                        (city_code,),
                    )
                    doc_id = uuid4()
                    cur.execute(
                        """insert into documents (id, city_code, title, source_url, local_ref, license_note,
                                                  content_hash, status, updated_at)
                           values (%s, %s, %s, null, %s, %s, %s, 'active', now())""",
                        (doc_id, city_code, title, path.name, LICENSE_NOTE, content_hash),
                    )
                for ordinal, (text, vector) in enumerate(zip(chunks, vectors)):
                    cur.execute(
                        """insert into chunks (id, document_id, city_code, ordinal, content, embedding,
                                               embedding_model, index_version)
                           values (%s, %s, %s, %s, %s, %s::vector, %s, %s)""",
                        (uuid4(), doc_id, city_code, ordinal, text, vec_literal(vector), model, index),
                    )
            conn.commit()
            total_chunks += len(chunks)
            print(f"{city_name:8} 入库 {len(chunks):3d} 段（{dims} 维，{model}，{index}）")

    print(f"完成：{len(files)} 个文件，{total_chunks} 段向量")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
