"""高德中心城区分段采集。"""
from .. import config

_INSERT = ("INSERT INTO traffic_series (ts, city_adcode, kind, name, congestion_index, speed, extra)"
           " VALUES (?,?,?,?,?,?,?)")


async def collect_snapshot(provider=None) -> dict:
    adcode = str(config.get("collector.city_adcode"))
    if adcode != "110000" or config.get("collector.city_name") not in ("北京", "北京市"):
        return {"ok": False, "error": "目前仅支持北京市（110000）"}
    from . import amap_regions
    return await amap_regions.collect()
