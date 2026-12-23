"""F00 真实链路自检：注册 → 登录 → me → 改密 → 重新登录 → 登出。

用 TestClient 直连真实数据库（不启 uvicorn），结束后删除测试账号，不留残留。
用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_auth
"""
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from scripts.http_checks import post_auth

from app import auth_store  # noqa: E402
from app.main import app  # noqa: E402


def show(step: str, response, expect: int) -> dict:
    ok = response.status_code == expect
    print(f"{'OK ' if ok else 'FAIL'} {step}: HTTP {response.status_code} (期望 {expect})")
    if not ok:
        print("     ", response.text[:300])
    return response.json() if response.content else {}


def main() -> int:
    username = f"smoke_{uuid.uuid4().hex[:8]}"
    password = "first-password-1"
    new_password = "second-password-2"
    client = TestClient(app, headers={"Origin": "http://testserver"})

    csrf = show("取 CSRF（匿名）", client.get("/api/v1/auth/csrf"), 200)
    assert csrf["data"]["csrf_token"]

    body = show("注册", post_auth(client, "register", json={"username": username, "password": password}), 201)
    user_id = body["data"]["user_id"]
    print("      user_id:", user_id)

    assert client.get("/api/v1/auth/me").status_code == 401
    assert post_auth(client, "login", json={"username": username, "password": password}).status_code == 200
    me = show("读取当前账号", client.get("/api/v1/auth/me"), 200)
    assert me["data"]["username"] == username

    csrf = show("取 CSRF（已登录）", client.get("/api/v1/auth/csrf"), 200)
    token = csrf["data"]["csrf_token"]
    headers = {"X-CSRF-Token": token}

    no_csrf = client.post(
        "/api/v1/auth/password",
        json={"current_password": password, "new_password": new_password},
    )
    show("改密缺 CSRF（应拒绝）", no_csrf, 403)

    show(
        "改密",
        client.post(
            "/api/v1/auth/password",
            json={"current_password": password, "new_password": new_password},
            headers=headers,
        ),
        204,
    )

    show("改密后旧会话应失效", client.get("/api/v1/auth/me"), 401)

    show("用旧密码登录（应失败）", post_auth(client, "login", json={"username": username, "password": password}), 401)
    show("用新密码登录", post_auth(client, "login", json={"username": username, "password": new_password}), 200)

    csrf = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
    show("登出", client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}), 204)
    show("登出后访问", client.get("/api/v1/auth/me"), 401)

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
