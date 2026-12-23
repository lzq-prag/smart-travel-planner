"""数据库连接与健康检查。

连接串优先取进程环境变量 DATABASE_URL，其次取项目根目录 .env（与 config.py 的加载
顺序一致：环境变量优先）。

注意（Windows）：Python 3.12 默认事件循环是 ProactorEventLoop，而 psycopg 的异步接口
只支持 SelectorEventLoop，直接 await 异步连接会抛 InterfaceError。因此这里用**同步连接**
放到线程池执行（asyncio.to_thread），不依赖事件循环类型。数据访问层的最终方案见
《任务记录文档》中的决定。
"""
import asyncio
import os
from functools import lru_cache

import psycopg
from dotenv import dotenv_values

from app.config import ROOT


def database_url() -> str | None:
    value = os.environ.get("DATABASE_URL")
    if value:
        return value
    return dotenv_values(ROOT / ".env").get("DATABASE_URL")


@lru_cache(maxsize=1)
def _configured_database_url() -> str | None:
    return database_url()


def is_configured() -> bool:
    return bool(_configured_database_url())


def _check_database_sync(url: str, timeout: float) -> bool:
    try:
        with psycopg.connect(url, connect_timeout=int(timeout)) as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.fetchone()
        return True
    except Exception:
        return False


async def check_database(timeout: float = 3.0) -> bool:
    """轻量探活：同步连接放到线程池，失败只返回 False，不向上抛异常。"""
    url = _configured_database_url()
    if not url:
        return False
    return await asyncio.to_thread(_check_database_sync, url, timeout)
