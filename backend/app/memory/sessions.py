"""L2 情景记忆：历史会话存储与跨会话记忆召回。

- ``load_history``：取会话消息（供上下文组装）；
- ``remember`` / ``recall_memories``：跨会话记忆条目的读写（memory_entries 表，
  level ∈ L2 会话结论 / L4 持续学习沉淀；仅 approved 状态参与召回）；
- ``maybe_extract_conclusion``：会话结束时抽取「值得跨会话记住的结论」入 L2
  （抽取产物直接进入待审核队列，审核通过才可召回）。
"""
from __future__ import annotations

import json

from .. import db


def load_history(session_id: str, limit: int = 200) -> list[dict]:
    with db.db() as conn:
        rows = conn.execute(
            "SELECT role, content, tool_calls, tool_call_id, name FROM messages"
            " WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    rows.reverse()
    out: list[dict] = []
    for r in rows:
        msg: dict = {"role": r["role"], "content": r["content"]}
        if r["tool_calls"]:
            msg["tool_calls"] = json.loads(r["tool_calls"])
        if r["tool_call_id"]:
            msg["tool_call_id"] = r["tool_call_id"]
        if r["name"]:
            msg["name"] = r["name"]
        if msg["role"] == "tool":
            msg["content"] = (msg["content"] or "")[:2000]  # 工具结果截断入上下文
        out.append(msg)
    # 滑动窗口或断开的请求可能截断一组工具调用，不向模型发送孤立的工具消息。
    clean=[]
    for i,m in enumerate(out):
        if m["role"]=="tool":continue
        calls=m.get("tool_calls")
        if not calls:
            clean.append(m)
            continue
        results=out[i+1:i+1+len(calls)]
        if len(results)==len(calls) and all(r["role"]=="tool" and r.get("tool_call_id")==t.get("id") for t,r in zip(calls,results)):
            clean.extend([m,*results])
        else:
            for r in results:
                if r["role"]!="tool":break
                clean.append({"role":"assistant","content":"中断前的工具返回（仅作参考）"+str(r.get("content") or "")[:1000]})
    return clean


# ---------- 记忆条目 ----------

def remember(level: str, kind: str, content: str, source: str | None = None,
             evidence: dict | None = None, confidence: float = 0.5,
             session_id: str | None = None, status: str = "pending") -> int:
    """写入一条记忆；默认 pending（待审核），L2 会话结论同理走审核。"""
    with db.db() as conn:
        cur = conn.execute(
            "INSERT INTO memory_entries (level, kind, content, source, evidence,"
            " confidence, status, session_id) VALUES (?,?,?,?,?,?,?,?)",
            (
                level, kind, content, source,
                json.dumps(evidence or {}, ensure_ascii=False),
                confidence, status, session_id,
            ),
        )
        return cur.lastrowid


def recall_memories(session_id: str, top_k: int = 12, keyword_min_len: int = 2, *, goal: str = "") -> str:
    """召回跨会话记忆：与当前会话最新用户输入做关键词匹配的 approved 记忆。"""
    with db.db() as conn:
        with_user = conn.execute(
            "SELECT content FROM messages WHERE session_id=? AND role='user'"
            " ORDER BY id DESC LIMIT 3",
            (session_id,),
        ).fetchall()
        rows = conn.execute(
            "SELECT id, level, kind, content, confidence, created_at FROM memory_entries"
            " WHERE status='approved' ORDER BY updated_at DESC LIMIT 200"
        ).fetchall()

    if not rows:
        return ""
    query = goal or " ".join((r["content"] or "") for r in with_user)
    # 简易关键词打分：长度≥2 的 2-gram 命中计分（避免引入分词依赖，够用）
    grams = set()
    q = "".join(query.split())
    for i in range(len(q) - keyword_min_len + 1):
        grams.add(q[i:i + keyword_min_len])

    scored = []
    for r in rows:
        content = r["content"]
        score = r["confidence"] * 0.3
        hit = sum(1 for g in grams if g in content)
        score += min(hit * 0.2, 2.0)
        if not grams:  # 无查询词时按时间序给底分
            score += 0.5
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    picked = [r for s, r in scored[:top_k] if s > 0.3 or not grams]
    if not picked:
        return ""
    lines = [f"- [{r['level']}·{r['kind']}] {r['content']}（{r['created_at'][:10]}）" for r in picked]
    return "\n".join(lines)


def list_memories(status: str | None = None, level: str | None = None,
                  limit: int = 100) -> list[dict]:
    sql = "SELECT * FROM memory_entries"
    conds, params = [], []
    if status:
        conds.append("status=?"); params.append(status)
    if level:
        conds.append("level=?"); params.append(level)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY updated_at DESC LIMIT ?"
    params.append(limit)
    with db.db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def review_memory(mem_id: int, approve: bool, reason: str | None = None) -> None:
    """人工复核或重新审核：更新状态；给了理由就一并写进 evidence.audit_reason。"""
    with db.db() as conn:
        if reason:
            row = conn.execute("SELECT evidence FROM memory_entries WHERE id=?", (mem_id,)).fetchone()
            evidence = json.loads(row["evidence"] or "{}") if row and row["evidence"] else {}
            evidence["audit_reason"] = reason
            conn.execute(
                "UPDATE memory_entries SET status=?, evidence=?, updated_at=datetime('now','localtime') WHERE id=?",
                ("approved" if approve else "rejected", json.dumps(evidence, ensure_ascii=False), mem_id),
            )
            return
        conn.execute(
            "UPDATE memory_entries SET status=?, updated_at=datetime('now','localtime') WHERE id=?",
            ("approved" if approve else "rejected", mem_id),
        )


def delete_memory(mem_id: int) -> None:
    with db.db() as conn:
        conn.execute("DELETE FROM memory_entries WHERE id=?", (mem_id,))
