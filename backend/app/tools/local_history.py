"""本地历史数据查询工具（自建时序库）。

仅使用高德中心城区采样。总体按分段取均值，分区按分段中点归属，单路按最堵分段归类。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from .. import db,config

def same_source(rows):
    return [r for r in rows if json.loads(r["extra"] or "{}").get("provider")=="amap"]



def _since(**kwargs) -> str:
    return (datetime.now() - timedelta(**kwargs)).strftime("%Y-%m-%d %H:%M:%S")


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _span_hours(rows) -> float:
    fmt = "%Y-%m-%d %H:%M:%S"
    return (datetime.strptime(rows[-1]["ts"], fmt) - datetime.strptime(rows[0]["ts"], fmt)).total_seconds() / 3600.0


def _screen_legacy(conn, rows, since):
    """旧版只存采集数，按同帧有效道路复核，保留缺测时间而不改原库。"""
    poor = {r[0] for r in conn.execute("""
        SELECT c.ts FROM traffic_series c LEFT JOIN traffic_series r
          ON r.ts=c.ts AND r.kind='road' AND r.city_adcode=c.city_adcode AND r.congestion_index IN (1,2,3,4)
        WHERE c.city_adcode='110000' AND c.kind='city' AND c.ts>=?
          AND json_extract(c.extra,'$.roads_polled') IS NOT NULL
        GROUP BY c.ts HAVING COUNT(DISTINCT r.name)<20""", (since,))}
    for row in rows:
        if row["ts"] in poor:
            yield {**dict(row), "congestion_index":None, "extra":'{"quality":"insufficient"}'}
        else:
            yield row


async def query_history(args: dict) -> dict:
    """查询本地历史交通数据。

    args:
      kind: city（全市）/ district（区县，需给 name）/ road（道路，需给 name）；默认 city
      name: kind=district/road 时为区县名/道路名，模糊匹配
      hours: 回看小时数，默认 24
    """
    kind = args.get("kind", "city")
    hours = max(1,min(2160,int(args.get("hours",24))))
    since = _since(hours=hours)
    until = "9999-12-31"
    if args.get("date"):
        day=datetime.strptime(args["date"],"%Y-%m-%d")
        since=day.strftime("%Y-%m-%d")
        until=(day+timedelta(days=1)).strftime("%Y-%m-%d")
        hours=24

    with db.db() as conn:
        if kind == "city":
            rows = conn.execute(
                "SELECT ts, congestion_index, speed, extra FROM traffic_series"
                " WHERE city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND kind='city' AND ts>=? AND ts<? ORDER BY ts",
                (since,until),
            ).fetchall()
            rows = list(_screen_legacy(conn, same_source(rows), since))
            points = []
            for r in rows:
                extra = json.loads(r["extra"] or "{}")
                points.append({
                    "时间": r["ts"],
                    "全市路况指数": r["congestion_index"],
                    "平均车速": r["speed"],
                    "覆盖率": extra.get("coverage"), "质量": extra.get("quality"),
                    "拥堵道路数": extra.get("congested_roads"),
                    "里程占比": extra.get("mileage_pct"),
                })
            indexed = [p for p in points if p["全市路况指数"] is not None]
            peak = max(indexed, key=lambda p: p["全市路况指数"]) if indexed else None
            low = min(indexed, key=lambda p: p["全市路况指数"]) if indexed else None
            return {
                "kind": "city", "范围": ("高德中心城区样本" if config.get("traffic.provider")=="amap" else "全市"), "回看小时": hours, "点数": len(points),
                "最新": points[-1] if points else None,
                "指数峰值": {"时间": peak["时间"], "值": peak["全市路况指数"]} if peak else None,
                "指数谷值": {"时间": low["时间"], "值": low["全市路况指数"]} if low else None,
                "序列": points[-96:],
            }

        if kind == "district":
            name = args.get("name") or ""
            rows = conn.execute(
                "SELECT ts, name, congestion_index, speed, extra FROM traffic_series"
                " WHERE city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND kind='district' AND name LIKE ? AND congestion_index IS NOT NULL AND ts>=? AND ts<?"
                " ORDER BY ts DESC LIMIT 1000",
                (f"%{name}%", since,until),
            ).fetchall()
            rows = list(_screen_legacy(conn, same_source(rows), since))
            by_area: dict[str, list] = {}
            for r in reversed(rows):
                by_area.setdefault(r["name"], []).append({
                    "时间": r["ts"], "主干道拥堵指数": r["congestion_index"],
                })
            return {"kind": "district", "回看小时": hours, "匹配区县数": len(by_area), "序列": by_area,
                    "说明": "高德按区内有向路段中点归属后取等级均值，仅代表样本。" if config.get("traffic.provider")=="amap" else "主干道拥堵指数按整条路的区内长度占比加权（1畅通~4严重拥堵），不能定位区内堵点；"
                            "历史为空表示该区没有在测主干道或尚未积累快照，不能据此判断常态或异常"}

        name = args.get("name") or ""
        rows = conn.execute(
            "SELECT ts, name, congestion_index, speed, extra FROM traffic_series"
            " WHERE city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND kind='road' AND name LIKE ? AND ts>=? AND ts<? ORDER BY ts DESC LIMIT 1000",
            (f"%{name}%", since,until),
        ).fetchall()
        by_road: dict[str, list] = {}
        for r in reversed(same_source(rows)):
            extra = json.loads(r["extra"] or "{}")
            by_road.setdefault(r["name"], []).append({
                "时间": r["ts"], "状态值": r["congestion_index"], "速度": r["speed"],
                "描述": extra.get("整体") or extra.get("status"),
            })
        return {"kind": "road", "回看小时": hours, "匹配道路数": len(by_road), "序列": by_road}


async def history_summary(args: dict) -> dict:
    """历史概况（归因用）：近 N 天各时段的均值，用于判断当前是常态还是异常。

    args: {days?: 7, kind?: city/district, name?: 区县名（kind=district 时给）}
    口径必须与要判断的对象一致：判断某区是否异常，要用该区自身的历史（kind=district, name=区名）。
    """
    days = int(args.get("days", 7))
    kind = args.get("kind", "city")
    name = (args.get("name") or "").strip() if kind == "district" else ""
    if kind == "district" and not name:
        return {"error": "kind=district 时必须给出区县名 name"}
    district = kind == "district"
    where = "kind='district' AND name LIKE ?" if district else "kind='city'"
    params = (f"%{name}%", _since(days=days)) if district else (_since(days=days),)
    scope = name if district else ("高德中心城区样本" if config.get("traffic.provider")=="amap" else "全市")
    with db.db() as conn:
        rows = conn.execute(
            f"SELECT ts, congestion_index, extra FROM traffic_series WHERE city_adcode='110000' AND json_extract(extra,'$.provider')='amap' AND {where} AND ts>=? ORDER BY ts",
            params,
        ).fetchall()

        rows = list(_screen_legacy(conn, same_source(rows), params[-1]))

    by_hour: dict[int, dict[str, list[float]]] = {}
    for r in rows:
        extra = json.loads(r["extra"] or "{}")
        hour = int(r["ts"].split(" ")[1].split(":")[0])
        bucket = by_hour.setdefault(hour, {})
        idx = _num(r["congestion_index"])
        if idx is not None:
            bucket.setdefault("index", []).append(idx)
        roads = _num(extra.get("congested_roads"))
        if roads is not None:
            bucket.setdefault("roads", []).append(roads)
        pct = extra.get("mileage_pct")
        if isinstance(pct, list) and len(pct) >= 4:
            vals = [v for v in (_num(x) for x in pct[1:]) if v is not None]
            if len(vals) == 3:
                bucket.setdefault("ratio", []).append(sum(vals))

    def _mean(xs: list[float]) -> float:
        return round(sum(xs) / len(xs), 2)

    profile_index = {f"{h:02d}时": _mean(b["index"]) for h, b in sorted(by_hour.items()) if b.get("index")}
    profile_roads = {f"{h:02d}时": _mean(b["roads"]) for h, b in sorted(by_hour.items()) if b.get("roads")}
    profile_ratio = {f"{h:02d}时": _mean(b["ratio"]) for h, b in sorted(by_hour.items()) if b.get("ratio")}
    all_idx = [v for b in by_hour.values() for v in b.get("index", [])]
    out: dict = {"回看天数": days, "样本数": len(rows), "范围": scope}
    valid_rows = [r for r in rows if _num(r["congestion_index"]) is not None]
    dates = {r["ts"][:10] for r in valid_rows}
    out.update({"有效指数样本数": len(valid_rows), "有效天数": len(dates),
                "各时段有效天数": {h: len({r["ts"][:10] for r in valid_rows if r["ts"][11:13] == h[:2]})
                               for h in profile_index}})
    if all_idx:
        out["样本不足时段"] = [f"{h:02d}时" for h in range(24)
                               if out["各时段有效天数"].get(f"{h:02d}时", 0) < 3]
        out["判读规则"] = "目标时段有效样本不足3天时不可判断常态、趋势或异常；缺测不代表畅通。"
        if len(dates) < 3:
            out["说明"] = "有效日期不足3天，仅描述观测值，不判断常态或异常"
        label = f"{scope}主干道拥堵指数均值" if district else "全市路况指数均值"
        if config.get("traffic.provider")=="amap":
            label=scope+"分段等级均值"
        out[label] = _mean(all_idx)
        out["有效历史跨度h"] = round(_span_hours(valid_rows), 1)
        out[label.replace("均值", "各时段均值")] = profile_index
    if profile_roads:
        out["各时段拥堵道路数均值"] = profile_roads
    if profile_ratio:
        out["各时段拥堵里程占比均值%"] = profile_ratio
    if not all_idx:
        out["说明"] = f"{scope}没有有效指数样本，不能据此判断常态或异常"
    return out


def register_all() -> None:
    from .registry import register

    register("query_local_history", {
        "name": "query_local_history",
        "description": "调取高德历史样本：北京中心城区分段指数曲线（含最新值、峰谷值），"
                       "或某个区县/某条道路的历史状态",
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["city", "district", "road"],
                     "description": "city=全市；district=某个区县（需给 name）；road=某条道路（需给 name）"},
            "name": {"type": "string", "description": "kind=district/road 时必填，区县名或道路名（模糊匹配）"},
            "hours": {"type": "integer", "description": "回看小时数，默认24"},
            "date": {"type":"string","description":"指定北京时间自然日 YYYY-MM-DD，优先于 hours，查询昨天或具体日期时使用"},
        }},
    }, query_history)

    register("history_summary", {
        "name": "history_summary",
        "description": "历史概况：近N天各时段的路况均值（判断当前是常态拥堵还是异常拥堵）。"
                       "判断某区是否异常时必须传 kind=district 与该区 name，用同口径历史",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "description": "回看天数，默认7"},
            "kind": {"type": "string", "enum": ["city", "district"], "description": "city=全市；district=某区县"},
            "name": {"type": "string", "description": "kind=district 时必填，区县名"},
        }},
    }, history_summary)
