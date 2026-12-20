"""程序入口：启动本地服务并打开浏览器。源码运行与 PyInstaller 打包后都从这里启动。

用法：python backend/run.py [--port 8300] [--no-browser]
打包后：双击 traffic-agent.exe（等于 run.py --port 8300），关闭窗口即停止服务。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path


def free_port(preferred: int) -> int:
    """首选端口被占用就往后找；被占用往往说明已经开着一个实例。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    for port in range(preferred + 1, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError(f"{preferred} 起的 20 个端口都被占用")


def main() -> int:
    ap = argparse.ArgumentParser(description="路脉")
    ap.add_argument("--port", type=int, default=8300, help="本地端口，默认 8300")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    ap.add_argument("--view-setting", help=argparse.SUPPRESS)
    args = ap.parse_args()

    # 从别的目录双击启动时，工作目录可能落在系统目录；切到程序所在目录
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    try:
        import os

        os.chdir(base)
    except OSError:
        pass
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parent))  # 让 `app` 包可导入

    if args.view_setting:
        from app import config, key_view
        return 0 if key_view.present(args.view_setting, config.get) == "closed" else 1

    import uvicorn

    from app.main import app

    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    print(f"路脉已启动：{url}\n关闭本窗口（或按 Ctrl+C）停止服务。", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
