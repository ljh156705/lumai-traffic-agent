"""高德交通态势工具（官方开放 API）。

覆盖四级查询：全市评估+拥堵路段TOP / 名录道路 / 圆形区域 / 矩形区域，
并封装「按行政区聚合」的派生分析。Key 从配置读取（前端配置页可改）。

open API 文档：https://lbs.amap.com/api/webservice/guide/api/trafficstatus
状态码：1畅通 2缓行 3拥堵 0未知
"""
from __future__ import annotations

import hashlib

import httpx
from ..traffic_control import request as counted_request

from .. import config, vault
from itertools import cycle
from contextvars import ContextVar
from contextlib import contextmanager

_query=ContextVar("amap_query",default=None)

@contextmanager
def traffic_query():
    # Lazy selection: an all-cache query consumes no turn.
    token=_query.set({})
    try:
        yield
    finally:
        _query.reset(token)


_rotation = None
_cursor = None

def traffic_keys():
    cfg=config.get("amap",{})
    slots=(("key","sig_private_key"),)+vault.AMAP_SLOTS
    return tuple((cfg[k],cfg.get(sig,"")) for k,sig in slots if cfg.get(k))

def next_traffic_key():
    global _rotation, _cursor
    pool=traffic_keys()
    if not pool:
        raise RuntimeError("未配置高德 Web 服务 Key")
    query=_query.get()
    if query is not None and query.get("pool")==pool:
        return query["pair"]
    if pool != _rotation:
        _rotation=pool
        _cursor=cycle(pool)
    pair=next(_cursor)
    if query is not None:
        query.update(pool=pool,pair=pair)
    return pair


_BASE = "https://restapi.amap.com/v3"

_STATUS_NAME = {"1": "畅通", "2": "缓行", "3": "拥堵", "4": "严重拥堵"}


def _key() -> str:
    key = config.get("amap.key", "")
    if not key:
        raise RuntimeError("未配置高德 Key：请到「系统配置」页填写高德开放平台 Web服务 Key")
    return key


def _sign(path: str, params: dict, private=None) -> str | None:
    """数字签名（Key 开启签名认证时必带）：sig = md5(path?参数按ASCII排序串 + 私钥)。"""
    if private is None: private = config.get("amap.sig_private_key", "")
    if not private:
        return None
    qs = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    return hashlib.md5(f"{path}?{qs}{private}".encode("utf-8")).hexdigest()


async def _get(path: str, params: dict) -> dict:
    key,private=next_traffic_key() if path.startswith("/traffic/status/") else (_key(),None)
    params = {**params, "key": key, "output": "JSON"}
    sig = _sign(path, params, private)
    if sig:
        params["sig"] = sig
    async with httpx.AsyncClient(timeout=15) as cli:
        r = await counted_request(cli,f"{_BASE}{path}", params=params)
    r.raise_for_status()
    data = r.json()
    if data.get("status") != "1":
        raise RuntimeError(f"高德API错误: {data.get('info')}(infocode={data.get('infocode')})")
    return data


async def get_district_poly(name: str, city_adcode: str) -> str:
    """查行政区/城市边界串（GCJ-02, lng,lat;...）。

    优先高德行政区接口；其边界数据（poly）当前对个人 Key 不下发，
    回退用阿里 DataV.GeoAtlas 公开 GeoJSON（GCJ-02，免key）拼出同格式边界串。
    """
    dist = await _get("/config/district", {"keywords": name, "subdistrict": 0, "extensions": "base"})
    districts = dist.get("districts", [])
    target = None
    for d in districts:
        if name in (d.get("name") or "") or name == (d.get("adcode") or ""):
            target = d
            break
    if target is None and districts:
        target = districts[0]
    if target is None:
        raise RuntimeError(f"未找到行政区: {name}")
    poly = target.get("poly") or ""
    if poly:
        return poly
    # 回退：DataV.GeoAtlas
    adcode = target.get("adcode") or name
    return await _datav_poly(str(adcode))


async def _datav_poly(adcode: str) -> str:
    import httpx as _hx

    url = f"https://geo.datav.aliyun.com/areas_v3/bound/{adcode}.json"
    async with _hx.AsyncClient(timeout=20) as cli:
        r = await cli.get(url)
    r.raise_for_status()
    geo = r.json()
    features = geo.get("features") or []
    if not features:
        raise RuntimeError(f"DataV 无 {adcode} 边界数据")
    geom = features[0].get("geometry") or {}
    coords = geom.get("coordinates") or []
    # Polygon: [ring]; MultiPolygon: [[ring]] —— 取第一个外环
    ring = coords[0] if geom.get("type") == "Polygon" else (coords[0][0] if coords else [])
    if not ring:
        raise RuntimeError(f"DataV {adcode} 边界为空")
    pts = [f"{p[0]},{p[1]}" for p in ring]
    return ";".join(pts)


async def get_district_bbox(name: str, city_adcode: str) -> dict:
    poly = await get_district_poly(name, city_adcode)
    coords = [tuple(map(float, p.split(","))) for p in poly.split(";") if "," in p]
    lngs, lats = [c[0] for c in coords], [c[1] for c in coords]
    return {"min_lng": min(lngs), "min_lat": min(lats), "max_lng": max(lngs), "max_lat": max(lats)}


