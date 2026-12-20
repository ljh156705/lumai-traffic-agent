"""构建期工具：从 OpenStreetMap 抓取北京城区主干路网几何，生成前端静态资产。

查询 Overpass API（trunk/primary 及匝道，五环外扩 bbox），WGS84→GCJ-02 转换后
输出 ``frontend/src/assets/data/beijing_roads.json``：
  {"roads": [{"name": str, "highway": str, "coords": [[lng,lat], ...]}]}

只依赖 requests；重跑即可更新（OSM 数据偶有更新）。
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import requests

HEADERS = {"User-Agent": "traffic-agent-roadnet/0.1 (educational project)", "Accept": "application/json"}

OUT = Path(__file__).resolve().parents[1] / "frontend" / "public" / "data" / "beijing_roads.json"
# 五环外扩 bbox 拆成 2x2 四象限，降低单次查询体量
BBOXES = [
    "39.72,116.15,39.90,116.40",
    "39.72,116.40,39.90,116.65",
    "39.90,116.15,40.06,116.40",
    "39.90,116.40,40.06,116.65",
]
ENDPOINTS = [
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.osm.jp/api/interpreter",
]

_X_PI = math.pi * 3000.0 / 180.0


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """WGS84 → GCJ-02（国测局标准偏移算法，北京区域误差<1m 级）。"""
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - 0.00669342162296594323 * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlng = (dlng * 180.0) / ((math.pi * 6378245.0 / sqrtmagic) * math.cos(radlat) * math.pi)
    dlat = (dlat * 180.0) / ((math.pi * 6378245.0 / sqrtmagic) * math.pi)
    return lng + dlng, lat + dlat


def _transform_lng(lng: float, lat: float) -> float:
    ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lng * math.pi) + 40.0 * math.sin(lng / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(lng / 12.0 * math.pi) + 300.0 * math.sin(lng / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def _transform_lat(lng: float, lat: float) -> float:
    ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lat * math.pi) + 40.0 * math.sin(lat / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(lat / 12.0 * math.pi) + 320.0 * math.sin(lat * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def fetch_bbox(bbox: str) -> list[dict] | None:
    """单象限查询，轮换端点，返回 elements 或 None。"""
    query = f"[out:json][timeout:120];way[\"highway\"~\"^(trunk|trunk_link|primary|primary_link)$\"]({bbox});out geom;"
    for attempt in range(8):
        url = ENDPOINTS[attempt % len(ENDPOINTS)]
        print(f"  端点: {url.split('/')[2]}")
        try:
            r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=180)
            print(f"  HTTP {r.status_code}, {len(r.content) / 1024:.0f} KB")
            if r.status_code != 200:
                time.sleep(12)
                continue
            data = r.json()
            return data.get("elements", [])
        except Exception as exc:
            print("  失败:", str(exc)[:100])
            time.sleep(12)
    return None


def main() -> int:
    # 合并模式：载入已有资产，只补新 way
    existing: list[dict] = []
    seen: set[int] = set()
    if OUT.exists():
        try:
            existing = json.loads(OUT.read_text(encoding="utf-8")).get("roads", [])
            for r in existing:
                if "id" in r:
                    seen.add(r["id"])
        except json.JSONDecodeError:
            existing = []

    added: list[dict] = []
    failed_quadrants = 0
    for i, bbox in enumerate(BBOXES):
        print(f"象限 {i + 1}/4 ({bbox})")
        part = fetch_bbox(bbox)
        if part is None:
            print("该象限失败，跳过")
            failed_quadrants += 1
            continue
        for el in part:
            if el.get("type") == "way" and el["id"] not in seen:
                seen.add(el["id"])
                added.append(el)
        time.sleep(3)
    if failed_quadrants == len(BBOXES):
        print("全部象限失败")
        return 1

    roads = []
    for r in existing:
        roads.append(r)
    for el in added:
        tags = el.get("tags") or {}
        name = tags.get("name")
        geom = el.get("geometry")
        if not name or not geom:
            continue
        coords = [wgs84_to_gcj02(p["lon"], p["lat"]) for p in geom]
        roads.append({"id": el["id"], "name": name, "highway": tags.get("highway", ""), "coords": coords})

    # 去重：同一 way 可能在多次合并中重复（早期记录不带 id）
    unique: dict[tuple, dict] = {}
    for r in roads:
        key = (r["name"], len(r["coords"]), tuple(r["coords"][0]), tuple(r["coords"][-1]))
        unique.setdefault(key, r)
    roads = list(unique.values())

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"roads": roads}, ensure_ascii=False), encoding="utf-8")
    size_mb = OUT.stat().st_size / 1024 / 1024
    print(f"完成：{len(roads)} 条道路 -> {OUT} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
