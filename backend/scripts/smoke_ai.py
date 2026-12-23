"""Live M2 probe. Never logs keys, Authorization headers or raw provider errors."""
import argparse
import asyncio
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict

from app.adapters.dashscope import DashScopeAdapter
from app.config import ROOT, load_settings
from app.errors import ServiceError


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"]
    message: str


async def run() -> tuple[dict, int]:
    report = {"kind": "live_connectivity", "timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "status": "pending", "checks": []}
    try:
        settings = load_settings()
    except ServiceError as exc:
        report.update(status="blocked", reason=exc.code, message=str(exc))
        return report, 2
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = DashScopeAdapter(settings, client)
        start = perf_counter()
        try:
            result = await adapter.generate("你是连通性测试助手，只返回 JSON。",
                                            '返回 {"status":"ok","message":"连接正常"}', Probe)
            if not result.value.message.strip():
                raise ServiceError("INVALID_MODEL_OUTPUT", "Empty smoke message")
            report["checks"].append({"name": "llm_json", "status": "passed",
                                      "calls": [asdict(c) for c in result.calls],
                                      "elapsed_seconds": round(perf_counter() - start, 4),
                                      "output": result.value.model_dump()})
        except ServiceError as exc:
            report["checks"].append({"name": "llm_json", "status": "failed", "code": exc.code,
                                      "requested_model": settings.llm_model_name,
                                      "elapsed_seconds": round(perf_counter() - start, 4)})
        start = perf_counter()
        try:
            result = await adapter.embed(["我想去福州体验历史街区和当地美食。"])
            report["checks"].append({"name": "embedding", "status": "passed", "call": asdict(result.call),
                                      "vector_length": len(result.vectors[0]),
                                      "index_version": result.index_version})
        except ServiceError as exc:
            report["checks"].append({"name": "embedding", "status": "failed", "code": exc.code,
                                      "requested_model": settings.embedding_model_name,
                                      "elapsed_seconds": round(perf_counter() - start, 4)})
    passed = all(c["status"] == "passed" for c in report["checks"])
    report["status"] = "passed" if passed else "failed"
    return report, 0 if passed else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/m2/status.json")
    args = parser.parse_args()
    report, status = asyncio.run(run())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(status)


if __name__ == "__main__":
    main()
