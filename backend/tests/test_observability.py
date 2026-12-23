import json
import sys

from app.observability import summarize_token_usage
from scripts import report_metrics


def test_token_usage_summary_counts_valid_values_and_legacy_calls():
    events = [
        {"event": "http", "prompt_tokens": 1000},
        {"event": "model_call", "endpoint": "/chat/completions", "prompt_tokens": 10,
         "completion_tokens": 5, "total_tokens": 15},
        {"event": "model_call", "endpoint": "/chat/completions"},
        {"event": "model_call", "endpoint": "/chat/completions", "completion_tokens": 2},
        {"event": "model_call", "endpoint": "/embeddings", "prompt_tokens": 22, "total_tokens": 22},
        {"event": "model_call", "endpoint": "/embeddings", "prompt_tokens": True,
         "completion_tokens": -1, "total_tokens": "7"},
        {"event": "model_call", "total_tokens": 0},
        {"event": "model_call", "endpoint": [], "prompt_tokens": 3,
         "completion_tokens": 1.5, "total_tokens": None},
        {"prompt_tokens": 999},
        None,
    ]
    assert summarize_token_usage(events) == {
        "prompt_tokens": 35, "completion_tokens": 7, "total_tokens": 37,
        "calls_with_usage": 5, "calls_without_usage": 2,
        "by_endpoint": {
            "/chat/completions": {"calls": 3, "calls_with_usage": 2, "prompt_tokens": 10,
                                  "completion_tokens": 7, "total_tokens": 15},
            "/embeddings": {"calls": 2, "calls_with_usage": 1, "prompt_tokens": 22,
                            "completion_tokens": 0, "total_tokens": 22},
            "unknown": {"calls": 2, "calls_with_usage": 2, "prompt_tokens": 3,
                        "completion_tokens": 0, "total_tokens": 0},
        },
    }


def test_empty_token_usage_summary():
    assert summarize_token_usage([]) == {
        "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
        "calls_with_usage": 0, "calls_without_usage": 0, "by_endpoint": {},
    }


def test_report_metrics_outputs_token_usage_in_console_and_json(monkeypatch, tmp_path, capsys):
    events = [
        {"event": "model_call", "endpoint": "/chat/completions", "elapsed_ms": 15,
         "prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
        {"event": "model_call", "endpoint": "/embeddings", "elapsed_ms": 20},
        {"event": "model_call", "elapsed_ms": 5, "total_tokens": 3},
    ]
    target = tmp_path / "metrics.json"
    monkeypatch.setattr(report_metrics, "read_events", lambda: events)
    monkeypatch.setattr(sys, "argv", ["report_metrics", "--json", str(target)])
    assert report_metrics.main() == 0
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["token_usage"] == summarize_token_usage(events)
    assert report["model_calls"]["/chat/completions"] == {"count": 1, "p50_ms": 15.0, "p95_ms": 15.0}
    assert report["model_calls"]["unknown"]["count"] == 1
    output = capsys.readouterr().out
    assert "=== 模型调用 ===" in output
    section = output.split("=== Token 用量 ===", 1)[1]
    assert "模型调用 3 次，有 usage 2 次，无 usage 1 次" in section
    assert "prompt_tokens=8  completion_tokens=4  total_tokens=15" in section
    assert "/chat/completions" in section and "/embeddings" in section and "unknown" in section
