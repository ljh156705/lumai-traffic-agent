import asyncio,json,os
import pytest
from app import config,db,vault
from app.agents import orchestrator as flow
from app.api import routes,triage
from app.memory import working

@pytest.fixture
def isolated(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    monkeypatch.setattr(config,"CONFIG_PATH",tmp_path/"config.json")
    monkeypatch.setattr(config,"_cache",None)
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.db")
    monkeypatch.setattr(flow,"ARTIFACT_DIR",tmp_path)
    db.init_db()

@pytest.mark.skipif(os.name!="nt",reason="Windows DPAPI")
def test_dpapi(isolated):
    sample="opaque-unit-test-value"
    config.CONFIG_PATH.write_text(json.dumps({"amap":{"key":sample}}))
    assert config.load()["amap"]["key"]==sample
    assert sample not in config.CONFIG_PATH.read_text("utf8")
    config.save({"llm":{"api_key":sample}})
    masked=asyncio.run(routes.get_config())
    assert masked["llm"]["api_key"]=="********"
    asyncio.run(routes.put_config(routes.ConfigUpdate(update=masked)))
    config._cache=None
    assert config.get("llm.api_key")==sample and config.get("amap.key")==sample
    assert sample not in config.CONFIG_PATH.read_text("utf8")

def test_pause_resume_cancel(isolated,monkeypatch):
    config.load()["memory"]["cross_session_enabled"]=False
    async def test():
        sent=asyncio.Event()
        finish=asyncio.Event()
        called=asyncio.Event()
        class Sample:
            key="data"
            title="sample"
            async def run(self,goal,outputs,emit,disabled):
                sent.set()
                await finish.wait()
                await emit("checkpoint",{})
                called.set()
                await asyncio.Event().wait()
        monkeypatch.setattr(flow,"NODES",[Sample])
        tid=await flow.start("test")
        await sent.wait()
        assert await flow.control(tid,"pause")=="pausing"
        finish.set()
        await asyncio.sleep(0)
        assert not called.is_set() and flow.snapshot(tid)["task"]["status"]=="paused"
        assert await flow.control(tid,"resume")=="running"
        await called.wait()
        assert await flow.control(tid,"cancel")=="cancelled"
        snap=flow.snapshot(tid)
        assert snap["task"]["status"]==snap["nodes"][0]["status"]=="cancelled"
        assert await flow.control(tid,"cancel") is None
    asyncio.run(asyncio.wait_for(test(),5))

def test_triage():
    r=dict(name="道路",days=0,normal=None,reasons=[])
    assert "不足" in triage.classify([r])["title"]
    assert "维持现状" in triage.classify([{**r,"days":5,"normal":3}])["title"]
    assert "核查" in triage.classify([{**r,"reasons":["突发加重"]}])["title"]

def test_resume_no_requery(isolated,monkeypatch):
    config.load()["llm"]["api_key"]="fake"
    config.load()["memory"]["cross_session_enabled"]=False
    with db.db() as c:c.execute("insert into sessions(id) values('mock')")
    async def stream(messages,tools):
        assert tools is None
        assert "已有证据" in messages[-1]["content"]
        yield {"type":"delta","content":"续答成功"}
    async def read():
        return [s async for s in routes._run_chat("mock","继续",{"resume":{"partial":"已有证据"}})]
    monkeypatch.setattr(routes.llm,"chat_stream",stream)
    result=asyncio.run(read())
    assert "续答成功" in result[-1] and not any('tool_start' in s for s in result)


def test_goal_road_binding(isolated):
    from app.agents.evidence import select_observation,scope_warning,target_roads
    goal="分析北京万丰路在2026-12-18 07:51:51的拥堵情况"
    with db.db() as c:
        c.execute("INSERT INTO traffic_series(ts,city_adcode,kind,name,extra) VALUES('2026-12-18 07:51:51','110000','road','万丰路',json_object('provider','amap'))")
    assert scope_warning(goal,"菜户营南路")
    assert not scope_warning(goal,"万丰路")
    rows=[dict(name="菜户营南路",speed=5),dict(name="万丰路",speed=10)]
    assert not select_observation("最拥堵道路实测车速：菜户营南路 = 5 km/h",rows,target_roads(goal))
    assert select_observation("最拥堵道路实测车速：万丰路 = 10 km/h",rows,target_roads(goal))["speed"]==10
