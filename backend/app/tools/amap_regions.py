"""高德 GCJ-02 区域采样。保留每条有向路段，按同名道路最慢通行等级汇总。"""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
import json, time, zlib
from . import amap_traffic as api, district_index as geo
from .. import config, db

CENTERS = [(116.3974,39.9093),(116.314,39.913),(116.479,39.913),(116.395,39.974),(116.395,39.845)]
LABEL = ["未知","畅通","缓行","拥堵","严重拥堵"]
_cache = {}
_lock = asyncio.Lock()
_blocked = {}

def parse(payload):
    info=payload.get("trafficinfo") or {}
    result=[]
    for r in info.get("roads") or []:
        try:
            pts=[[round(float(v),6) for v in pair.split(",")] for pair in r["polyline"].split(";")]
            status=int(r.get("status",0))
            if not r.get("name") or len(pts)<2 or status not in range(5) or not all(-180<x<180 and -90<y<90 for x,y in pts): continue
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
        try:
            speed=float(r["speed"])
            if not 0<=speed<=200: speed=None
        except (KeyError,TypeError,ValueError):
            speed=None
        result.append(dict(name=r["name"],direction=r.get("direction") or "",speed=speed,index=status,coords=pts))
    return result

async def area(shape,params):
    key=(api.traffic_keys(),shape,tuple(sorted(params.items())))
    async with _lock:
        cached=_cache.get(key)
        if cached and time.monotonic()-cached[0]<60: return cached[1]
        if not key[0]: raise RuntimeError("未配置高德 Web 服务 Key")
        if _blocked.get(shape)==datetime.now().date(): raise RuntimeError("高德当日配额已用完")
        try:
            payload=await api._get("/traffic/status/"+shape,dict(params,level=4,extensions="all"))
        except RuntimeError as e:
            if "10003" in str(e):
                _blocked[shape]=datetime.now().date()
                raise RuntimeError("高德当日配额已用完") from None
            raise RuntimeError("高德路况查询失败，请检查服务权限或频率") from None
        except Exception:
            raise RuntimeError("高德路况暂时无法连接") from None
        rows=parse(payload)
        if not rows: raise RuntimeError("高德未返回可定位路段")
        if len(_cache)>=24: _cache.pop(next(iter(_cache)))
        _cache[key]=(time.monotonic(),rows)
        return rows

async def circle(x,y,radius=4999):
    return await area("circle",dict(location=f"{float(x):.6f},{float(y):.6f}",radius=min(4999,max(1,int(radius)))))

def unique(rows):
    return list({(r["name"],r["direction"],tuple(r["coords"][0]),tuple(r["coords"][-1])):r for r in rows}.values())

def summarize(rows,scope):
    valid=sorted((r for r in rows if r["index"]),key=lambda r:(-r["index"],r["speed"] if r["speed"] is not None else 999))
    speeds=[r["speed"] for r in valid if r["speed"] is not None]
    def item(r):
        return {"路段":r["name"],"方向":r["direction"],"状态":LABEL[r["index"]],"速度":r["speed"]}
    return {"provider":"amap","来源":"高德区域路况","范围":scope,"有效路段":len(valid),"返回路段":len(rows),
        "样本平均车速km/h":round(sum(speeds)/len(speeds),1) if speeds else None,
        "样本指数":round(sum(r["index"] for r in valid)/len(valid),2) if valid else None,
        "拥堵路段TOP":[item(r) for r in valid if r["index"]>=3][:15],
        "分段状态采样":[item(r) for r in valid[:8]]}

async def sample():
    with api.traffic_query():
        return await _sample_regions()

async def _sample_regions():
    rows=[]; errors=[];count=0
    for x,y in CENTERS:
        try:
            rows.extend(await circle(x,y))
            count+=1
        except RuntimeError as e:
            errors.append(str(e))
            if "配额" in str(e) or "未配置" in str(e): break
        await asyncio.sleep(.24)
    rows=unique(rows)
    result=summarize(rows,f"北京中心城区 {count}/{len(CENTERS)} 个采样区，不代表全市")
    result.update(zones=count,issue=errors[0] if errors else "")
    if errors or result["有效路段"]<.8*len(rows): result["样本指数"]=None
    return result,rows

