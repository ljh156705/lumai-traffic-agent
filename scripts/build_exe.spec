# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir）。

在项目根目录执行：pyinstaller scripts/build_exe.spec --noconfirm --distpath dist --workpath build/pyi
产物：dist/traffic-agent/，双击其中的 traffic-agent.exe 启动（前端、知识库预置文档、路网、区界、SUMO 都已打进去）。
精简版：把下面 SUMO 相关几行注释掉再打包，体积从 400MB 左右降到 100MB 以内，程序会自动回退到解析模型。
"""
from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

_spec = Path(SPECPATH)  # PyInstaller 给的是 spec 所在目录（或 spec 路径本身）
ROOT = (_spec.parent if _spec.suffix == ".spec" else _spec).resolve().parent  # 项目根 traffic-agent/

datas = [
    (os.environ.get("TRAFFIC_WEB_DIST") or str(ROOT / "frontend" / "dist"), "frontend/dist"),  # 前端静态资源（先 npm run build）
    (str(ROOT / "knowledge_seed"), "knowledge_seed"),  # 预置垂域知识
    (str(ROOT / "frontend" / "public" / "data" / "beijing_roads.json"), "frontend/public/data"),  # OSM 路网
    (str(ROOT / "backend" / "app" / "data" / "beijing_districts.json"), "app/data"),  # 区界
]
hiddenimports = [
    "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto", "uvicorn.protocols",
    "uvicorn.protocols.http", "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan", "uvicorn.lifespan.on",
]
hiddenimports += collect_submodules("app")  # 工具与子 Agent 按模块注册，显式收全

# ---- SUMO：pip 装的 eclipse-sumo 自带可执行文件、动态库与数据，整包带走（精简版删掉这一段）----
datas += collect_data_files("sumo")
hiddenimports += collect_submodules("sumolib")

a = Analysis(
    [str(ROOT / "backend" / "run.py")],
    pathex=[str(ROOT / "backend")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["matplotlib", "pandas", "scipy", "IPython", "jupyter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="traffic-agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # 保留控制台：显示日志，关窗即停
    icon=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="traffic-agent",
)
