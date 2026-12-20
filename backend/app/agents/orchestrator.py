"""工作流编排器。

固定 DAG：数据采集 → 拥堵分析 → 归因分析 → 方案生成 → 方案评审 → 报告生成 → 记忆审核。
节点顺序执行，每步产物落盘；事件经 ``publish`` 推给所有订阅者（SSE），并持久化非增量事件，
页面刷新后可回放。任务与节点状态存 SQLite。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime

from .. import config, db
from .base import parse_json_block
from .domain import NODES

log = logging.getLogger("orchestrator")

ARTIFACT_DIR = config.DATA_DIR / "artifacts"
MAX_EVENTS_REPLAY = 400
_subs: dict[str, set[asyncio.Queue]] = {}
_running: set[str] = set()
_cancel: set[str] = set()
_jobs: dict[str,asyncio.Task]={}
_gates: dict[str,asyncio.Event]={}

async def checkpoint(task_id):
    gate=_gates.get(task_id)
    if gate and not gate.is_set():
        _set_task(task_id,status="paused")
        await publish(task_id,{"type":"control","status":"paused"})
        await gate.wait()

async def control(task_id,action):
    job=_jobs.get(task_id)
    if not job or job.done() or task_id in _cancel:
        return None
    gate=_gates[task_id]
    if action=="cancel":
        _cancel.add(task_id)
        job.cancel()
        await asyncio.gather(job,return_exceptions=True)
        return "cancelled"
    if action=="pause":
        if not gate.is_set():return snapshot(task_id)["task"]["status"]
        gate.clear()
        status="pausing"
    else:
        gate.set()
        status="running"
    _set_task(task_id,status=status)
    await publish(task_id,{"type":"control","status":status})
    return status



def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


async def publish(task_id: str, event: dict) -> None:
    if event.get("type") != "delta":
        event.setdefault("at",_now())  # 正文增量量大且可由节点输出还原，不持久化
        with db.db() as conn:
            conn.execute(
                "INSERT INTO task_events (task_id, event) VALUES (?,?)",
                (task_id, json.dumps(event, ensure_ascii=False, default=str)),
            )
    for q in _subs.get(task_id, ()):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass


def _set_node(task_id: str, key: str, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    with db.db() as conn:
        conn.execute(
            f"UPDATE task_nodes SET {cols} WHERE task_id=? AND node_key=?",
            (*fields.values(), task_id, key),
        )


def _set_task(task_id: str, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    with db.db() as conn:
        conn.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), task_id))


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


async def start(goal: str, session_id: str | None = None, disabled_tools: list[str] | None = None, *, sample=None) -> str:
    """发起一次工作流。disabled_tools：本次任务禁用的工具名（消融实验用），随任务记录落库。"""
    task_id = uuid.uuid4().hex[:12]
    chain = [a.key for a in NODES] + ["audit"]
    disabled = sorted(set(disabled_tools or []))
    dag = {
        "nodes": [{"key": a.key, "title": a.title} for a in NODES]
        + [{"key": "audit", "title": "记忆审核"}],
        "edges": [[chain[i], chain[i + 1]] for i in range(len(chain) - 1)],
        "disabled_tools": disabled,
    }
    with db.db() as conn:
        conn.execute(
            "INSERT INTO tasks (id, session_id, goal, dag, status) VALUES (?,?,?,?,'running')",
            (task_id, session_id, goal, _dumps(dag)),
        )
        for n in dag["nodes"]:
            conn.execute(
                "INSERT INTO task_nodes (task_id, node_key, agent, title) VALUES (?,?,?,?)",
                (task_id, n["key"], n["key"], n["title"]),
            )
    gate=_gates[task_id]=asyncio.Event()
    gate.set()
    _jobs[task_id]=asyncio.create_task(_run(task_id, goal, session_id, frozenset(disabled), sample))
    await asyncio.sleep(0)
    return task_id


async def _run(task_id: str, goal: str, session_id: str | None, disabled: frozenset[str] = frozenset(), sample=None) -> None:
    _running.add(task_id)
    outputs: dict[str, object] = {}
    reports: list[dict] = []
    goal_text = f"{goal}\n（任务标识：{task_id}）"
    try:
        cross = config.get("memory.cross_session_enabled", True)
        if cross:
            from ..memory.sessions import recall_memories
            outputs["_memory"] = recall_memories(session_id or "", top_k=4, goal=goal)[:1200]
        if sample is None:
            from .snapshot_flow import preflight
            try:
                checked=preflight(goal)
            except Exception:
                log.warning("历史车速预查失败，交由取证节点继续",exc_info=True)
                checked={}
            if checked.get("missing_speed"):
                outputs["_no_sim"]=checked["note"]
        elif sample.get("missing_speed"):
            outputs["_no_sim"]="指定快照没有可用的实测车速，已跳过定量仿真。"
            sample=None
        for cls in NODES:
            await checkpoint(task_id)
            if task_id in _cancel:
                _finish_cancelled(task_id)
                return
            key = cls.key
            _set_node(task_id, key, status="running", started_at=_now())
            await publish(task_id, {"type": "node_status", "node": key, "status": "running"})

            async def emit(kind: str, payload: dict, _key: str = key) -> None:
                if kind in ("checkpoint","tool_start","retry"):
                    await checkpoint(task_id)
                if kind=="checkpoint":return
                if kind == "report":
                    reports.extend(payload.get("files", []))
                await publish(task_id, {"type": kind, "node": _key, **payload})

            try:
                if key=="data" and outputs.get("_no_sim"):
                    from .base import note_gap
                    await note_gap(outputs,emit,outputs["_no_sim"])
                    result={"content":outputs["_no_sim"],"tool_calls":0}
                elif key=="analysis" and outputs.get("_no_sim"):
                    result={"content":"目标时段无可用车速，无法比较历史基线或判定异常。继续核查事件与治理依据。","tool_calls":0}
                elif sample is not None:
                    from .snapshot_flow import node
                    result = await node(key, sample, outputs, emit, task_id)
                else:
                    result = await cls().run(goal_text, outputs, emit, disabled)
            except Exception as exc:
                _set_node(task_id, key, status="failed", finished_at=_now())
                await publish(task_id, {"type": "node_status", "node": key,
                                        "status": "failed", "error": str(exc)[:300]})
                raise

            parsed = parse_json_block(result["content"]) if cls.json_output else None
            output = {"content": result["content"], "json": parsed, "tool_calls": result["tool_calls"]}
            path = ARTIFACT_DIR / task_id / f"{key}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(result["content"] or _dumps(parsed or {}), encoding="utf-8")
            _set_node(task_id, key, status="done", finished_at=_now(),
                      output=_dumps(output), artifact=str(path))
            outputs[key] = parsed if parsed is not None else result["content"]
            await publish(task_id, {"type": "node_status", "node": key, "status": "done",
                                    "output": _preview(output)})

        if task_id in _cancel:
            _finish_cancelled(task_id)
            return
        await checkpoint(task_id)
        if not reports:
            raise ValueError("缺少可下载的报告")
        if cross and config.get("memory.cross_session_enabled", True) and not outputs.get("_no_sim"):
            await _audit(task_id, goal, session_id, outputs)
        else:
            note = "证据不足，未将假设写入经验库" if outputs.get("_no_sim") else "跨会话记忆已关闭，跳过沉淀"
            _set_node(task_id, "audit", status="done", finished_at=_now(), output=_dumps({"note": note}))
            await publish(task_id, {"type": "node_status", "node": "audit", "status": "done", "output": note})

        await checkpoint(task_id)
        review = outputs.get("review") if isinstance(outputs.get("review"), dict) else {}
        result = {
            "summary": str(outputs.get("report") or "")[:1500],
            "recommended": review.get("recommended"),
            "reports": reports,
            "gaps":outputs.get("_gaps",[]),
        }
        _set_task(task_id, status="done", result=_dumps(result), finished_at=_now())
        await publish(task_id, {"type": "task_done", "result": result})
        log.info("工作流完成 %s", task_id)
    except asyncio.CancelledError:
        with db.db() as conn:
            conn.execute("UPDATE task_nodes SET status='cancelled',finished_at=? WHERE task_id=? AND status='running'",(_now(),task_id))
        _finish_cancelled(task_id)
        await publish(task_id,{"type":"task_cancelled"})
    except Exception as exc:
        _set_task(task_id, status="failed", result=_dumps({"error": str(exc)[:300]}),
                  finished_at=_now())
        await publish(task_id, {"type": "task_failed", "error": str(exc)[:300]})
        log.exception("工作流失败 %s", task_id)
    finally:
        _jobs.pop(task_id,None)
        _gates.pop(task_id,None)
        _running.discard(task_id)
        _cancel.discard(task_id)


async def _audit(task_id: str, goal: str, session_id: str | None, outputs: dict) -> None:
    """记忆审核节点：把本次任务写入会话，交给审核智能体沉淀可复用知识。失败不影响任务结果。"""
    from ..memory import consolidation

    key = "audit"
    _set_node(task_id, key, status="running", started_at=_now())
    await publish(task_id, {"type": "node_status", "node": key, "status": "running"})
    try:
        sid = session_id or _create_session(goal)
        with db.db() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content) VALUES (?,?,?)",
                (sid, "user", goal),
            )
            conn.execute(
                "INSERT INTO messages (session_id, role, content) VALUES (?,?,?)",
                (sid, "assistant", str(outputs.get("report") or "")[:4000]),
            )
        res = await consolidation.consolidate_session(sid)
        note = f"抽取 {res['extracted']} 条候选知识，审核通过 {res['approved']} 条，拒绝 {res['rejected']} 条"
        _set_node(task_id, key, status="done", finished_at=_now(), output=_dumps({"note": note}))
        await publish(task_id, {"type": "node_status", "node": key, "status": "done", "output": note})
    except Exception as exc:
        note = f"记忆审核未完成：{str(exc)[:150]}"
        _set_node(task_id, key, status="failed", finished_at=_now(), output=_dumps({"note": note}))
        await publish(task_id, {"type": "node_status", "node": key, "status": "failed", "output": note})


def _create_session(goal: str) -> str:
    sid = uuid.uuid4().hex[:16]
    with db.db() as conn:
        conn.execute("INSERT INTO sessions (id, title) VALUES (?,?)", (sid, goal[:20]))
    return sid


def _finish_cancelled(task_id: str) -> None:
    _set_task(task_id, status="cancelled", finished_at=_now())


def _preview(output: dict) -> str:
    return (output.get("content") or _dumps(output.get("json") or {}))[:600]


def subscribe(task_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=800)
    _subs.setdefault(task_id, set()).add(q)
    return q


def unsubscribe(task_id: str, q: asyncio.Queue) -> None:
    _subs.get(task_id, set()).discard(q)


def snapshot(task_id: str) -> dict:
    with db.db() as conn:
        task = conn.execute(
            "SELECT id, session_id, goal, status, result, created_at, finished_at FROM tasks WHERE id=?",
            (task_id,),
        ).fetchone()
        if not task:
            return {}
        nodes = conn.execute(
            "SELECT node_key, title, status, output, artifact, started_at, finished_at"
            " FROM task_nodes WHERE task_id=? ORDER BY id",
            (task_id,),
        ).fetchall()
        events = conn.execute(
            "SELECT event FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT ?",
            (task_id, MAX_EVENTS_REPLAY),
        ).fetchall()
    node_list = []
    for n in nodes:
        item = dict(n)
        try:
            item["output"] = json.loads(item["output"]) if item["output"] else None
        except json.JSONDecodeError:
            pass
        node_list.append(item)
    task = dict(task)
    try:
        task["result"] = json.loads(task["result"]) if task["result"] else None
    except json.JSONDecodeError:
        pass
    from .evidence import scope_warning
    review=next((n["output"] for n in node_list if n["node_key"]=="review"),None)
    if isinstance(review,dict) and isinstance(review.get("json"),dict):
        task["warning"]=scope_warning(task["goal"],(review["json"].get("corridor") or {}).get("name"))
    return {"task": task, "nodes": node_list, "events": [json.loads(e["event"]) for e in reversed(events)]}


def list_tasks(limit: int = 30) -> list[dict]:
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, goal, status, created_at, finished_at FROM tasks ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def init() -> None:
    """服务启动时调用：上次运行中被中断的任务标记为失败。"""
    with db.db() as conn:
        conn.execute(
            "UPDATE tasks SET status='failed', finished_at=datetime('now','localtime'),"
            " result='{\"error\": \"服务重启，任务中断\"}' WHERE status IN ('running','paused','pausing')"
        )