@lru_cache(maxsize=1)
def centers():
    names=defaultdict(list)
    path=config.PROJECT_ROOT/"frontend/public/data/beijing_roads.json"
    for road in json.loads(path.read_text("utf8"))["roads"]:
        names[road["name"]].extend(road["coords"])
    return {n:geo.wgs84_to_gcj02(*p[len(p)//2]) for n,p in names.items() if p}

def aliases(name):
    return {name,name+"路"} if name in ("西二环","东二环","南二环","北二环") else {name}

async def road(name):
    from .trunk_roads import APPROX_GEOMETRY
    rows=[]
    with db.db() as c:
        last=c.execute("SELECT ts FROM traffic_series WHERE kind='city' AND json_extract(extra,'$.zones') IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
    if last:
        rows=[r for r in segments(last[0]) if r["name"] in aliases(name)]
    if rows:
        pts=max(rows,key=lambda r:r["index"])["coords"]; center=pts[len(pts)//2]
    else:
        center=centers().get(name)
        if not center and name in APPROX_GEOMETRY:
            pts=APPROX_GEOMETRY[name];center=pts[len(pts)//2]
    if not center:
        raise RuntimeError("高德未找到该路的定位，请在地图选择道路")
    rows=[r for r in await circle(*center) if r["name"] in aliases(name) and r["index"]]
    if not rows: raise RuntimeError("高德周边采样没有该道路的有效路段")
    worst=max(rows,key=lambda r:r["index"])
    result=summarize(rows,"定位点周边约5公里内的同名路段")
    return dict(result,road=name,状态值=worst["index"],整体状态=LABEL[worst["index"]],概览描述=describe(rows))

def describe(rows):
    worst=max(rows,key=lambda r:r["index"])
    speed=f" · {worst['speed']:g} km/h" if worst['speed'] is not None else ""
    return f"高德 · {len(rows)} 个有效分段，最堵为{LABEL[worst['index']]} · {worst['direction']}{speed}"

@lru_cache(maxsize=1)
def districts():
    return geo.load_districts()

def by_district(rows):
    groups=defaultdict(list)
    for r in rows:
        if not r["index"]:continue
        pts=r["coords"]
        name=geo._district_of(pts[len(pts)//2],districts())
        if name: groups[name].append(r)
    return groups

def segments(ts):
    if not ts:return []
    with db.db() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='amap_segments'").fetchone():return []
        row=c.execute("SELECT payload FROM amap_segments WHERE ts=?",(ts,)).fetchone()
    return json.loads(zlib.decompress(row[0])) if row else []

async def collect():
    from .collector import _INSERT
    result,rows=await sample()
    ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    grouped=defaultdict(list)
    for r in rows:
        if r["index"]:grouped[r["name"]].append(r)
    valid=result["有效路段"]
    ok=bool(rows and valid>=.8*len(rows) and result["zones"]==len(CENTERS))
    meta=dict(provider="amap",zones=result["zones"],planned=len(CENTERS),issue=result["issue"],
              quality="ok" if ok else "insufficient",segments=len(rows),valid_segments=valid,
              sample_index=result["样本指数"] if ok else None,congested_roads=sum(max(r["index"] for r in g)>=3 for g in grouped.values()))
    records=[("city","全市",meta["sample_index"],result["样本平均车速km/h"],meta)]
    for name,g in grouped.items():
        worst=max(r["index"] for r in g)
        speeds=[r["speed"] for r in g if r["speed"] is not None]
        records.append(("road",name,worst,round(sum(speeds)/len(speeds),1) if speeds else None,
                        {"provider":"amap","整体":describe(g),"status":LABEL[worst]}))
    if ok:
        for name,g in by_district(rows).items():
            if len(g)>=5:
                records.append(("district",name,summarize(g,name)["样本指数"],None,{"provider":"amap","segments":len(g)}))
    blob=zlib.compress(json.dumps(rows,ensure_ascii=False,separators=(',',':')).encode(),2)
    with db.db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS amap_segments(ts TEXT PRIMARY KEY,payload BLOB)")
        c.execute("INSERT OR REPLACE INTO amap_segments VALUES(?,?)",(ts,blob))
        c.execute("DELETE FROM amap_segments WHERE ts<? AND NOT EXISTS (SELECT 1 FROM peak_slots p WHERE p.ts=amap_segments.ts)",((datetime.now()-timedelta(hours=25)).strftime("%Y-%m-%d %H:%M:%S"),))
        c.executemany(_INSERT,[(ts,"110000",k,n,i,s,json.dumps(e,ensure_ascii=False)) for k,n,i,s,e in records])
    return dict(ok=ok,ts=ts,stored=len(records),**meta)

