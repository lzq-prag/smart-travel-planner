"""会话相关联调请求。"""
from fastapi.testclient import TestClient


def csrf_headers(client: TestClient) -> dict[str, str]:
    response = client.get("/api/v1/auth/csrf")
    response.raise_for_status()
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


def post_auth(client: TestClient, mode: str, *, json: dict):
    return client.post(f"/api/v1/auth/{mode}", json=json, headers=csrf_headers(client))


def register_and_login(client: TestClient, *, json: dict):
    """创建联调账号，并按正常登录流程建立会话。"""
    registered = post_auth(client, "register", json=json)
    if registered.status_code == 201:
        post_auth(client, "login", json=json).raise_for_status()
    return registered
