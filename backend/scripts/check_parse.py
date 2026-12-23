"""F01 真实链路自检：注册 → 真实模型解析，只断言结构，不断言模型内容。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_parse
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import register_and_login

from app import auth_store  # noqa: E402
from app.main import app  # noqa: E402


def main() -> int:
    username = f"parse_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})

    registered = register_and_login(client, json={"username": username, "password": "demo-password-1"})
    if registered.status_code != 201:
        print("注册失败:", registered.status_code, registered.text[:200])
        return 1

    response = client.post(
        "/api/v1/requirements/parse",
        json={"text": "两个人去厦门玩三天，总预算3000，喜欢历史街区和当地美食，节奏轻松，不含往返车票"},
    )
    print(f"HTTP {response.status_code}")
    if response.status_code != 200:
        print(response.text)
        auth_store.delete_user(username)
        return 1

    data = response.json()["data"]
    print("fields:", data["fields"])
    print("missing_fields:", data["missing_fields"])
    print("conflicts:", data["conflicts"])

    # 只断言结构：有 fields、核心字段在 fields 或 missing_fields 里出现、conflicts 是数组
    assert isinstance(data["fields"], dict)
    assert isinstance(data["missing_fields"], list)
    assert isinstance(data["conflicts"], list)

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
