import asyncio
import json
import pytest
from app import db
from app.api import routes,assistant
from app.memory import working

@pytest.fixture
def conversation(tmp_path,monkeypatch):
    monkeypatch.setattr(routes.config,"_cache",{"traffic":{"provider":"amap"}})
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.db")
    db.init_db()
    with db.db() as c:
        c.execute("INSERT INTO sessions(id) VALUES('test')")
    async def stream(q):
        return [json.loads(s[6:]) async for s in routes._run_chat("test",q,{})]
    return lambda q: asyncio.run(stream(q))

def test_map_quota(conversation,monkeypatch):
    road=next(n for n in assistant.road_names() if n not in assistant.monitor.BEIJING_TRUNK_ROADS)
    async def unavailable(name,args):
        assert args["road_name"]==road
        return {"ok":False,"error":"配额超限"}
    monkeypatch.setattr(routes.registry,"execute",unavailable)
    events=conversation("即时查询"+road+"路况")
    assert [e["type"] for e in events]==["start","progress","action","tool_start","tool_result","delta","done"]
    assert "配额" in events[-1]["content"]
    assert "未纳入" in events[2]["answer"]

def test_history_sample(conversation,monkeypatch):
    monkeypatch.setattr(assistant.monitor,"frames",lambda h:[{"provider":"高德","zones":5,"ts":"2026-12-16 08:00:00","index":None},{"provider":"高德","zones":5,"ts":"2026-12-16 08:05:00","index":2.4}])
    events=conversation("查看过去24小时最堵的时段")
    assert events[2]["view"]=="history"
    assert "08:05" in events[-1]["content"]
    assert "1 / 2" in events[-1]["content"]

def test_tool_stream(conversation,monkeypatch):
    async def context(*a,**kw):
        return [{"role":"system","content":""},{"role":"user","content":"查资料"}]
    async def stream(messages,tools):
        if messages[-1]["role"]=="user":
            yield {"type":"tool_calls","tool_calls":[{"id":"x","function":{"name":"search_knowledge","arguments":"{}"}}]}
        else:
            for c in ["已经","核对"]:
                yield {"type":"delta","content":c}
    async def lookup(*a):
        return {"ok":True,"data":[{"title":"测试资料","content":"摘要","url":"https://example.org/"}]}
    monkeypatch.setattr(routes.config,"get",lambda *a:True)
    monkeypatch.setattr(working,"build_context",context)
    monkeypatch.setattr(routes.llm,"chat_stream",stream)
    monkeypatch.setattr(routes.registry,"execute",lookup)
    events=conversation("查资料")
    result=next(e for e in events if e["type"]=="tool_result")
    assert result["refs"][0]["text"].strip()=="摘要"
    assert [e["content"] for e in events if e["type"]=="delta"]==["已经","核对"]
    assert events[-1]["type"]=="done"

@pytest.mark.parametrize("q",["分析昨天西二环为什么堵","请查历史实时路况记录","只看历史，不要刷新路况","复盘上周早高峰","查看过去24小时拥堵变化","对比昨天与前天"])
def test_past_never_calls_live(conversation,monkeypatch,q):
    routes.config.load()["llm"]={"api_key":"test"}
    routes.config.load()["memory"]={"cross_session_enabled":False}
    async def ctx(*a,**kw):
        return [{"role":"system","content":""},{"role":"user","content":q}]
    async def denied(*a,**kw):
        pytest.fail("unexpected live traffic")
    async def planner(messages,tools):
        assert [t["function"]["name"] for t in tools]==["query_local_history"]
        if messages[-1]["role"]=="user":
            yield {"type":"tool_calls","tool_calls":[{"id":"bad","function":{"name":"get_city_traffic","arguments":"{}"}}]}
        else:
            assert "本地历史" in messages[-1]["content"]
            yield {"type":"delta","content":"只读历史"}
    monkeypatch.setattr(working,"build_context",ctx)
    monkeypatch.setattr(routes.registry,"schemas",lambda:[{"function":{"name":n}} for n in ("get_city_traffic","get_road_traffic","query_local_history","get_weather")])
    monkeypatch.setattr(routes.llm,"chat_stream",planner)
    monkeypatch.setattr(routes.registry,"execute",denied)
    monkeypatch.setattr(routes.control,"refresh",denied)
    events=conversation(q)
    assert events[-1]["content"]=="只读历史"
    assert not any(e["type"]=="tool_start" for e in events)

