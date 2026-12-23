"""Windows 本机启动入口。服务共享控制台，Ctrl+C 只影响该窗口启动的应用。"""
import msvcrt
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener
import json

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
LOGS = ROOT / "artifacts" / "logs"
HOME = "http://127.0.0.1:5173/"
HEALTH = "api/v1/health"
HTTP = build_opener(ProxyHandler({}))  # 本机探活不经过 Clash 或其他代理。
POWERSHELL = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def worker_running():
    # Windows .venv 通常有父子两个 python.exe，只查本项目虚拟环境的入口。
    script = r"""
    $ErrorActionPreference = 'Stop'
    $python = (Resolve-Path '.venv\Scripts\python.exe').Path
    $workers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.ExecutablePath -eq $python -and
        $_.CommandLine -match '\s-m\s+scripts\.run_worker(\s|$)' -and
        $_.CommandLine -notmatch '\s--once(\s|$)'
    }
    if ($workers) { 'yes' } else { 'no' }
    """
    answer = subprocess.check_output([*POWERSHELL, "-Command", script], cwd=ROOT, timeout=20)
    return answer.strip() == b"yes"


def probe(port):
    base = f"http://127.0.0.1:{port}/"
    if port == 5173:
        with HTTP.open(base, timeout=2) as response:
            if "<title>智能旅游助手</title>" not in response.read(65536).decode():
                raise RuntimeError("5173 端口已被其他网页占用，请先关闭该网页的服务。")
    with HTTP.open(base + HEALTH, timeout=3) as response:
        deps = json.load(response)["dependencies"]
        if deps["database"] != "ok":
            raise RuntimeError("数据库连接异常，请检查本机 PostgreSQL 和 .env 设置。")
        return deps


def ready(port, process):
    deadline = time.monotonic() + (30 if process else 6)
    while True:
        if process and process.poll() is not None:
            raise RuntimeError(f"{port} 服务启动失败，请查看启动日志。")
        try:
            return probe(port)
        except (OSError, ValueError, KeyError, TypeError):
            if time.monotonic() >= deadline:
                raise RuntimeError(f"{port} 未通过检查，请检查端口占用、数据库连接和启动日志。") from None
            time.sleep(0.4)


def start(children, name, command, folder):
    path = LOGS / f"local-{name}.log"
    with path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    children[name] = process
    return process


def launch(children):
    print("[1/4] 检查 PostgreSQL 数据库…")
    if not listening(5432):
        subprocess.run([*POWERSHELL, "-File", str(ROOT / "database/db.ps1"), "start"],
                       cwd=ROOT, check=True, timeout=45)
        if not listening(5432):
            raise RuntimeError("数据库启动失败，请查看 D:\\pg17\\logs\\server.log。")

    print("[2/4] 检查后端 API…")
    api = None
    if not listening(8000):
        api = start(children, "api", [sys.executable, "-m", "uvicorn", "app.main:app",
                                      "--host", "127.0.0.1", "--port", "8000"], BACKEND)
    deps = ready(8000, api)
    if deps.get("model") != "ok" or deps.get("map") != "ok":
        print("提醒：模型或地图密钥未配置，部分功能不可用。")

    print("[3/4] 检查前端与接口连接…")
    web = None
    if not listening(5173):
        node = shutil.which("node.exe")
        vite = FRONTEND / "node_modules/vite/bin/vite.js"
        if not node or not vite.is_file():
            raise RuntimeError("请检查 Node.js，并在 frontend 目录执行 npm.cmd ci 安装依赖。")
        web = start(children, "web", [node, str(vite)], FRONTEND)
    ready(5173, web)

    print("[4/4] 检查 AI 任务处理程序…")
    if not worker_running():
        worker = start(children, "worker", [sys.executable, "-u", "-m", "scripts.run_worker"], BACKEND)
        time.sleep(1.5)
        if worker.poll() is not None:
            raise RuntimeError("Worker 启动失败，请查看 local-worker.log。")


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    children = {}
    try:
        # 同一时间只有一个启动器可以检查端口和拉起新进程。
        with (LOGS / "local.lock").open("a+b") as lock:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                print("正在启动中，请稍候。")
                time.sleep(2)
                return
            launch(children)
        print(f"\n智能旅行系统已就绪  {HOME}")
        if "--no-browser" not in sys.argv:
            try:
                os.startfile(HOME)
            except OSError:
                print("请使用浏览器打开上方地址。")
        if not children:
            print("已复用正在运行的服务，无需重复启动。")
            return
        print("使用期间请保留此窗口。结束时按 Ctrl+C，数据库和之前已运行的服务会保留。")
        while True:
            for name, child in children.items():
                if child.poll() is not None:
                    raise RuntimeError(f"{name} 已退出，请检查 local-{name}.log 后重新启动。")
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在关闭本窗口启动的服务…")
    finally:
        # 同一控制台的子进程也会收到 Ctrl+C。若启动失败，只清理本次创建的进程树。
        for child in reversed(list(children.values())):
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill.exe", "/PID", str(child.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"\n启动异常：{error}\n日志目录：{LOGS}")
        sys.exit(1)
