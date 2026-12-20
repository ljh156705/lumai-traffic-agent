"""L1 工作记忆：会话上下文管理与超限滚动摘要压缩。

仿 zcode/codex 的思路：上下文接近预算时，把较早的多轮对话压缩成一段
「前情摘要」替换原内容，保留最近若干轮原文。摘要由 LLM 生成，异步缓存。
"""
from __future__ import annotations

import json
import logging

from ..llm import client as llm
from . import sessions

log = logging.getLogger("memory")

# 粗略 token 预算：中文 1 字 ≈ 1 token，保留 25% 余量给回复与工具
CONTEXT_CHAR_BUDGET = 24000
KEEP_RECENT_MESSAGES = 6


def _messages_chars(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        total += len(m.get("content") or "")
        for tc in m.get("tool_calls") or []:
            total += len(str(tc))
    return total


async def build_context(session_id: str, system_prompt: str, cross_session: bool = True) -> list[dict]:
    """组装完整上下文：系统提示 + 跨会话记忆 + （摘要+近期）历史。"""
    messages: list[dict] = [{"role": "system", "content": system_prompt}]

    # 跨会话记忆注入（L2 情景 + L4 沉淀，均 approved）
    if cross_session:
        mem_text = sessions.recall_memories(session_id)
        if mem_text:
            messages.append({
                "role": "system",
                "content": "以下是你在过往会话中沉淀的记忆（跨会话记忆，已通过审核），"
                           "与本任务相关时参考使用：\n" + mem_text,
            })

    history = sessions.load_history(session_id)
    if _messages_chars(history) <= CONTEXT_CHAR_BUDGET:
        return messages + history

    # 超限：取最近 KEEP_RECENT_MESSAGES 条，其余压缩为摘要
    split = max(0, len(history) - KEEP_RECENT_MESSAGES)
    while split and history[split]["role"] == "tool":
        split -= 1
    recent = history[split:]
    older = history[:split]
    if not older:
        return messages + recent
    summary = await _get_or_make_summary(session_id, older)
    log.info("会话 %s 上下文压缩：%d字 -> 摘要 %d字 + 近 %d 条",
             session_id, _messages_chars(history), len(summary), len(recent))
    messages.append({
        "role": "system",
        "content": f"【本会话前情摘要（较早对话已压缩）】\n{summary}",
    })
    return messages + recent


async def _get_or_make_summary(session_id: str, older: list[dict]) -> str:
    """压缩较早对话为摘要。摘要不落库（历史原文仍在 messages 表）。"""
    lines = []
    for m in older:
        role = {"user": "用户", "assistant": "助手", "tool": "工具结果"}.get(m["role"], m["role"])
        content = (m.get("content") or "")[:800]
        lines.append(f"{role}: {content}")
    transcript = "\n".join(lines)
    if len(transcript) > 16000:
        transcript = transcript[:4000] + "\n…\n" + transcript[-12000:]

    prompt = (
        "把下面一段交通分析对话压缩成一份「前情摘要」，供后续对话续接上下文。"
        "保留：用户的目标与偏好、已查明的事实数据（数字保留）、已完成的操作、"
        "未完成的任务与下一步。用分点短句，500字以内，不要评论。\n\n对话：\n" + transcript
    )
    try:
        result = await llm.chat_once(
            [{"role": "user", "content": prompt}],
            temperature=0.2, max_tokens=1200, thinking_disabled=True,
        )
        return (result.get("content") or "").strip() or "（摘要生成失败，请参考最近对话）"
    except Exception as exc:
        log.warning("摘要压缩失败: %s", exc)
        return "（较早对话因长度限制省略）"
