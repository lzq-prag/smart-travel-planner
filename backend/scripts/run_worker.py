"""Worker 入口：单进程轮询 jobs 表。

用法（backend 目录）：
    ..\\.venv\\Scripts\\python.exe -m scripts.run_worker            # 常驻
    ..\\.venv\\Scripts\\python.exe -m scripts.run_worker --once     # 处理一个任务后退出（联调用）
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.worker import Worker  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="处理一个任务后退出")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--retention", action="store_true", help="每小时清理过期草稿、候选、会话、导出和日志")
    args = parser.parse_args()

    worker = Worker(args.poll_seconds)
    if args.once:
        swept = worker.sweep()
        print(f"启动清扫：标记 {swept} 个遗留任务为 WORKER_INTERRUPTED")
        processed = asyncio.run(worker.run_once())
        print("处理任务:", "1 个" if processed else "无")
        return 0

    print(f"Worker 已启动（轮询间隔 {args.poll_seconds}s），Ctrl+C 停止")
    try:
        asyncio.run(worker.run_forever(retention=args.retention))
    except KeyboardInterrupt:
        print("Worker 已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
