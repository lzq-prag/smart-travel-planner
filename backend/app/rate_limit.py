"""进程内限流：登录与改密按「账号 + 来源」计数，5 次失败 / 15 分钟。

单进程演示足够；进程重启后计数清零（设计文档 6.3 允许），
若将来多进程部署需改为共享存储。
"""
import threading
import time
from collections import deque

WINDOW_SECONDS = 15 * 60
MAX_FAILURES = 5

_lock = threading.Lock()
_failures: dict[tuple[str, str], deque[float]] = {}


def _key(action: str, account: str, source: str) -> tuple[str, str]:
    return (action, f"{account}|{source}")


def retry_after(action: str, account: str, source: str) -> int:
    """超出上限时返回需要等待的秒数；未超限返回 0。"""
    now = time.monotonic()
    with _lock:
        hits = _failures.get(_key(action, account, source))
        if not hits:
            return 0
        hits = deque(t for t in hits if now - t < WINDOW_SECONDS)
        _failures[_key(action, account, source)] = hits
        if len(hits) < MAX_FAILURES:
            return 0
        return max(1, int(WINDOW_SECONDS - (now - hits[0])))


def record_failure(action: str, account: str, source: str) -> None:
    now = time.monotonic()
    with _lock:
        hits = _failures.setdefault(_key(action, account, source), deque())
        hits.append(now)
        while hits and now - hits[0] >= WINDOW_SECONDS:
            hits.popleft()


def reset(action: str, account: str, source: str) -> None:
    with _lock:
        _failures.pop(_key(action, account, source), None)


def hit(action: str, account: str, source: str) -> None:
    """记录一次调用。用于按「调用次数」限流的接口（如需求解析），与失败计数区分。"""
    record_failure(action, account, source)


def remaining_wait(action: str, account: str, source: str) -> int:
    """超限后还需等待的秒数；未超限返回 0。语义等同 retry_after，仅命名更通用。"""
    return retry_after(action, account, source)


def clear_all() -> None:
    with _lock:
        _failures.clear()
