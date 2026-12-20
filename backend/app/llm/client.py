"""OpenAI 兼容 LLM 客户端。

统一走 ``chat.completions``（智谱 GLM / DeepSeek / 通义等兼容端点均可），
配置从 config 模块读取。两个入口：

- ``chat_stream``：异步生成器，逐段 yield 事件（流式对话/SSE 转发用）；
- ``chat_once``：非流式一次性返回完整消息（子 Agent / 编排器内部调用用）。

工具调用的多轮循环放在 agents/base.py，这里只负责单轮请求。
"""
from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from openai import AsyncOpenAI

from .. import config


def _client() -> AsyncOpenAI:
    cfg = config.load()["llm"]
    return AsyncOpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"])


def _model_kwargs(**overrides: Any) -> dict[str, Any]:
    cfg = config.load()["llm"]
    kwargs = {
        "model": overrides.get("model", cfg["model"]),
        "temperature": overrides.get("temperature", cfg["temperature"]),
        "max_tokens": overrides.get("max_tokens", cfg["max_tokens"]),
    }
    if overrides.get("thinking_disabled"):
        # 智谱 GLM 系列：关闭深度思考（结构化抽取/批量子任务用，省时省token）
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    return kwargs


async def chat_stream(
    messages: list[dict],
    tools: list[dict] | None = None,
    **overrides: Any,
) -> AsyncGenerator[dict, None]:
    """流式对话。

    yield 事件结构：
      {"type": "delta", "content": str}          —— 正文增量
      {"type": "tool_calls", "tool_calls": [...]} —— 模型请求调用工具（整段）
      {"type": "usage", "prompt_tokens": int, "completion_tokens": int}
      {"type": "finish", "reason": str}
    """
    kwargs: dict[str, Any] = _model_kwargs(**overrides)
    params: dict[str, Any] = {
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        **kwargs,
    }
    if tools:
        params["tools"] = tools

    stream = await _client().chat.completions.create(**params)
    async for chunk in stream:
        if not chunk.choices:
            if chunk.usage:
                yield {
                    "type": "usage",
                    "prompt_tokens": chunk.usage.prompt_tokens,
                    "completion_tokens": chunk.usage.completion_tokens,
                }
            continue
        delta = chunk.choices[0].delta
        finish = chunk.choices[0].finish_reason
        if delta and delta.content:
            yield {"type": "delta", "content": delta.content}
        if delta and delta.tool_calls:
            yield {"type": "tool_calls", "tool_calls": [tc.model_dump() for tc in delta.tool_calls]}
        if finish:
            yield {"type": "finish", "reason": finish}


async def chat_once(
    messages: list[dict],
    tools: list[dict] | None = None,
    **overrides: Any,
) -> dict:
    """非流式单轮，返回 {"content": str|None, "tool_calls": list|None, "finish_reason": str}。"""
    kwargs: dict[str, Any] = _model_kwargs(**overrides)
    params: dict[str, Any] = {"messages": messages, **kwargs}
    if tools:
        params["tools"] = tools

    resp = await _client().chat.completions.create(**params)
    msg = resp.choices[0].message
    return {
        "content": msg.content,
        "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])] or None,
        "finish_reason": resp.choices[0].finish_reason,
    }


def tool_call_arguments(tc: dict) -> dict:
    """安全解析工具调用参数 JSON。"""
    raw = tc.get("function", {}).get("arguments") or "{}"
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}
