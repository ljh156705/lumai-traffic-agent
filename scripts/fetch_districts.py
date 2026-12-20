"""下载北京市各区边界（阿里 DataV.GeoAtlas，GCJ-02），精简后存成后端自带的静态数据。

用法：python scripts/fetch_districts.py
输出：backend/app/data/beijing_districts.json  —— [{name, adcode, rings: [[[lng, lat], ...], ...]}]
区界用于把主干道按里程分摊到各区（district_index），与路网一样是随程序打包的静态资源。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "backend" / "app" / "data" / "beijing_districts.json"
URL = "https://geo.datav.aliyun.com/areas_v3/bound/110000_full.json"


def _rings(geometry: dict) -> list:
    """Polygon: [ring, …]；MultiPolygon: [[ring, …], …]。只取外环，坐标保留 5 位小数。"""
    coords = geometry.get("coordinates") or []
    raw = coords if geometry.get("type") == "Polygon" else [ring for poly in coords for ring in poly[:1]]
    return [[[round(p[0], 5), round(p[1], 5)] for p in ring] for ring in raw]


def main() -> int:
    r = httpx.get(URL, timeout=30, headers={"User-Agent": "traffic-agent/1.0"})
    r.raise_for_status()
    features = r.json().get("features") or []
    out = []
    for f in features:
        props = f.get("properties") or {}
        geom = f.get("geometry") or {}
        rings = _rings(geom)
        if rings and props.get("name"):
            out.append({"name": props["name"], "adcode": str(props.get("adcode") or ""), "rings": rings})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已写入 {OUT}：{len(out)} 个区，{OUT.stat().st_size / 1024:.0f} KB")
    print("  " + "、".join(d["name"] for d in out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
