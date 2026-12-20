"""北京主干道监测。新旧快照均按同一时间戳、有效样本重新核验。"""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from fastapi import HTTPException
from .. import db,config
from ..tools.trunk_roads import APPROX_GEOMETRY, BEIJING_TRUNK_ROADS

def frames(hours=24, *, latest=False, exact=None, date=''):
    start = (datetime.now() - timedelta(hours=max(1, min(hours, 24*90)))).strftime("%Y-%m-%d %H:%M:%S")
    with db.db() as conn:
        where = "city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND kind IN ('road','city','district')"
        if latest:
            row = conn.execute("SELECT MAX(ts) FROM traffic_series WHERE city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND kind='city' AND json_extract(extra,'$.zones') IS NOT NULL").fetchone()
            if not row[0]:
                return []
            start = row[0]
        period,params=(" AND ts=?",(exact,)) if exact else (" AND ts>=?",(start,))
        if date:
            try:
                day=datetime.strptime(date,"%Y-%m-%d")
            except ValueError:
                raise HTTPException(422,"日期格式应为 YYYY-MM-DD")
            period,params=" AND ts>=? AND ts<?",(day.date().isoformat(),(day+timedelta(days=1)).date().isoformat())
        rows = conn.execute("SELECT ts,kind,name,congestion_index,extra FROM traffic_series WHERE "
                            + where + period+" ORDER BY ts,id",params).fetchall()
    batches = defaultdict(lambda: {"roads": {}, "districts": {}})
    for r in rows:
        f = batches[r["ts"]]
        index = r["congestion_index"]
        if r["kind"] == "city":
            f["city"] = json.loads(r["extra"] or "{}")
            f["ts"] = r["ts"]
        elif r["kind"] == "road" and (r["name"] in BEIJING_TRUNK_ROADS or '"amap"' in (r["extra"] or "")) and index in (1,2,3,4):
            x = json.loads(r["extra"] or "{}")
            f["roads"][r["name"]] = dict(index=index, desc=x.get("整体"), status=x.get("status"))
        elif r["kind"] == "district" and index is not None:
            f["districts"][r["name"]] = index
    out = []
    for f in batches.values():
        if "city" not in f:
            continue
        meta=f["city"]
        if "zones" in meta:
            f.update(valid=len(f["roads"]),total=len(f["roads"]),provider="高德",
                     sufficient=meta.get("quality")=="ok",index=meta.get("sample_index"),
                     congested=meta["congested_roads"],zones=meta["zones"],planned=meta["planned"],
                     validSegments=meta["valid_segments"],segmentCount=meta["segments"],
                     scope="北京中心城区 · 五个区域样本")
            out.append(f)
            continue
    return out

def same_source(data,source=None):
    return [f for f in data if source in ("",None,"amap") and "zones" in f and f.get("provider")=="高德"]

def snapshot(ts=None):
    recent = frames(24)
    if not recent:
        recent = frames(latest=True)
    selected = next((x for x in recent if x["ts"] == ts), None) if ts else next(iter(reversed(same_source(recent))),None)
    if ts and not selected:
        selected=next(iter(frames(exact=ts)),None)
        if not selected:raise HTTPException(404, "找不到该时刻的快照")
        recent=[selected]
    f = selected or {"roads": {}, "districts": {}, "valid": 0, "total": len(BEIJING_TRUNK_ROADS),
                     "sufficient": False, "ts": None, "index": None, "congested": 0, "provider": ""}
    from ..tools.amap_regions import segments
    f["segments"]=segments(f["ts"])
    f["provider"]="高德"
    series=recent
    roads = []
    for name in f["roads"]:
        info = f["roads"].get(name, {})
        trend = [x["roads"].get(name, {}).get("index") for x in series if x["ts"] <=  f["ts"]][-12:]
        roads.append({"name": name, "geometry": APPROX_GEOMETRY.get(name), "index": None, **info, "trend": trend})
    from ..tools.alerts import scan
    from ..traffic_control import interval,now,windows
    return {"scheduled":bool(config.get("collector.enabled",False)),"windows":windows(),
            "issue":f.get("city",{}).get("issue","") if not ts else "", "interval":interval(now()), "alerts":scan(f, series), **{k:v for k,v in f.items() if k!="city"}, "roads": roads,
            "timeline": [{"ts":x["ts"],"provider":x["provider"],"valid":x["valid"],"congested":x["congested"],"index":x["index"]} for x in recent]}