async def get_city_traffic(args):
    from . import amap_regions
    result,_=await amap_regions.sample()
    if not result["有效路段"]:
        raise RuntimeError(result["issue"] or "高德暂无有效路段")
    return result

async def get_road_traffic(args):
    from . import amap_regions
    return await amap_regions.road(args.get("road_name") or args.get("name"))

async def get_circle_traffic(args):
    from . import amap_regions
    m=min(4999,max(1,int(float(args.get("radius_km",3))*1000)))
    rows=await amap_regions.circle(args["lng"],args["lat"],m)
    return amap_regions.summarize(rows,f"{args['lng']},{args['lat']} 周边 {m} 米")

async def get_rectangle_traffic(args):
    from . import amap_regions
    bbox=f"{args['min_lng']},{args['min_lat']};{args['max_lng']},{args['max_lat']}"
    return amap_regions.summarize(await amap_regions.area("rectangle",dict(rectangle=bbox)),bbox)

async def get_district_traffic(args):
    from . import amap_regions
    name=args["district_name"]
    _,rows=await amap_regions.sample()
    groups=amap_regions.by_district(rows)
    g=groups.get(name,groups.get(name+"区",[]))
    result=amap_regions.summarize(g,name+" · 北京中心城区采样区内的分段中点")
    result["区县"]=name
    result["区域拥堵指数"]=result["样本指数"] if len(g)>=5 else None
    return result


async def get_weather(args: dict) -> dict:
    """实时+预报天气（归因辅助）。args: {city_adcode?: str}"""
    city = str(args.get("city_adcode") or config.get("collector.city_adcode"))
    live = await _get("/weather/weatherInfo", {"city": city, "extensions": "base"})
    forecast = await _get("/weather/weatherInfo", {"city": city, "extensions": "all"})
    return {
        "实况": live.get("lives", [{}])[0],
        "预报": forecast.get("forecasts", [{}])[0].get("casts", [])[:2],
    }


async def search_poi(args: dict) -> dict:
    """POI 搜索（拥堵诱因分析：周边商圈/学校/医院）。args: {keywords, city_adcode?, n?}"""
    city = str(args.get("city_adcode") or config.get("collector.city_adcode"))
    data = await _get("/place/text", {
        "keywords": args["keywords"], "city": city, "citylimit": "true",
        "types": args.get("types", ""), "offset": min(int(args.get("n", 6)), 10),
    })
    return [{
        "名称": p.get("name"), "地址": p.get("address"),
        "区域": p.get("adcode"), "经纬度": p.get("location"),
        "类型": p.get("type"),
    } for p in data.get("pois", [])]


# ---------- 注册 ----------

def register_all() -> None:
    from .registry import register

    register("get_city_traffic", {
        "name": "get_city_traffic",
        "description": "查询北京实时路况样本，高德为中心城区五个采样区域，不代表全市。返回车速和拥堵路段",
        "parameters": {"type": "object", "properties": {
            "city_adcode": {"type": "string", "description": "城市adcode，如北京110000；不传用配置默认城市"},
        }},
    }, get_city_traffic)

    register("get_road_traffic", {
        "name": "get_road_traffic",
        "description": "查询指定道路的实时路况与分段状态",
        "parameters": {"type": "object", "properties": {
            "road_name": {"type": "string", "description": "道路名，如 西二环"},
            "city_name": {"type": "string", "description": "城市名/adcode，可选"},
        }, "required": ["road_name"]},
    }, get_road_traffic)

    register("get_circle_traffic", {
        "name": "get_circle_traffic",
        "description": "查询圆形区域（经纬度+半径）实时路况，适合区域/商圈分析",
        "parameters": {"type": "object", "properties": {
            "lng": {"type": "number"}, "lat": {"type": "number"},
            "radius_km": {"type": "number", "description": "半径，默认3km"},
        }, "required": ["lng", "lat"]},
    }, get_circle_traffic)

    register("get_district_traffic", {
        "name": "get_district_traffic",
        "description": "行政区实时样本。高德按中心城区分段中点归区。缺测不推断畅通",
        "parameters": {"type": "object", "properties": {
            "district_name": {"type": "string", "description": "区县名，如 东城区"},
            "city_adcode": {"type": "string", "description": "可选，默认配置城市"},
        }, "required": ["district_name"]},
    }, get_district_traffic)

    register("get_weather", {
        "name": "get_weather",
        "description": "查询城市实时天气与今明两天预报（拥堵归因辅助）",
        "parameters": {"type": "object", "properties": {
            "city_adcode": {"type": "string", "description": "可选，默认配置城市"},
        }},
    }, get_weather)

    register("search_poi", {
        "name": "search_poi",
        "description": "POI搜索：查拥堵区域周边的商圈/学校/医院等静态诱因",
        "parameters": {"type": "object", "properties": {
            "keywords": {"type": "string", "description": "POI关键词，如 万达广场/小学/医院"},
            "city_adcode": {"type": "string"},
            "n": {"type": "integer", "description": "返回条数，默认6"},
        }, "required": ["keywords"]},
    }, search_poi)
