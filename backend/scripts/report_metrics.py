"""F10 指标汇总：从 artifacts/logs/app.jsonl 生成请求、错误与阶段耗时报告。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.report_metrics
    ..\\.venv\\Scripts\\python.exe -m scripts.report_metrics --json artifacts/f10/metrics.json
"""
import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT  # noqa: E402
from app.observability import read_events, summarize_token_usage  # noqa: E402


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    events = read_events()
    if not events:
        print("暂无日志事件，先运行服务或脚本产生请求")
        return 1

    by_event = Counter(event["event"] for event in events)
    http = [event for event in events if event["event"] == "http"]
    errors = [event for event in events if event["event"] == "error"]
    stages = [event for event in events if event["event"] == "stage"]
    model_calls = [event for event in events if event["event"] == "model_call"]

    durations = [float(event.get("duration_ms", 0)) for event in http]
    report = {
        "events": dict(by_event),
        "http": {
            "count": len(http),
            "status": dict(Counter(str(event.get("status")) for event in http)),
            "duration_ms": {
                "p50": round(statistics.median(durations), 1) if durations else 0,
                "p95": round(percentile(durations, 0.95), 1),
                "max": round(max(durations), 1) if durations else 0,
            },
            "slowest": sorted(
                ({"path": event.get("path"), "status": event.get("status"),
                  "duration_ms": event.get("duration_ms")} for event in http),
                key=lambda item: item["duration_ms"] or 0, reverse=True,
            )[:5],
        },
        "errors": dict(Counter(event.get("code") for event in errors)),
        "stages": {},
        "model_calls": {},
        "token_usage": summarize_token_usage(events),
    }

    grouped: dict[str, list[float]] = defaultdict(list)
    for event in stages:
        grouped[event.get("stage")].append(float(event.get("elapsed_ms", 0)))
    report["stages"] = {
        stage: {"count": len(values), "p50_ms": round(statistics.median(values), 1),
                "p95_ms": round(percentile(values, 0.95), 1)}
        for stage, values in grouped.items()
    }

    print("=== 事件计数 ===")
    for name, count in by_event.items():
        print(f"  {name}: {count}")
    print("\n=== HTTP ===")
    print(f"  请求 {report['http']['count']} 次，状态分布 {report['http']['status']}")
    print(f"  耗时 p50={report['http']['duration_ms']['p50']}ms "
          f"p95={report['http']['duration_ms']['p95']}ms "
          f"max={report['http']['duration_ms']['max']}ms")
    for item in report["http"]["slowest"]:
        print(f"    最慢: {item['path']} {item['status']} {item['duration_ms']}ms")
    print("\n=== 错误码 ===")
    print("  " + (", ".join(f"{code}×{n}" for code, n in report["errors"].items()) or "无"))
    print("\n=== 任务阶段 ===")
    for stage, stats in report["stages"].items():
        print(f"  {stage:24} {stats['count']} 次  p50={stats['p50_ms']}ms  p95={stats['p95_ms']}ms")
    print("\n=== 模型调用 ===")
    by_endpoint: dict[str, list[float]] = defaultdict(list)
    for event in model_calls:
        endpoint = event.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint:
            endpoint = "unknown"
        by_endpoint[endpoint].append(float(event.get("elapsed_ms", 0)))
    for endpoint, values in by_endpoint.items():
        report["model_calls"][endpoint] = {
            "count": len(values),
            "p50_ms": round(statistics.median(values), 1),
            "p95_ms": round(percentile(values, 0.95), 1),
        }
        print(f"  {endpoint:16} {len(values)} 次  p50={report['model_calls'][endpoint]['p50_ms']}ms  "
              f"p95={report['model_calls'][endpoint]['p95_ms']}ms")

    print("\n=== Token 用量 ===")
    usage = report["token_usage"]
    print(f"  模型调用 {usage['calls_with_usage'] + usage['calls_without_usage']} 次，"
          f"有 usage {usage['calls_with_usage']} 次，无 usage {usage['calls_without_usage']} 次")
    print(f"  prompt_tokens={usage['prompt_tokens']}  completion_tokens={usage['completion_tokens']}  "
          f"total_tokens={usage['total_tokens']}")
    for endpoint, stats in usage["by_endpoint"].items():
        print(f"  {endpoint:16} {stats['calls']} 次（有 usage {stats['calls_with_usage']} 次）  "
              f"prompt_tokens={stats['prompt_tokens']}  completion_tokens={stats['completion_tokens']}  "
              f"total_tokens={stats['total_tokens']}")

    if args.json:
        target = Path(args.json)
        if not target.is_absolute():
            target = ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
