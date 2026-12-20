"""逐路检测。只查看指定时刻以前的观测，不填补中断。"""
from datetime import datetime, timedelta
from statistics import median
from collections import defaultdict
from .. import db


def detect(frame, recent, history):
    if not frame.get("ts"):
        return []
    moment = datetime.fromisoformat(frame["ts"])
    ref = defaultdict(lambda: defaultdict(list))
    for row in history:
        t = datetime.fromisoformat(row["ts"])
        age = (moment.date()-t.date()).days
        if not 1 <= age <= 28 or (moment.weekday()<5) != (t.weekday()<5):
            continue
        if abs((t.hour-moment.hour)*60+t.minute-moment.minute) <= 15:
            ref[row["name"]][t.date()].append(row["congestion_index"])
    prior = [r for r in recent if r["ts"] < frame["ts"]]
    alerts = []
    for name, road in frame["roads"].items():
        value = road["index"]
        if value < 3:
            continue
        baseline = [median(v) for v in ref[name].values()]
        normal = median(baseline) if len(baseline)>=3 else None
        last = moment
        readings = [value]
        for f in reversed(prior):
            t = datetime.fromisoformat(f["ts"])
            if last-t > timedelta(minutes=8) or name not in f["roads"]:
                break
            readings.append(f["roads"][name]["index"])
            last = t
            if len(readings)>=12:
                break
        reasons = []
        if normal is not None and value-normal>=1:
            reasons.append("高于同期")
        if len(readings)>=2 and readings[0]-readings[1]>=2:
            reasons.append("突发加重")
        if len(readings)>=3 and min(readings[:3])>=3:
            reasons.append("连续拥堵")
        if value==4:
            reasons.append("严重拥堵")
        alerts.append(dict(name=name, index=value, reasons=reasons or ["单次拥堵"],
                           previous=readings[1] if len(readings)>1 else None,
                           samples=readings[:3][::-1], days=len(baseline), normal=normal))
    return sorted(alerts,key=lambda r:(-r["index"], -len(r["reasons"]),r["name"]))


def scan(frame, recent):
    if not frame.get("ts") or not frame["congested"]:
        return []
    t = datetime.fromisoformat(frame["ts"])
    with db.db() as conn:
        rows = conn.execute("""
            SELECT ts,name,congestion_index, json_extract(extra,'$.provider') AS origin FROM traffic_series
            WHERE city_adcode='110000' AND kind='road' AND ts>=? AND ts<?
            AND congestion_index IN (1,2,3,4) AND substr(ts,12,5) BETWEEN ? AND ?
        """, ((t.date()-timedelta(days=28)).isoformat(), t.date().isoformat(),
              "00:00" if t.hour==0 and t.minute<15 else (t-timedelta(minutes=15)).strftime("%H:%M"),
              "23:59" if t.hour==23 and t.minute>=45 else (t+timedelta(minutes=15)).strftime("%H:%M"))).fetchall()
    return detect(frame, recent, [r for r in rows if (r["origin"]=="amap")== (frame.get("provider")=="高德")])


async def query_alerts(args):
    from ..api.monitor import snapshot
    s = snapshot(args.get("ts"))
    return {"来源":s["provider"],"范围":s.get("scope"),"时间":s["ts"],"有效道路":s["valid"],"计划道路":s["total"],"待核查":s["alerts"],
            "说明":"只含有观测的路段。等级1至4，近28天同类日同期±15分钟，逐日中位数再取中位数，至少3天才判断异常。连续3帧拥堵或相邻两帧上升2级为短时信号。请核查时间、缺测和事件，不能据此认定原因。"}


def register_all():
    from . import registry
    registry.register("scan_congestion", {"name":"scan_congestion",
        "description":"检查北京样本道路最近或指定快照的突发、持续和同期异常拥堵。仅为调查线索。",
        "parameters":{"type":"object","properties":{"ts":{"type":"string","description":"可选，近24小时的精确采样时间 YYYY-MM-DD HH:MM:SS，默认最新"}}}}, query_alerts)
