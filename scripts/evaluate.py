"""测评脚本：从时序库与任务事件里汇总指标，输出到 data/evaluation/。

用法：python scripts/evaluate.py   （全部离线：读时序库与任务事件；检索对比直接调用检索模块）

产出 metrics.json 与 metrics.md：
  1) 工作流：各任务总耗时、节点耗时、工具调用次数与情报卡数量；按工具统计成功率与时延；
  2) 知识库检索：一组带期望关键词的问题，hit@1 / hit@3；
  3) 与官方榜一致性：读 data/evaluation/official_snapshot.json（手工录入的高德实时榜），
     与同一时刻本系统的主干道状态、各区主干道指数比较（TOP 重合率、秩相关）。
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "traffic_agent.db"
OUT_DIR = ROOT / "data" / "evaluation"
TS = "%Y-%m-%d %H:%M:%S"
NODE_ORDER = ["data", "analysis", "attribution", "plan", "review", "report"]

# 知识库检索测评：(问题, 命中所需关键词——须全部出现在同一片段里)
RAG_CASES = [
    ("潮汐车道适用什么条件", ["双向流量比", "8:2"]),
    ("信号配时优化能带来多大改善", ["信号配时", "预期效果"]),
    ("拥堵延时指数怎么分级", ["1.51~1.80", "缓行"]),
    ("区里的主干道拥堵指数能和全市指数直接比吗", ["主干道拥堵指数", "里程加权"]),
    ("过饱和路段的延误怎么估算", ["排队", "v/c"]),
    ("潮汐车道有什么风险", ["清尾", "风险"]),
    ("公交优先包括哪些具体做法", ["公交专用道", "公交信号优先"]),
    ("怎么判断是常态拥堵还是异常拥堵", ["历史", "常态"]),
    ("路口渠化改造怎么做", ["渠化", "进口道"]),
    ("潮汐车道的适用条件", ["双向流量比", "8:2"]),
    ("匝道控制的效果", ["匝道控制", "主线速度"]),
    ("停车治理有哪些手段", ["路侧泊位", "共享停车"]),
]


def _fmt(t: str) -> datetime:
    return datetime.strptime(t, TS)


def _seconds(a: str | None, b: str | None) -> float | None:
    return (_fmt(b) - _fmt(a)).total_seconds() if a and b else None


def spearman(a: list[float], b: list[float]) -> float | None:
    """秩相关（并列取平均秩）。样本少于 3 个返回 None。"""
    n = len(a)
    if n < 3:
        return None

    def rank(xs: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: xs[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r

    ra, rb = rank(a), rank(b)
    d2 = sum((x - y) ** 2 for x, y in zip(ra, rb))
    return round(1 - 6 * d2 / (n * (n * n - 1)), 3)


# ---------- 1) 工作流 ----------

def workflow_metrics(conn: sqlite3.Connection) -> dict:
    tasks: dict[str, dict] = {}
    for r in conn.execute("SELECT id, goal, status, created_at, finished_at FROM tasks ORDER BY created_at"):
        evs = [json.loads(e[0]) for e in conn.execute(
            "SELECT event FROM task_events WHERE task_id=? ORDER BY id", (r["id"],))]
        nodes = {}
        for n in conn.execute(
                "SELECT node_key, title, status, started_at, finished_at FROM task_nodes WHERE task_id=?", (r["id"],)):
            nodes[n["node_key"]] = {"title": n["title"], "status": n["status"],
                                    "seconds": _seconds(n["started_at"], n["finished_at"]),
                                    "tool_calls": 0, "tool_fail": 0}
        for e in evs:
            if e.get("type") == "tool_result" and e.get("node") in nodes:
                nodes[e["node"]]["tool_calls"] += 1
                nodes[e["node"]]["tool_fail"] += 0 if e.get("ok") else 1
        calls = [e for e in evs if e.get("type") == "tool_result"]
        report = next((e for e in evs if e.get("type") == "report"), None)
        tasks[r["id"]] = {
            "goal": r["goal"], "status": r["status"], "created_at": r["created_at"],
            "total_seconds": _seconds(r["created_at"], r["finished_at"]),
            "tool_calls": len(calls), "tool_fail": sum(1 for e in calls if not e.get("ok")),
            "intel_cards": sum(1 for e in evs if e.get("type") == "intel"),
            "retries": sum(1 for e in evs if e.get("type") == "retry"),
            "report_chars": len(report.get("markdown", "")) if report else 0,
            "nodes": nodes,
        }

    by_tool: dict[str, list[dict]] = {}
    for (raw,) in conn.execute("SELECT event FROM task_events"):
        e = json.loads(raw)
        if e.get("type") == "tool_result":
            by_tool.setdefault(e.get("name", "?"), []).append(e)
    tools = {}
    for name, es in sorted(by_tool.items()):
        lat = sorted(e["elapsed_ms"] for e in es if isinstance(e.get("elapsed_ms"), (int, float)))
        ok = sum(1 for e in es if e.get("ok"))
        tools[name] = {"calls": len(es), "ok": ok, "success_rate": round(ok / len(es), 3),
                       "p50_ms": lat[len(lat) // 2] if lat else None,
                       "p95_ms": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else None,
                       "max_ms": lat[-1] if lat else None}
    return {"tasks": tasks, "tools": tools,
            "tool_calls_total": sum(t["calls"] for t in tools.values()),
            "tool_success_rate": (round(sum(t["ok"] for t in tools.values()) / sum(t["calls"] for t in tools.values()), 4)
                                  if tools else None)}


def node_and_task_summary(tasks: dict) -> tuple[dict, dict]:
    """只统计已完成的任务：节点平均耗时、任务总耗时。"""
    done = [t for t in tasks.values() if t["status"] == "done"]
    nodes = {}
    for key in NODE_ORDER:
        secs = [t["nodes"][key]["seconds"] for t in done
                if key in t["nodes"] and t["nodes"][key]["seconds"]]
        if secs:
            nodes[key] = {"title": done[0]["nodes"][key]["title"], "mean_seconds": round(statistics.fmean(secs)),
                          "n": len(secs)}
    totals = [t["total_seconds"] for t in done if t["total_seconds"]]
    return nodes, {"n_done": len(done),
                   "total_seconds_mean": round(statistics.fmean(totals)) if totals else None,
                   "total_seconds_min": min(totals, default=None), "total_seconds_max": max(totals, default=None)}


# ---------- 2) 知识库检索（离线：直接读库，对比纯向量与混合排序） ----------

def rag_eval(conn: sqlite3.Connection) -> dict:
    sys.path.insert(0, str(ROOT / "backend"))
    import numpy as np

    from app.tools import rag
    rows = conn.execute("SELECT content FROM kb_chunks WHERE provider='local'").fetchall()
    if not rows:
        return {"error": "知识库里没有本地向量分块"}
    contents = [r["content"] for r in rows]
    mat = np.stack([np.asarray(v) for v in rag.local_embed(contents)])
    norm = np.linalg.norm(mat, axis=1)

    def hit(texts: list[str], k: int, keywords: list[str]) -> bool:
        return any(all(w in t for w in keywords) for t in texts[:k])

    rows_out, tot = [], {"cosine": [0, 0], "hybrid": [0, 0]}
    for q, keywords in RAG_CASES:
        qv = np.asarray(rag.local_embed([q])[0])
        cos = (mat @ qv) / (norm * np.linalg.norm(qv))
        bm = rag.bm25_scores(q, contents)
        hyb = 0.5 * cos + 0.5 * bm / (float(bm.max()) or 1.0)
        by_cos = [contents[i] for i in np.argsort(-cos)[:5]]
        by_hyb = [contents[i] for i in np.argsort(-hyb)[:5]]
        res = {"query": q, "cosine_hit@1": hit(by_cos, 1, keywords), "cosine_hit@3": hit(by_cos, 3, keywords),
               "hybrid_hit@1": hit(by_hyb, 1, keywords), "hybrid_hit@3": hit(by_hyb, 3, keywords)}
        for name, texts in (("cosine", by_cos), ("hybrid", by_hyb)):
            tot[name][0] += hit(texts, 1, keywords)
            tot[name][1] += hit(texts, 3, keywords)
        rows_out.append(res)
    n = len(RAG_CASES)
    return {"n": n, "engine": "local + bm25", "chunks": len(contents),
            "cosine": {"hit@1": round(tot["cosine"][0] / n, 3), "hit@3": round(tot["cosine"][1] / n, 3)},
            "hybrid": {"hit@1": round(tot["hybrid"][0] / n, 3), "hit@3": round(tot["hybrid"][1] / n, 3)},
            "rows": rows_out}


# ---------- 3) 与官方榜一致性 ----------

def official_consistency(conn: sqlite3.Connection) -> dict:
    """官方「常发拥堵道路」榜单 vs 本系统晚高峰主干道平均状态排序。

    高德实时榜接口返回的是静态快照（见 official_snapshot.json 的 note），所以不做同一时刻对比；
    只看官方常发拥堵榜里本系统在测的道路，在本系统的晚高峰排序里排在什么位置。
    """
    path = OUT_DIR / "official_snapshot.json"
    if not path.exists():
        return {"skipped": "缺少 official_snapshot.json"}
    snap = json.loads(path.read_text(encoding="utf-8"))
    day = _fmt(snap["fetched_at"]).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT name, AVG(congestion_index) s FROM traffic_series"
        " WHERE kind='road' AND congestion_index IS NOT NULL AND ts BETWEEN ? AND ? GROUP BY name",
        (f"{day} {snap['window']['start']}", f"{day} {snap['window']['end']}"),
    ).fetchall()
    if not rows:
        return {"skipped": "时序库里没有对应晚高峰时段的主干道快照"}
    ranking = sorted(rows, key=lambda r: -r[1])
    rank_of = {r[0]: i + 1 for i, r in enumerate(ranking)}
    mean_of = {r[0]: round(r[1], 2) for r in rows}
    out = {"window": f"{day} {snap['window']['start']}~{snap['window']['end']}", "monitored_roads": len(ranking),
           "ours_top10": [{"road": r[0], "mean_status": round(r[1], 2)} for r in ranking[:10]], "lists": {}}
    for label, roads in snap["lists"].items():
        common = [r for r in dict.fromkeys(roads) if r in rank_of]
        out["lists"][label] = {
            "official": roads, "common": len(common),
            "in_our_top5": sum(1 for r in common if rank_of[r] <= 5),
            "in_our_top10": sum(1 for r in common if rank_of[r] <= 10),
            "detail": [{"road": r, "official_rank": list(dict.fromkeys(roads)).index(r) + 1,
                        "ours_rank": rank_of[r], "ours_mean_status": mean_of[r]} for r in common],
            "spearman_on_common": spearman(
                [list(dict.fromkeys(roads)).index(r) for r in common], [rank_of[r] for r in common]),
        }
    return out


def to_md(m: dict) -> str:
    w, s = m["workflow"], m["summary"]
    lines = [f"# 测评汇总（{m['generated_at']}）", "",
             f"已完成任务 {s['n_done']} 个；总耗时均值 {s['total_seconds_mean']} 秒"
             f"（{s['total_seconds_min']}~{s['total_seconds_max']}）；"
             f"工具调用 {w['tool_calls_total']} 次，成功率 {w['tool_success_rate']}", "",
             "## 各任务"]
    for k, t in w["tasks"].items():
        lines.append(f"- {k}：{t['status']}，{t['total_seconds']} 秒，工具 {t['tool_calls']} 次（失败 {t['tool_fail']}），"
                     f"情报卡 {t['intel_cards']}，重试 {t['retries']}，报告 {t['report_chars']} 字 — {t['goal'][:26]}")
    lines += ["", "## 节点平均耗时（已完成任务）"]
    lines += [f"- {v['title']}：{v['mean_seconds']} 秒（{v['n']} 次）" for v in m["node_means"].values()]
    lines += ["", "## 工具成功率与时延"]
    lines += [f"- {k}：{v['calls']} 次，成功率 {v['success_rate']}，p50 {v['p50_ms']} ms，p95 {v['p95_ms']} ms"
              for k, v in w["tools"].items()]
    r = m["rag"]
    lines += ["", f"## 知识库检索（{r['engine']}，{r.get('chunks')} 个分块）：{r['n']} 个问题"]
    lines += [f"- 仅本地向量：hit@1 = {r['cosine']['hit@1']}，hit@3 = {r['cosine']['hit@3']}",
              f"- 向量 + BM25 混合：hit@1 = {r['hybrid']['hit@1']}，hit@3 = {r['hybrid']['hit@3']}"]
    lines += ["", "## 与官方榜一致性", "```json", json.dumps(m["official"], ensure_ascii=False, indent=1), "```"]
    return "\n".join(lines)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    w = workflow_metrics(conn)
    node_means, summary = node_and_task_summary(w["tasks"])
    try:
        rag = rag_eval(conn)
    except Exception as exc:
        rag = {"error": f"知识库检索评测失败：{exc}"}
    m = {"generated_at": datetime.now().strftime(TS), "workflow": w, "summary": summary,
         "node_means": node_means, "rag": rag, "official": official_consistency(conn)}
    (OUT_DIR / "metrics.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    md = to_md(m) if "rows" in rag else json.dumps(m, ensure_ascii=False, indent=1)  # 检索评测失败时原样输出
    (OUT_DIR / "metrics.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
