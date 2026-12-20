"""交通质量门槛，全部使用临时库和离线响应。"""
import asyncio
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from app import config, db
from app.tools import collector, district_index, events, local_history, sim_eval, amap_regions
from app.tools.trunk_roads import BEIJING_TRUNK_ROADS


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    settings = {"collector.city_name": "北京", "collector.city_adcode": "110000",
                "traffic.provider": "amap", "sim.engine": "analytic"}
    monkeypatch.setattr(config, "get", settings.get)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "quality.db")
    db.init_db()


def test_low_coverage_no_city_or_district(monkeypatch):
    async def partial():
        return {"有效路段":1,"zones":1,"issue":"缺测","样本平均车速km/h":10},[{"index":3,"name":"甲","speed":10,"direction":"东"}]
    monkeypatch.setattr(amap_regions,"sample",partial)
    assert not asyncio.run(collector.collect_snapshot())["ok"]
    with db.db() as c:
        assert not c.execute("SELECT 1 FROM traffic_series WHERE kind='district' OR (kind='city' AND congestion_index IS NOT NULL)").fetchone()

def test_history_isolation_and_missing():
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.db() as conn:
        conn.executemany("INSERT INTO traffic_series(ts,city_adcode,kind,name,congestion_index) VALUES(?,?,'city','全市',?)",
                         [(now, "110000", None), (now, "310000", 4)])
        conn.execute("UPDATE traffic_series SET extra=json_object('provider','amap')")
    assert asyncio.run(local_history.query_history({}))["点数"] == 1
    assert asyncio.run(local_history.history_summary({}))["有效指数样本数"] == 0


def test_events_window_and_expiry():
    now = datetime.now()
    old, future = (now - timedelta(days=30)).isoformat(" "), (now + timedelta(days=1)).isoformat(" ")
    with db.db() as conn:
        conn.executemany("INSERT INTO events(etype,title,start_time,end_time,created_at) VALUES('施工',?,?,?,?)",
                         [("长期", old, future, old), ("已过期", None, old, now.isoformat(" ")),
                          ("未来", future, None, now.isoformat(" ")), ("未知", None, None, now.isoformat(" "))])
    assert [(r["title"], r["validity"]) for r in events.list_events()] == [
        ("长期", "有效期内"), ("未知", "时间待核实")]


@pytest.mark.parametrize("speed", [0, -1, float("nan"), 80])
def test_bad_speed(speed):
    with pytest.raises(ValueError):
        asyncio.run(sim_eval.run_corridor_simulation({"corridor": {"name": "路", "observed_speed_kmh": speed},
                                                      "schemes": [{"name": "A"}]}))


def test_total_failure_keeps_missing_snapshot(monkeypatch):
    async def failing(args):
        raise RuntimeError("offline")

    monkeypatch.setattr(amap_regions,"circle",lambda *a:failing(None))
    assert not asyncio.run(collector.collect_snapshot())["ok"]
    point = asyncio.run(local_history.query_history({}))["最新"]
    assert point["全市路况指数"] is None


def test_local_coverage(monkeypatch):
    monkeypatch.setattr(district_index, "road_district_weights",
                        lambda: {"东": {"甲": 1}, "西": {"甲": 1}, "南": {"乙": 1}, "_approx_geometry":["南"]})
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    assert district_index.store(ts, {"东": 2, "南": 3}, min_coverage=0.8) == 1
    assert list(district_index.latest()) == ["乙"]


def test_monitor_replay_and_legacy_history():
    from app.api.monitor import snapshot
    from fastapi import HTTPException
    stamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.db() as conn:
        conn.execute("INSERT INTO traffic_series(ts,city_adcode,kind,name,congestion_index,extra) VALUES(?,'110000','city','全市',3,?)",(stamp,json.dumps({"roads_polled":24})))
    assert snapshot()["timeline"]==[]
    with pytest.raises(HTTPException) as err:snapshot(stamp)
    assert err.value.status_code==404
