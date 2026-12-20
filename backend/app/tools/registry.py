"""工具注册表。

每个工具 = JSON Schema（给 LLM 的 function calling）+ 异步处理器。
领域 Agent 通过 ``tools_for(names)`` 拿各自允许的子集；执行统一走 ``execute()``。
"""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

Handler = Callable[[dict], Awaitable[Any]]

# name -> {"schema": {...}, "handler": async fn, "description": str}
_REGISTRY: dict[str, dict[str, Any]] = {}


def register(name: str, schema: dict, handler: Handler, description: str = "") -> None:
    _REGISTRY[name] = {"schema": schema, "handler": handler, "description": description}


def schemas(names: list[str] | None = None) -> list[dict]:
    """导出为 OpenAI tools 格式；names 为空表示全部。"""
    selected = names or list(_REGISTRY)
    return [
        {"type": "function", "function": _REGISTRY[n]["schema"]}
        for n in selected
        if n in _REGISTRY
    ]


def available_names() -> list[str]:
    return list(_REGISTRY)


async def execute(name: str, arguments: dict) -> dict:
    """执行工具并返回统一包装的结果：{"ok", "data"/"error", "elapsed_ms"}。"""
    entry = _REGISTRY.get(name)
    if entry is None:
        return {"ok": False, "error": f"未知工具: {name}"}
    t0 = time.perf_counter()
    try:
        data = await entry["handler"](arguments)
        return {
            "ok": True,
            "data": data,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000),
        }
    except Exception as exc:  # 工具失败不中断对话，错误回给模型自行处理
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000),
        }
