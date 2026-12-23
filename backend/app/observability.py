"""F10 可观测性：结构化事件日志（JSON Lines）。

只记录可复现所需的事实：request_id、路由、状态码、耗时、错误码、任务阶段。
不记录请求体、密钥、Cookie 或任何用户输入内容，避免把敏感信息写进日志。
"""
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

from app.config import ROOT

LOG_DIR = ROOT / "artifacts" / "logs"
LOG_FILE = LOG_DIR / "app.jsonl"
STDERR_ENABLED = os.environ.get("TRAVEL_LOG_STDERR") == "1"
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def redact_path(path: str) -> str:
    if path.startswith("/api/v1/shared/"):
        return "/api/v1/shared/{token}"
    if path.startswith("/api/v1/shares/"):
        return "/api/v1/shares/{share_id}"
    return path


class ShareAccessLogFilter(logging.Filter):
    """Uvicorn 访问日志的 request target 同样不能包含分享凭证。"""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path = unquote(args[2].partition("?")[0])
            redacted = redact_path(path)
            if redacted != path:
                record.args = (*args[:2], redacted, *args[3:])
        return True


def log_event(event: str, **fields) -> None:
    now = datetime.now(timezone.utc)
    record = {
        "ts": now.isoformat(timespec="milliseconds"),
        "event": event,
    }
    record.update(fields)
    line = json.dumps(record, ensure_ascii=False)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / f"app-{now.date().isoformat()}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    if STDERR_ENABLED:
        print(line, file=sys.stderr)


def elapsed_ms(started: float, finished: float) -> float:
    return round((finished - started) * 1000, 1)


def read_events(path: Path | None = None) -> list[dict]:
    daily = sorted(LOG_DIR.glob("app-????-??-??.jsonl"))
    paths = [LOG_FILE, *daily] if path in (None, LOG_FILE) else [path]
    events = []
    for target in paths:
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def valid_token_counts(values: dict) -> dict[str, int]:
    """只保留实际提供的非负整数 token 字段。"""
    counts = {}
    for field in TOKEN_FIELDS:
        value = values.get(field)
        if type(value) is int and value >= 0:
            counts[field] = value
    return counts


def summarize_token_usage(events: list[dict]) -> dict:
    summary = {**dict.fromkeys(TOKEN_FIELDS, 0), "calls_with_usage": 0,
               "calls_without_usage": 0, "by_endpoint": {}}
    for event in events:
        if not isinstance(event, dict) or event.get("event") != "model_call":
            continue

        endpoint = event.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint:
            endpoint = "unknown"
        endpoint_stats = summary["by_endpoint"].setdefault(
            endpoint, {"calls": 0, "calls_with_usage": 0, **dict.fromkeys(TOKEN_FIELDS, 0)})
        endpoint_stats["calls"] += 1

        counts = valid_token_counts(event)
        if counts:
            summary["calls_with_usage"] += 1
            endpoint_stats["calls_with_usage"] += 1
            for field, value in counts.items():
                summary[field] += value
                endpoint_stats[field] += value
        else:
            summary["calls_without_usage"] += 1
    return summary


def prune_old_logs() -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).timestamp()
    removed = 0
    for path in [LOG_FILE, *LOG_DIR.glob("app-????-??-??.jsonl")]:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except FileNotFoundError:
            pass
    return removed
