import asyncio
import pytest
from app import db
from app.agents import snapshot_flow as flow

@pytest.fixture
def history(tmp_path,monkeypatch):
    monkeypatch.setattr(db,'DB_PATH',tmp_path/'sample.db')
    db.init_db()
    with db.db() as c:
        for road,ts,speed in [('东二环路','08:14:11',25.5),('东二环出口','17:10:12',12),('东二环路','18:01:25',None),('东二环路','08:53:28',29.1)]:
            c.execute("""INSERT INTO traffic_series (ts,kind,city_adcode,name,speed,extra) VALUES(?,'road','110000',?,?,json_object('provider','amap'))""",('2026-12-18 '+ts,road,speed))
    return flow.observation('东二环路','2026-12-18 08:14:11')

def test_preflight(history):
    assert flow.preflight("针对东二环晚高峰交通拥堵问题，制定治理方案")["missing_speed"]
    assert flow.preflight("复盘东二环早高峰")["count"]==2
    assert flow.preflight("复盘2026-12-17东二环早高峰")["missing_speed"]
    assert flow.preflight("东二环现在堵吗")=={}
    with pytest.raises(ValueError):
        flow.observation('东二环路','2026-12-18 18:01:25')

def test_only_prior_samples(history):
    async def emit(*args):pass
    outputs={}
    asyncio.run(flow.node("data",history,outputs,emit,"task"))
    assert [r["speed"] for r in outputs["_points"]]==[25.5]


def test_missing_speed_and_failed_lookup_continue(history, monkeypatch, tmp_path):
    import json
    from app import config
    from app.agents import orchestrator, base
    from app.tools import report_export
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    monkeypatch.setattr(orchestrator,"ARTIFACT_DIR",tmp_path/"artifacts")
    monkeypatch.setattr(config,"get",lambda *a: False)
    replies=iter(["缺少实测，成因待核。",json.dumps({"schemes":[{"name":n,"measures":[{"type":"监测","capacity_gain_pct":3}]} for n in "ABC"]}),"# 报告\n"+"复核条件"*50])
    async def stream(*args,**kwargs):
        text=next(replies)
        yield {"type":"delta","content":text}
    async def brief(*args,**kwargs):
        return {"content":"建议先核实排队情况。"}
    calls=[]
    async def execute(name,args):
        calls.append(name)
        if name=="query_events":
            raise TimeoutError()
        if name=="search_knowledge":
            return {"ok":True,"data":{"片段":["交通组织"]}}
        assert name=="export_report"
        assert args["title"]=="报告"
        return {"ok":True,"data":await report_export.export_report(args)}
    monkeypatch.setattr(base.llm,"chat_stream",stream)
    monkeypatch.setattr(base.llm,"chat_once",brief)
    monkeypatch.setattr(base.registry,"execute",execute)
    async def run():
        tid=await orchestrator.start("针对东二环晚高峰交通拥堵问题，制定治理方案")
        while tid in orchestrator._running:
            await asyncio.sleep(.01)
        return orchestrator.snapshot(tid)
    state=asyncio.run(run())
    assert state["task"]["status"]=="done"
    assert all(n["status"]=="done" for n in state["nodes"])
    assert calls==["query_events","search_knowledge","export_report"]
    assert state["nodes"][4]["output"]["json"]["engine"]=="qualitative"
    report=state["nodes"][5]["output"]["content"]
    assert "实测车速" in report and "事件记录查询失败" in report and "定性评审" in report
    assert state["task"]["result"]["reports"]
    assert not any(e["type"]=="retry" for e in state["events"])
