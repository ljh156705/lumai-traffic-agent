"""北京本地时间分时采集、一次性预约、请求计数。"""
import asyncio
from datetime import datetime, timedelta, timezone
from . import config,db

_lock=asyncio.Lock()
BJ=timezone(timedelta(hours=8))
FMT="%Y-%m-%d %H:%M:%S"

def now():
    return datetime.now(BJ).replace(tzinfo=None)

def interval(t):
    if 7<=t.hour<10 or 17<=t.hour<20:return 5
    if 6<=t.hour<22:return 15
    return 30

def record(provider,service):
    with db.db() as c:
        c.execute("""INSERT INTO traffic_usage VALUES(?,?,?,1)
        ON CONFLICT(day,provider,service) DO UPDATE SET calls=calls+1""",
        (now().date().isoformat(),provider,service))

async def request(client,url,*,params):
    from urllib.parse import urlsplit
    path=urlsplit(url).path
    record("amap",path)
    return await client.get(url,params=params)

def reserve(t=None):
    t=t or now()
    with db.db() as c:
        for hour in (7,17):
            start=t.replace(hour=hour,minute=0,second=0,microsecond=0)
            if t>=start:start+=timedelta(days=1)
            c.execute("INSERT INTO peak_windows VALUES(?,0) ON CONFLICT(start) DO UPDATE SET cancelled=0",(start.strftime(FMT),))

def windows(t=None):
    t=t or now()
    out=[]
    with db.db() as c:
        for w in c.execute("SELECT * FROM peak_windows ORDER BY start DESC LIMIT 16"):
            start=datetime.fromisoformat(w["start"])
            end=start+timedelta(hours=3)
            slots=[(start+timedelta(minutes=i*5)).strftime(FMT) for i in range(36)]
            entries={r["slot"]:dict(r) for r in c.execute("SELECT * FROM peak_slots WHERE source='amap' AND slot>=? AND slot<? ORDER BY slot",(slots[0],end.strftime(FMT)))}
            frames=[r for r in entries.values() if r["status"]=="ok"]
            missing=[s[11:16] for s in slots if entries.get(s,{}).get("status")!="ok" and datetime.fromisoformat(s)+timedelta(minutes=5)<=t]
            state="已取消" if w["cancelled"] else "已预约" if t<start else "采集中" if t<end else "已完成" if len(frames)==36 else "有缺测"
            out.append(dict(start=slots[0],end=end.strftime(FMT),state=state,count=len(frames),frames=frames,missing=missing,
                       title=start.strftime("%m-%d")+" 周"+"一二三四五六日"[start.weekday()]+(" 早高峰" if start.hour==7 else " 晚高峰")))
    return out

def status():
    t=now()
    day=t.date().isoformat()
    with db.db() as c:
        usage=[dict(r) for r in c.execute("""SELECT provider,service,sum(calls) AS month,
                sum(CASE WHEN day=? THEN calls ELSE 0 END) AS today FROM traffic_usage
                WHERE provider='amap' AND substr(day,1,7)=? GROUP BY provider,service""",(day,day[:7]))]
    return dict(enabled=config.get("collector.enabled",False),interval=interval(t),usage=usage,windows=windows(t))

def latest_valid(provider="amap"):
    with db.db() as c:
        r=c.execute("""SELECT ts FROM traffic_series WHERE kind='city' AND city_adcode='110000'
          AND congestion_index IS NOT NULL AND json_extract(extra,'$.quality')='ok'
          AND json_extract(extra,'$.provider')='amap' AND json_extract(extra,'$.zones') IS NOT NULL ORDER BY ts DESC LIMIT 1""").fetchone()
    return r[0] if r else None

async def refresh(booked=False):
    from .tools import collector
    async with _lock:
        primary="amap"
        note=""
        try:
            result=await collector.collect_snapshot(primary)
        except Exception:
            result={}
        if result.get("quality")=="insufficient":
            result["ok"]=False
        if result.get("ok") or result.get("valid_segments"):
            return {"ts":result["ts"],"source":primary,"note":note,"ok":bool(result.get("ok")),"history":False}
        ts=latest_valid("amap")
        return {"ts":ts,"source":None,"ok":False,"history":bool(ts),"note":"未取得实时路况。"+("以下为历史回放。" if ts else "暂无可回放数据。")}

async def tick(t=None):
    t=t or now()
    slot=t.replace(second=0,microsecond=0)
    if slot.minute%5:return
    stamp=slot.strftime(FMT)
    with db.db() as c:
        booked=c.execute("SELECT 1 FROM peak_windows WHERE cancelled=0 AND start<=? AND start>?",(stamp,(slot-timedelta(hours=3)).strftime(FMT))).fetchone() is not None
        if not booked and (not config.get("collector.enabled",False) or slot.minute%interval(slot)):return
        if not c.execute("INSERT OR IGNORE INTO peak_slots(slot,status) VALUES(?,?)",(stamp,"pending" if booked else "regular")).rowcount:return
    result=await refresh(booked)
    if booked:
        with db.db() as c:
            c.execute("UPDATE peak_slots SET ts=?,source=?,status=? WHERE slot=?",
                     (result["ts"] if result["ok"] else None,result["source"],"ok" if result["ok"] else "failed",stamp))
    return result

