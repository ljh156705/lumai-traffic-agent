"""FastAPI 应用入口：API 路由 + 前端静态托管 + 启动初始化。

开发：``uvicorn app.main:app --reload --port 8300``（backend/ 目录下）
打包：PyInstaller 入口也是本模块。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, scheduler
from .api.routes import router
from .tools.bootstrap import register_all as register_tools

app = FastAPI(title="城市交通智脑", version="0.7.1")
app.include_router(router)


@app.on_event("startup")
async def _startup() -> None:
    config.load()
    db.init_db()
    register_tools()
    scheduler.start()

    from .agents import orchestrator
    orchestrator.init()  # 上次被中断的任务标记为失败

    # 预置知识灌库 / 预置文档有更新时重建索引（异步，不阻塞启动）
    import asyncio

    from .tools import rag

    asyncio.create_task(rag.seed_knowledge())


# 前端 dist：开发期不存在则跳过；打包后由 PyInstaller 数据文件提供（放在解包目录的 frontend/dist）
_DIST = Path(os.environ.get("TRAFFIC_WEB_DIST") or config.PROJECT_ROOT / "frontend" / "dist")
if _DIST.exists():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    async def _spa(path: str):  # noqa: ANN202 — SPA 回退
        candidate = (_DIST / path).resolve()
        if path and _DIST.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_DIST / "index.html")
