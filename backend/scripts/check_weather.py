"""F11 真实链路自检：登录后取福州、厦门天气，并验证未知城市返回 404。

用法（backend 目录）：..\\.venv\\Scripts\\python.exe -m scripts.check_weather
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
    username = f"weather_{uuid.uuid4().hex[:8]}"
    client = TestClient(app, headers={"Origin": "http://testserver"})
    if register_and_login(client, json={"username": username, "password": "demo-password-1"}).status_code != 201:
        print("注册失败")
        return 1

    for code, name in (("350100", "福州"), ("350200", "厦门")):
        response = client.get(f"/api/v1/cities/{code}/weather")
        if response.status_code != 200:
            print(f"{name} 天气失败: {response.status_code} {response.text[:200]}")
            auth_store.delete_user(username)
            return 1
        data = response.json()["data"]
        print(f"{name}（{data['city_name']}）预报 {len(data['days'])} 天，数据时间 {data['reporttime']}")
        for day in data["days"]:
            print(f"  {day['date']} {day['day_weather']}/{day['night_weather']} "
                  f"{day['night_temp_c']}~{day['day_temp_c']}℃ {day['day_wind']}风 {day['day_power']}级")

    missing = client.get("/api/v1/cities/999999/weather")
    print("未知城市 →", missing.status_code, missing.json()["error"]["code"])
    assert missing.status_code == 404

    auth_store.delete_user(username)
    print(f"已清理测试账号 {username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
