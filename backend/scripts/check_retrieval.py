"""F02 自检：/cities 与检索服务（含查询改写），用真实库与真实嵌入接口。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_retrieval
"""
import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.main import app  # noqa: E402
from app.services.retrieval import retrieve  # noqa: E402


def main() -> int:
    username = f"retrieval_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})

    registered = register_and_login(client, json={"username": username, "password": "demo-password-1"})
    if registered.status_code != 201:
        print("注册失败:", registered.status_code, registered.text[:200])
        return 1

    cities = client.get("/api/v1/cities").json()["data"]
    print("=== /cities ===")
    for city in cities:
        mark = "有攻略" if city["has_local_guides"] else "无攻略"
        print(f"  {city['code']} {city['name']:8} {mark}")

    print("\n=== 检索（含查询改写）===")
    for city_code, query in (("350100", "福州有什么特色小吃"), ("350100", "福州三日游怎么安排"), ("350500", "泉州古城怎么逛")):
        result = asyncio.run(retrieve(city_code, query))
        print(f"[{city_code}] {query}")
        print(f"  改写后: {result.rewritten_query}  (命中关键词: {result.matched_keywords or '无'})")
        if result.is_empty:
            print("  召回 0 条 —— 无攻略城市，应转入地图候选分支")
        for chunk in result.chunks[:3]:
            head = chunk.content.splitlines()[0]
            print(f"    {chunk.distance:<7} {head[:50]}")
        print()

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