def test_model_decides_before_fetch(conversation,monkeypatch):
    routes.config.load()["llm"]={"api_key":"test"}
    routes.config.load()["memory"]={"cross_session_enabled":False}
    async def ctx(*a,**kw):
        return [{"role":"system","content":""},{"role":"user","content":"现在路况指数是什么意思"}]
    async def no_fetch(*a,**kw):pytest.fail("prefetch")
    async def planner(messages,tools):
        yield {"type":"delta","content":"说明"}
    monkeypatch.setattr(working,"build_context",ctx)
    monkeypatch.setattr(routes.llm,"chat_stream",planner)
    monkeypatch.setattr(routes.control,"refresh",no_fetch)
    monkeypatch.setattr(routes.registry,"execute",no_fetch)
    monkeypatch.setattr(assistant,"inspect_question",lambda *a:pytest.fail("preload"))
    assert conversation("现在路况指数是什么意思")[-1]["content"]=="说明"
    assert not assistant.historical("对比现在和昨天的路况",{})

def test_no_evening_data(conversation):
    assert "没有可回放的高德晚高峰" in conversation("回看晚高峰最堵的快照")[-1]["content"]

def test_history_workflow_uses_only_measured_period(monkeypatch):
    from app.agents import domain,base
    goal="复盘2026-12-17 17:40:47的西二环"
    outputs={}
    used=[]
    async def emit(*args):pass
    async def stream(messages,tools,**kwargs):
        assert "get_road_traffic" not in tools and "get_city_traffic" not in tools
        if messages[-1]["role"]=="user":
            for i,name in enumerate(["get_road_traffic","query_local_history"]):
                yield {"type":"tool_calls","tool_calls":[{"index":i,"id":str(i),"function":{"name":name,"arguments":"{}"}}]}
        else:
            yield {"type":"delta","content":"历史记录"}
    async def execute(name,args):
        used.append(name)
        return {"ok":True,"data":{"kind":"road","序列":{"西二环":[{"时间":"2026-12-17 17:40:47","速度":18},{"时间":"2026-12-18 08:10:00","速度":45}]}}}
    monkeypatch.setattr(base.registry,"schemas",lambda names:names)
    monkeypatch.setattr(base.registry,"execute",execute)
    monkeypatch.setattr(base.llm,"chat_stream",stream)
    asyncio.run(domain.DataAgent().run(goal,outputs,emit))
    assert used==["query_local_history"]
    assert [o["speed"] for o in outputs["_observations"]]==[18]

def test_calendar_day_excludes_other_days_and_legacy(conversation):
    from app.tools.local_history import query_history
    with db.db() as c:
        for stamp,provider in [("2026-12-17 00:00:00","amap"),("2026-12-17 17:40:47","baidu"),("2026-12-18 00:00:00","amap")]:
            for kind in ("city","district","road"):
                c.execute("INSERT INTO traffic_series(ts,city_adcode,kind,name,congestion_index,extra) VALUES(?,'110000',?,'测试',2,?)",(stamp,kind,json.dumps({"provider":provider})))
    for kind in ("city","district","road"):
        result=asyncio.run(query_history({"date":"2026-12-17","kind":kind,"name":"测试"}))["序列"]
        assert [r["时间"] for r in (result if kind=="city" else result["测试"])]==["2026-12-17 00:00:00"]
