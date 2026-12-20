"""区级拥堵指数：各区区内主干道的实时状态按里程加权平均。

与全市指数同一构造（主干道整体状态的加权平均，1 畅通 ~ 4 严重拥堵）、同一道路等级，
所以可以直接和全市指数比较；复用每 5 分钟一次的主干道采集，历史与全市序列同步积累。

权重 = 每条主干道落在各区的里程占比：沿路网几何每 150 米取一点，判断落在哪个区界内。
算一次缓存到 data/cache/road_districts.json，路网或区界文件变了会重算。
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from .. import config, db

def _districts_file() -> Path:
    """区界文件：打包后在解包目录的 app/data/，源码运行时在 backend/app/data/。"""
    bundled = config.PROJECT_ROOT / "app" / "data" / "beijing_districts.json"
    return bundled if bundled.exists() else Path(__file__).resolve().parents[1] / "data" / "beijing_districts.json"
_OSM_ALIAS = {"机场高速": ["首都机场高速公路联络线"]}  # 与大屏 waysFor 相同的显式别名
# 环线分段在 OSM 里只有整环名：按位置截取——north=靠北的三分之一，middle=中间三分之一
_RING_PART = {"东三环北路": "north", "西三环中路": "middle", "北三环中路": "middle", "南三环中路": "middle"}
MIN_EXACT_WAYS = 3  # 精确命名的 way 太少时，改用整环名按位置截取
MIN_WEIGHT = 0.25  # 区内主干道里程不足 0.25 条路的不出指数（样本太少）
_SAMPLE_STEP_M = 150.0
_TS_FMT = "%Y-%m-%d %H:%M:%S"
_BASE_RE = re.compile(r"(中路|北路|南路|西路|东路|辅路)$")

_A, _EE = 6378245.0, 0.00669342162296594323


# ---------- 几何工具 ----------

def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """OSM 路网是 WGS-84，区界是 GCJ-02，判定归属前先转过去。"""
    x, y = lng - 105.0, lat - 35.0
    dlat = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    dlat += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    dlat += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    dlat += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    dlng = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    dlng += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    dlng += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    dlng += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    radlat, magic = lat / 180.0 * math.pi, 1 - _EE * math.sin(lat / 180.0 * math.pi) ** 2
    sqrtmagic = math.sqrt(magic)
    dlat = dlat * 180.0 / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlng = dlng * 180.0 / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return lng + dlng, lat + dlat


def _in_ring(lng: float, lat: float, ring: list) -> bool:
    inside = False
    x1, y1 = ring[-1]
    for x2, y2 in ring:
        if (y1 > lat) != (y2 > lat) and lng < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def _dist_m(p: tuple[float, float], q: tuple[float, float]) -> float:
    dx = (q[0] - p[0]) * math.cos(math.radians((p[1] + q[1]) / 2)) * 111320.0
    dy = (q[1] - p[1]) * 110540.0
    return math.hypot(dx, dy)


def sample_along(coords: list, step_m: float = _SAMPLE_STEP_M) -> list[tuple[float, float]]:
    """沿折线每隔 step_m 米取一个点；短于一个步长的折线取中点。"""
    pts, carry = [], 0.0
    for p, q in zip(coords, coords[1:]):
        seg = _dist_m(p, q)
        if seg <= 0:
            continue
        d = step_m - carry
        while d <= seg:
            f = d / seg
            pts.append((p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f))
            d += step_m
        carry = seg - (d - step_m)
    if not pts and len(coords) >= 2:
        pts.append(((coords[0][0] + coords[-1][0]) / 2, (coords[0][1] + coords[-1][1]) / 2))
    return pts


# ---------- 主干道几何 ----------

def _roads_file() -> Path:
    return config.PROJECT_ROOT / "frontend" / "public" / "data" / "beijing_roads.json"


def road_polylines() -> tuple[dict[str, list[list[tuple[float, float]]]], list[str]]:
    """(百度路名 → 几何, 只能用近似折线的路名)。几何为 GCJ-02 的 [lng, lat]。
    规则与大屏一致：精确名 → 环线按位置截取 → 别名 → 近似折线。"""
    from .trunk_roads import APPROX_GEOMETRY, BEIJING_TRUNK_ROADS

    index: dict[str, list] = {}
    if _roads_file().exists():
        for r in json.loads(_roads_file().read_text(encoding="utf-8")).get("roads", []):
            if r.get("name") and r.get("coords"):
                index.setdefault(r["name"], []).append([tuple(c) for c in r["coords"]])
    out: dict[str, list[list[tuple[float, float]]]] = {}
    approximated: list[str] = []
    for road in BEIJING_TRUNK_ROADS:
        ways = list(index.get(road, []))
        if len(ways) < MIN_EXACT_WAYS:
            base = _BASE_RE.sub("", road)
            family = [w for n, ws in index.items() if n and _BASE_RE.sub("", n) == base for w in ws]
            if road in _RING_PART and family:
                approx = APPROX_GEOMETRY.get(road) or []
                axis = 1 if _span(approx, 1) > _span(approx, 0) else 0  # 近似折线是矩形的哪条边
                lo, hi = min(p[axis] for p in approx), max(p[axis] for p in approx)
                part = _RING_PART[road]
                lo, hi = (lo + (hi - lo) * 2 / 3, hi) if part == "north" else (lo + (hi - lo) / 3, lo + (hi - lo) * 2 / 3)
                family = [w for w in family if lo <= _centroid(w, axis) <= hi]
                ways += family
            for alias in _OSM_ALIAS.get(road, []):
                if index.get(alias):
                    ways += index[alias]
                    if not index.get(road):  # 别名的几何不是这条路本身（联络线等），归属只能算示意
                        approximated.append(road)
        if ways:
            out[road] = [[wgs84_to_gcj02(*p) for p in w] for w in ways]
        elif road in APPROX_GEOMETRY:
            out[road] = [[tuple(p) for p in APPROX_GEOMETRY[road]]]
            approximated.append(road)
    return out, approximated


def _span(points: list, axis: int) -> float:
    return (max(p[axis] for p in points) - min(p[axis] for p in points)) if len(points) >= 2 else 0.0


def _centroid(coords: list, axis: int) -> float:
    """折线中点在某个轴上的坐标（转成 GCJ-02，才能和近似折线的范围比）。"""
    c = wgs84_to_gcj02(sum(p[0] for p in coords) / len(coords), sum(p[1] for p in coords) / len(coords))
    return c[axis]


def load_districts() -> list[tuple[str, list]]:
    """[(区名, 外环点列 [lng, lat]), …]，坐标 GCJ-02。"""
    path = _districts_file()
    if not path.exists():
        return []
    return [(d["name"], ring) for d in json.loads(path.read_text(encoding="utf-8"))
            for ring in d.get("rings", [])]


def _district_of(point: tuple[float, float], districts: list[tuple[str, list]]) -> str | None:
    for name, ring in districts:
        if _in_ring(point[0], point[1], ring):
            return name
    return None


# ---------- 权重 ----------

def compute_weights() -> dict[str, dict[str, float]]:
    """返回 {路名: {区: 里程占比}}，另带一个 _approx_geometry 键列出只能用近似折线的路（权重是示意级的）。"""
    districts = load_districts()
    polylines, approximated = road_polylines()
    out: dict[str, dict[str, float]] = {}
    for road, lines in polylines.items():
        acc: dict[str, int] = {}
        for coords in lines:
            for pt in sample_along(coords):
                name = _district_of(pt, districts)
                if name:
                    acc[name] = acc.get(name, 0) + 1
        total = sum(acc.values())
        if total:
            shares = {k: v / total for k, v in acc.items()}
            if road in approximated:  # 近似折线难免越过区界：占比不足 1/4 的区视为越界，不计入
                shares = {k: v for k, v in shares.items() if v >= 0.25}
            if shares:
                out[road] = {k: round(v / sum(shares.values()), 4) for k, v in shares.items()}
    out["_approx_geometry"] = sorted(approximated)
    return out


def road_district_weights() -> dict[str, dict[str, float]]:
    """主干道 → {区: 里程占比}。带缓存；缓存 signature 记录路网与区界文件的大小和修改时间。"""
    files = [_districts_file(), _roads_file()]
    sig = [[p.name, p.stat().st_size, int(p.stat().st_mtime)] if p.exists() else [p.name, 0, 0] for p in files]
    cache = Path(config.DATA_DIR) / "cache" / "road_districts.json"
    if cache.exists():
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("signature") == sig:
                return saved["weights"]
        except (OSError, json.JSONDecodeError, KeyError):
            pass
    weights = compute_weights()
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"signature": sig, "weights": weights}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return weights


def district_indexes(road_status: dict[str, float], weights: dict | None = None) -> dict[str, dict]:
    """由各主干道状态值算各区指数。road_status: {路名: 状态值 1~4}（缺失的道路不参与，自动归一）。"""
    weights = weights if weights is not None else road_district_weights()
    num: dict[str, float] = {}
    den: dict[str, float] = {}
    roads: dict[str, list] = {}
    for road, st in road_status.items():
        try:
            st = float(st)
        except (TypeError, ValueError):
            continue
        if st not in (1, 2, 3, 4):
            continue
        for d, w in weights.get(road, {}).items():
            num[d] = num.get(d, 0.0) + st * w
            den[d] = den.get(d, 0.0) + w
            roads.setdefault(d, []).append(road)
    return {d: {"index": round(num[d] / den[d], 2), "roads": sorted(roads[d]), "weight": round(den[d], 2)}
            for d in num if den[d] >= MIN_WEIGHT}


# ---------- 入库与读取 ----------

def store(ts: str, road_status: dict[str, float], *, min_coverage: float = 0.0) -> int:
    """把一个时刻的区级指数写入时序库（kind=district）。返回写入行数。"""
    if str(config.get("collector.city_adcode")) != "110000":
        return 0
    weights = road_district_weights()
    rows = district_indexes(road_status, weights)
    with db.db() as conn:
        stored = 0
        for d, info in rows.items():
            total = sum(w.get(d, 0) for w in weights.values() if isinstance(w, dict))
            valid = sum(weights[r][d] for r in info["roads"])
            if not total or valid < min_coverage * total:
                continue
            stored += 1
            conn.execute(
                "INSERT INTO traffic_series (ts, city_adcode, kind, name, congestion_index, speed, extra)"
                " VALUES (?,?,?,?,?,?,?)",
                (ts, str(config.get("collector.city_adcode")), "district", d, info["index"], None,
                 json.dumps({"roads": info["roads"], "weight": info["weight"], "coverage": round(valid / total, 4),
                             "口径": "整条路状态按落在区内的长度占比加权，不能定位区内拥堵点"},
                            ensure_ascii=False)),
            )
    return stored


def backfill() -> int:
    """用已有的主干道快照补算采集器升级前的区级指数（已算过的时刻跳过）。"""
    with db.db() as conn:
        have = {r["ts"] for r in conn.execute("SELECT DISTINCT ts FROM traffic_series WHERE city_adcode='110000' AND kind='district'")}
        have.update(r["ts"] for r in conn.execute(
            "SELECT ts FROM traffic_series WHERE city_adcode='110000' AND kind='city' AND congestion_index IS NULL"))
        rows = conn.execute(
            "SELECT ts, name, congestion_index FROM traffic_series"
            " WHERE city_adcode='110000' AND kind='road' AND congestion_index IS NOT NULL AND COALESCE(json_extract(extra,'$.provider'),'baidu')!='amap' ORDER BY ts"
        ).fetchall()
    by_ts: dict[str, dict] = {}
    for r in rows:
        if r["ts"] not in have:
            by_ts.setdefault(r["ts"], {})[r["name"]] = r["congestion_index"]
    from .trunk_roads import BEIJING_TRUNK_ROADS
    expected = set(BEIJING_TRUNK_ROADS)
    stored = 0
    for ts, st in by_ts.items():
        valid = {r for r, v in st.items() if r in expected and v in (1, 2, 3, 4)}
        if valid and len(valid) < 0.8 * len(expected):
            continue
        stored += store(ts, st, min_coverage=0.8 if valid else 0.0)
    return stored


def latest(max_age_min: int = 15) -> dict[str, dict] | None:
    """最近一轮区级指数：{区: {index, roads, weight}}；太久没有新快照则返回 None。"""
    with db.db() as conn:
        row = conn.execute("SELECT MAX(ts) t FROM traffic_series WHERE city_adcode='110000' AND kind IN ('city','district')").fetchone()
        if not row or not row["t"]:
            return None
        ts = row["t"]
        if datetime.now() - datetime.strptime(ts, _TS_FMT) > timedelta(minutes=max_age_min):
            return None
        rows = conn.execute(
            "SELECT name, congestion_index, extra FROM traffic_series WHERE city_adcode='110000' AND kind='district' AND ts=?", (ts,)
        ).fetchall()
    out = {}
    for r in rows:
        extra = json.loads(r["extra"] or "{}")
        out[r["name"]] = {"index": r["congestion_index"], "roads": extra.get("roads", []), "ts": ts}
    return out or None
