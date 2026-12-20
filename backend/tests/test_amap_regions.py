import asyncio
import pytest
from app import db,config
from app.api import monitor,assistant,routes
from app.tools import amap_regions as regions, collector,amap_traffic

@pytest.fixture
def sample(monkeypatch,tmp_path):
    monkeypatch.setattr(config,"_cache",{"traffic":{"provider":"amap"},"collector":{"city_adcode":"110000","city_name":"北京"}})
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.db")
    db.init_db()
    return [{"name":"西二环路","coords":[[116.35,i*.001+39.91],[116.35,i*.001+39.911]],"index":3 if i==1 else 1,"direction":"南向北","speed":18.0} for i in range(6)]

def test_amap_payload():
    good=dict(name="测试路",speed="0",status="3",direction="北向南",polyline="116.3,39.9;116.4,39.9")
    rows=regions.parse({"trafficinfo":{"roads":[good,{**good,"status":"0","speed":""},{**good,"polyline":"bad"}]}})
    assert len(rows)==2 and rows[0]["speed"]==0
    assert regions.summarize(rows,"test")["有效路段"]==1

def test_amap_collect_and_replay(sample,monkeypatch):
    async def query(*args):return sample
    monkeypatch.setattr(regions,"circle",query)
    result=asyncio.run(collector.collect_snapshot())
    assert result["ok"] and result["segments"]==6
    snap=monitor.snapshot()
    assert snap["index"]==1.33 and snap["congested"]==1
    assert snap["segments"]==sample and snap["alerts"][0]["name"]=="西二环路"
    assert monitor.snapshot(result["ts"])["provider"]=="高德"
    assert routes.history_roads(source="baidu")["times"]==[]
    assert routes.history_roads(source="amap")["roads"]["西二环路"]==[3]
    assert assistant.inspect_question("即时查询西二环路况",{})["road"]=="西二环路"
    assert asyncio.run(amap_traffic.get_road_traffic({"road_name":"西二环"}))["状态值"]==3

def test_partial_no_overall(sample,monkeypatch):
    async def query(x,y):
        if (x,y)==regions.CENTERS[1]:raise RuntimeError("高德当日配额已用完")
        return sample
    monkeypatch.setattr(regions,"circle",query)
    result=asyncio.run(collector.collect_snapshot())
    assert result["zones"]==1
    snap=monitor.snapshot()
    assert not snap["sufficient"] and snap["index"] is None and "配额" in snap["issue"]
    assert len(snap["segments"])==6
