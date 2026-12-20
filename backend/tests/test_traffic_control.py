import asyncio
from datetime import datetime,timedelta
import pytest
from app import config,db,traffic_control as ctrl
from app.tools import collector,amap_traffic,amap_regions
from app.api import monitor,routes

@pytest.fixture(autouse=True)
def isolate(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"local.db")
    db.init_db()
    monkeypatch.setattr(config,"_cache",config._deep_merge(config.DEFAULTS,{"traffic":{"provider":"amap","baidu_ak":"test"}}))

def test_rate_and_default():
    t=datetime(2026,12,18)
    assert not ctrl.status()["enabled"]
    assert sum(60//ctrl.interval(t+timedelta(hours=h)) for h in range(24))==128
    assert [ctrl.interval(t.replace(hour=h)) for h in [5,6,7,9,10,17,19,20,22]]==[30,15,5,5,15,5,5,15,30]

def test_booking_stops_and_is_idempotent(monkeypatch):
    start=datetime(2026,12,18,17)
    calls=[]
    async def fake(booked):
        calls.append(booked)
        return dict(ok=True,ts=str(len(calls)),source="amap")
    monkeypatch.setattr(ctrl,"refresh",fake)
    ctrl.reserve(start-timedelta(hours=9))
    async def simulate():
        for i in range(-1,36*3*6):
            moment=start+timedelta(minutes=5*i)
            await ctrl.tick(moment)
            await ctrl.tick(moment)
    asyncio.run(simulate())
    assert len(calls)==72 and all(calls)
    assert all(w["count"]==36 and w["state"]=="已完成" and not w["missing"] for w in ctrl.windows(start+timedelta(days=2)))
    assert not ctrl.status()["enabled"]

def test_switch_and_gaps(monkeypatch):
    t=datetime(2026,12,18,7)
    calls=[]
    async def fake(booked):
        calls.append(booked)
        return dict(ok=False,ts=None,source=None)
    monkeypatch.setattr(ctrl,"refresh",fake)
    config.load()["collector"]["enabled"]=True
    ctrl.reserve(t-timedelta(minutes=1))
    for dt in [t,t+timedelta(hours=3,minutes=5),t+timedelta(hours=3,minutes=15)]:asyncio.run(ctrl.tick(dt))
    assert calls==[True,False]
    assert len(ctrl.windows(t+timedelta(hours=3))[-1]["missing"])==36

def test_usage_counter():
    class Client:
        async def get(self,url,params):
            return {}
    asyncio.run(ctrl.request(Client(),"https://restapi.amap.com/v3/traffic/status/circle",params={"key":"private"}))
    usage=ctrl.status()["usage"]
    assert usage==[dict(provider="amap",service="/v3/traffic/status/circle",month=1,today=1)]

def test_no_source_switch(monkeypatch):
    calls=[]
    async def fake(provider):
        calls.append(provider)
        return {"ok":provider=="baidu","ts":"2026-01-01 00:00:00"}
    monkeypatch.setattr(collector,"collect_snapshot",fake)
    assert not asyncio.run(ctrl.refresh())["ok"]
    assert calls==["amap"]

def test_archived_replay_and_fallback(monkeypatch):
    old="2025-01-02 07:05:01"
    import zlib
    with db.db() as c:
        c.execute("""INSERT INTO traffic_series(ts,city_adcode,kind,name,congestion_index,extra)
         VALUES(?,'110000','city','全市',1.5,'{"provider":"amap","quality":"ok","zones":5,"planned":5,"segments":2,"valid_segments":2,"sample_index":1.5,"congested_roads":0}')""",(old,))
        c.execute("INSERT INTO peak_slots VALUES(?,?,?,?)",(old,old,"amap","ok"))
        c.execute("CREATE TABLE amap_segments(ts TEXT PRIMARY KEY,payload BLOB)")
        c.execute("INSERT INTO amap_segments VALUES(?,?)",(old,zlib.compress(b'[{"index":1}]')))
    async def fail(*a):raise RuntimeError()
    monkeypatch.setattr(collector,"collect_snapshot",fail)
    result=asyncio.run(routes.refresh_map())
    assert result["historical"] and result["ts"]==old and result["segments"][0]["index"]==1

def test_road_no_fallback(monkeypatch):
    async def fail(*a):raise RuntimeError("高德不可用")
    monkeypatch.setattr(amap_regions,"road",fail)
    with pytest.raises(RuntimeError,match="高德不可用"):
        asyncio.run(amap_traffic.get_road_traffic({"road_name":"西二环路"}))
