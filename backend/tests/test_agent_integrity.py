"""离线验收。所有文件写入 pytest 临时目录，所有模型、网络调用均替换。"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import db, config
from app.agents import base, domain, evidence
from app.memory import consolidation
from app.tools import rag, sim_eval, report_export


async def emit(*args):
    pass


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    db.init_db()


def test_grounding():
    rows = list(evidence.observations({"拥堵路段TOP": [
        {"section_desc": "西二环向北", "speed": 16.4}]}, "get_district_traffic"))
    assert evidence.select_observation("最拥堵道路实测车速：西二环 = 16.4 km/h", rows)
    assert not evidence.select_observation("最拥堵道路实测车速：西二环 = 23 km/h", rows)
    assert not evidence.select_observation("最拥堵道路实测车速：东二环 = 16.4 km/h", rows)


def test_review_and_export(monkeypatch, isolated):
    schemes = [{"name": name, "measures": [{"type": "配时", "capacity_gain_pct": i}]}
               for i, name in enumerate(["A", "B", "C"], 1)]
    outputs = {"plan": {"schemes": schemes}, "analysis": "最拥堵道路实测车速：二环 = 20 km/h",
               "_observations": [{"name": "二环", "speed": 20}]}
    replies = iter(['{"recommended":"D","reason":"无效"}',
                    '{"recommended":"B","reason":"兼顾成本","comparison":[{"improvement_pct":999}]}',
                    "# 报告\n" + "测试" * 90 + "\n[[对比表]]"])

    async def stream(*args, **kwargs):
        yield {"type": "delta", "content": next(replies)}

    async def execute(name, args):
        if name == "run_corridor_simulation":
            assert args["schemes"] == schemes and args["corridor"]["observed_speed_kmh"] == 20
            return {"ok": True, "data": sim_eval._analytic(args["corridor"], schemes)}
        return {"ok": True, "data": await report_export.export_report(args)}

    monkeypatch.setattr(base.llm, "chat_stream", stream)
    monkeypatch.setattr(base.registry, "execute", execute)
    result = asyncio.run(domain.ReviewAgent().run("测评", outputs, emit))
    review = json.loads(result["content"])
    assert review["recommended"] == "B" and len(review["comparison"]) == 3
    assert review["comparison"][0]["improvement_pct"] != 999
    outputs["review"] = review
    report = asyncio.run(domain.ReportAgent().run("测评", outputs, emit))
    assert "|A|" in report["content"] and "[[对比表]]" not in report["content"]
    with pytest.raises(ValueError):
        evidence.verify_files([], "test")


def test_memory_false(monkeypatch, isolated):
    with db.db() as conn:
        conn.execute("INSERT INTO sessions (id,title) VALUES ('s','test')")
        conn.execute("INSERT INTO messages (session_id,role,content) VALUES ('s','user','test')")
    answers = iter(['[{"content":"内容","evidence":"证据"}]',
                    '[{"index":0,"approve":"false","reason":"拒绝"}]'])

    async def llm(*args, **kwargs):
        return {"content": next(answers)}

    monkeypatch.setattr(consolidation.llm, "chat_once", llm)
    assert asyncio.run(consolidation.consolidate_session("s"))["rejected"] == 1
    assert 0 not in consolidation._verdict_map([{"index": 1, "approve": True}], 3)


def test_rag_mixed_offline(monkeypatch, isolated):
    async def unavailable(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(rag, "embed_texts_api", unavailable)
    for name in ("东二环", "西二环"):
        asyncio.run(rag.add_document(name, name + "治理方案"))
    with db.db() as conn:
        conn.execute("UPDATE kb_chunks SET provider='api',embedding='[1,2]' WHERE doc_id=1")
    assert asyncio.run(rag.search({"query": "治理方案"}))["命中数"] == 2
    assert asyncio.run(rag.search({"query": "无关词"}))["命中数"] == 0


@pytest.mark.parametrize("export_ok", [True, False])
def test_workflow_recheck_and_failed_export(monkeypatch, isolated, tmp_path, export_ok):
    from app.agents import orchestrator
    monkeypatch.setattr(orchestrator, "ARTIFACT_DIR", tmp_path / "artifacts")
    monkeypatch.setattr(config, "get", lambda *a: False)
    plan = [{"name": n, "measures": [{"type": "配时", "capacity_gain_pct": 2}]} for n in "ABC"]
    replies = iter([("get_district_traffic",), "路况", "最拥堵道路实测车速：二环 = 88 km/h",
                    "最拥堵道路实测车速：二环 = 20 km/h", "成因待核", ("search_knowledge",),
                    json.dumps({"schemes": plan}), '{"recommended":"B","reason":"参考"}',
                    "# 报告\n" + "治理" * 80])

    async def stream(*args, **kwargs):
        reply = next(replies)
        if isinstance(reply, tuple):
            yield {"type": "tool_calls", "tool_calls": [
                {"id": "abc", "function": {"name": reply[0], "arguments": "{}"}}]}
        else:
            yield {"type": "delta", "content": reply}

    async def execute(name, args):
        if name == "get_district_traffic":
            return {"ok": True, "data": {"拥堵路段TOP": [{"路段方向": "二环", "速度": 20}]}}
        if name == "search_knowledge":
            return {"ok": True, "data": {"片段": ["配时"]}}
        if name == "run_corridor_simulation":
            return {"ok": True, "data": sim_eval._analytic(args["corridor"], args["schemes"])}
        if not export_ok:
            return {"ok": False, "error": "模拟磁盘写入失败"}
        return {"ok": True, "data": await report_export.export_report(args)}

    async def run():
        tid = await orchestrator.start("测试二环")
        await asyncio.sleep(0)
        while tid in orchestrator._running:
            await asyncio.sleep(.01)
        return orchestrator.snapshot(tid)

    monkeypatch.setattr(base.llm, "chat_stream", stream)
    monkeypatch.setattr(base.registry, "execute", execute)
    state = asyncio.run(run())
    assert state["task"]["status"] == ("done" if export_ok else "failed")
    assert any(e["type"] == "retry" and e["node"] == "analysis" for e in state["events"])
    assert state["nodes"][5]["status"] == ("done" if export_ok else "failed")
