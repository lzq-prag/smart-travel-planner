"""F10 检索对比实验：向量召回 / +查询改写 / +词面重排 三方案对照，并做城市污染检查。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.eval_retrieval
    ..\\.venv\\Scripts\\python.exe -m scripts.eval_retrieval --limit 10 --json artifacts/f10/retrieval_eval.json

指标：Recall@k = 命中主题数 / 标注主题数；Hit@k = top-k 是否含任一主题。
城市污染检查：返回片段的 city_code 必须与查询城市一致，违例数应为 0。
标签校验：标注主题若在语料中完全找不到，说明标注本身有问题，单独列出。
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT  # noqa: E402
from app.db import database_url  # noqa: E402
from app.services.retrieval import retrieve, semantic_rerank  # noqa: E402

QUERIES_FILE = ROOT / "evaluation" / "retrieval_queries.jsonl"
TOP_K = (1, 3, 5)
RERANK_POOL = 12


def load_queries(limit: int = 0) -> list[dict]:
    rows = [json.loads(line) for line in QUERIES_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def city_of_chunks(chunk_ids: list[str]) -> dict[str, str]:
    if not chunk_ids:
        return {}
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("select id::text, city_code from chunks where id::text = any(%s)", (chunk_ids,))
        return {row[0]: row[1] for row in cur.fetchall()}


def topics_in_corpus(city_code: str, topics: list[str]) -> dict[str, bool]:
    """校验标注：主题是否真的出现在该城市的 active 语料里。"""
    found = {}
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        for topic in topics:
            cur.execute(
                """select exists(
                       select 1 from chunks c join documents d on d.id = c.document_id
                       where c.city_code = %s and d.status = 'active' and c.content like %s)""",
                (city_code, f"%{topic}%"),
            )
            found[topic] = bool(cur.fetchone()[0])
    return found


def ngrams(text: str, sizes=(2, 3)) -> set[str]:
    cjk = "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")
    grams = set()
    for size in sizes:
        for index in range(len(cjk) - size + 1):
            grams.add(cjk[index:index + size])
    return grams


def rerank(query: str, chunks, k: int):
    """词面重排（对照方案）：按查询 n-gram 覆盖率排序，不是语义重排。"""
    query_grams = ngrams(query)
    scored = []
    for chunk in chunks:
        content_grams = ngrams(chunk.content[:600])
        overlap = len(query_grams & content_grams) / max(1, len(query_grams))
        scored.append((overlap, chunk))
    # 同分时用 chunk_id 兜底排序，保证多次运行结果一致
    scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
    return [chunk for _, chunk in scored[:k]]


def score(topics: list[str], chunks) -> dict:
    texts = [chunk.content for chunk in chunks]
    result = {}
    for k in TOP_K:
        window = texts[:k]
        hits = {topic for topic in topics if any(topic in text for text in window)}
        result[f"recall@{k}"] = round(len(hits) / len(topics), 4) if topics else 0.0
        result[f"hit@{k}"] = 1.0 if hits else 0.0
    return result


async def run_mode(mode: str, queries: list[dict]) -> dict:
    totals = {f"recall@{k}": 0.0 for k in TOP_K}
    totals.update({f"hit@{k}": 0.0 for k in TOP_K})
    evaluated = 0
    violations = 0
    rows = []

    for query in queries:
        topics = list(query.get("relevant_topics") or [])
        city_code = query["city_code"]
        if mode == "vector":
            result = await retrieve(city_code, query["query"], limit=max(TOP_K), rewrite=False)
            chunks = result.chunks
        elif mode == "rewrite":
            result = await retrieve(city_code, query["query"], limit=max(TOP_K), rewrite=True)
            chunks = result.chunks
        else:
            result = await retrieve(city_code, query["query"], limit=RERANK_POOL, rewrite=True)
            chunks = (await semantic_rerank(result, max(TOP_K)) if mode == "semantic"
                      else rerank(result.rewritten_query, result.chunks, max(TOP_K)))

        mapping = city_of_chunks([chunk.chunk_id for chunk in chunks])
        cross = [chunk.chunk_id for chunk in chunks if mapping.get(chunk.chunk_id) != city_code]
        violations += len(cross)

        if not topics:
            rows.append({"query_id": query["query_id"], "topics": [], "note": "无相关主题（错城/无片段样例）"})
            continue
        item = score(topics, chunks)
        item.update({"query_id": query["query_id"], "topics": topics,
                     "top1": chunks[0].content.splitlines()[0][:40] if chunks else None})
        rows.append(item)
        evaluated += 1
        for key in totals:
            totals[key] += item[key]

    averaged = {key: round(value / evaluated, 4) if evaluated else 0.0 for key, value in totals.items()}
    return {"mode": mode, "evaluated": evaluated, "city_violations": violations,
            "metrics": averaged, "rows": rows}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--json", default="artifacts/f10/retrieval_eval.json")
    args = parser.parse_args()

    queries = load_queries(args.limit)
    print(f"查询数: {len(queries)}（有标注主题的 {sum(1 for q in queries if q.get('relevant_topics'))} 条）")

    print("\n=== 标注与语料一致性校验 ===")
    missing_labels = []
    for query in queries:
        topics = query.get("relevant_topics") or []
        if not topics:
            continue
        found = topics_in_corpus(query["city_code"], topics)
        absent = [topic for topic, ok in found.items() if not ok]
        if absent:
            missing_labels.append({"query_id": query["query_id"], "city_code": query["city_code"],
                                   "absent_topics": absent})
    if missing_labels:
        for item in missing_labels:
            print(f"  {item['query_id']} ({item['city_code']}) 语料中找不到: {item['absent_topics']}")
    else:
        print("  全部标注主题都能在对应城市 active 语料中找到")

    reports = []
    reports = await asyncio.gather(*(run_mode(mode, queries) for mode in ("vector", "rewrite", "rerank", "semantic")))
    for report in reports:
        metrics = report["metrics"]
        print(f"\n=== {report['mode']} ===")
        print("  " + "  ".join(f"{key}={value}" for key, value in metrics.items()))
        print(f"  城市污染违例: {report['city_violations']}")

    payload = {
        "queries": len(queries),
        "label_issues": missing_labels,
        "modes": [{key: value for key, value in report.items() if key != "rows"} for report in reports],
        "rows": {report["mode"]: report["rows"] for report in reports},
    }
    target = Path(args.json)
    if not target.is_absolute():
        target = ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n已写入 {target}")
    return 0 if not missing_labels and not any(report["city_violations"] for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
