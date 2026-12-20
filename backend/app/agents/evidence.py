"""在模型外绑定路况观测、仿真输入和对比表。"""
import math
import re
from zipfile import ZipFile


def verify_files(files, text):
    from ..tools.report_export import reports_dir
    names = {item.get("type"): item["name"] for item in files}
    if not names.get("docx") or not names.get("md"):
        raise ValueError("缺少 Word 或 Markdown 报告")
    folder = reports_dir()
    with ZipFile(folder / names["docx"]) as doc:
        if not doc.read("word/document.xml") or (folder / names["md"]).read_text(encoding="utf-8") != text:
            raise ValueError("报告导出内容不匹配")


def observations(data, source):
    if not isinstance(data, dict):
        return
    road = data.get("road") or ""
    details = data.get("评估") or data
    for row in list(details.get("拥堵路段TOP") or []) + ([details] if road else []):
        section = row.get("路段方向") or row.get("section_desc") or row.get("路段") or ""
        name = " ".join(filter(None, [road, section]))
        try:
            speed = float(row.get("速度", row.get("speed", row.get("平均车速km/h"))))
        except (TypeError, ValueError):
            continue
        if name and 0 < speed <= 120:
            yield {"name": name, "speed": speed, "source": source}


def historical_observations(data,goal):
    """历史道路速度需来自本次查询，按指定快照和早晚高峰限定时间。"""
    from datetime import datetime,timedelta
    target=re.search(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}(?: [0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?",goal)
    prefix=target[0] if target else ""
    if not prefix and re.search("昨天|昨日|昨晚|昨早|前天",goal):
        prefix=str(datetime.now().date()-timedelta(days=2 if "前天" in goal else 1))
    for road,points in data.get("序列",{}).items():
        for point in points:
            ts=point["时间"]
            if not ts.startswith(prefix):continue
            hour=int(ts[11:13])
            if "早高峰" in goal and "晚高峰" not in goal and not 7<=hour<10:continue
            if "晚高峰" in goal and "早高峰" not in goal and not 17<=hour<20:continue
            speed=point.get("速度")
            if isinstance(speed,(int,float)) and 0<speed<=120:
                yield {"name":road,"speed":speed,"source":"高德历史 · "+ts}


def target_roads(goal):
    from ..api.assistant import road_names
    from .. import db
    goal=goal.split("（任务标识：")[0]
    names=set(road_names())
    with db.db() as conn:
        names.update(r[0] for r in conn.execute("SELECT DISTINCT name FROM traffic_series WHERE kind='road' AND json_extract(extra,'$.provider')='amap' AND length(name)>1"))
    found=[]
    for name in sorted(names,key=len,reverse=True):
        if name in goal:
            found.append(name)
            goal=goal.replace(name," ")
    return found

def same_road(name,target):
    return name==target or (re.fullmatch("[东西南北][二三四五六]环路?",target) is not None and name.removesuffix("路")==target.removesuffix("路"))

def scope_warning(goal,road):
    if not road:return ""
    targets=target_roads(goal)
    if targets and not any(same_road(road,t) for t in targets):
        return f"目标道路为{'、'.join(targets[:3])}，仿真使用了{road}。此任务的改善率和推荐方案不能作为目标道路的治理依据。"
    return ""

def select_observation(text, rows, targets=()):
    match = re.search(r"最拥堵道路实测车速[：:]\s*([^\n=]+?)\s*[=＝]\s*(\d+(?:\.\d+)?)",
                      text.replace("*", "").replace(chr(96), ""))
    if not match:
        return None
    name, speed = match[1].strip(), float(match[2])
    if targets and not any(same_road(name,t) for t in targets):return None
    for row in rows:
        if targets and not (row["name"]==name or row["name"].startswith(name+" ") or same_road(row["name"],name)):continue
        if len(name) >= 2 and name in row["name"] and abs(row["speed"] - speed) < .051:
            return {**row, "road": name}
    return None


def _metrics(row):
    return {"travel_time_min": row.get("平均行程时间min", row.get("行程时间min")),
            "speed_kmh": row.get("平均车速km/h"),
            "delay_min": row.get("平均延误min", row.get("延误min/车"))}


def comparison(data, schemes, obs):
    rows = data["方案评估"]
    if [r["方案"] for r in rows] != [s["name"] for s in schemes]:
        raise ValueError("仿真方案与上游不匹配")
    control = {r["方案"]: r["行程时间改善%"] for r in data.get("解析模型对照", {}).get("方案评估", [])}
    table = []
    for row, scheme in zip(rows, schemes):
        improvement = row.get("行程时间改善%")
        if improvement is None or not math.isfinite(improvement):
            raise ValueError("仿真未返回有效改善率")
        costs = [m.get("cost") for m in scheme["measures"]]
        table.append({"scheme": row["方案"], **_metrics(row), "improvement_pct": improvement,
                      "cost": next((v for v in ("高", "中", "低") if v in costs), "待核"),
                      "stops": row.get("平均停车次数"), "unmapped": row.get("未建模措施", []),
                      "opposite_travel_min": row.get("对向", {}).get("平均行程时间min"),
                      "analytic_improvement_pct": control.get(row["方案"])})
    c = data["走廊"]
    cal = data.get("标定", {})
    caveat = data["口径说明"] + " 走廊为典型场景，参数为假设，改善率不代表实地效果。"
    if data.get("SUMO回退原因"):
        caveat += " SUMO 未能完成，已回退到解析模型。"
    missing = sorted({m for row in table for m in row["unmapped"]})
    if missing:
        caveat += " 未建模措施：" + "、".join(missing)
    return {"replay_id": data.get("replay_id"), "corridor": {"name": obs["road"], "observed_speed_kmh": obs["speed"],
                         "length_km": c.get("length_km") or c["仿真路网长度m"] / 1000},
            "observation": obs, "engine": data["engine"], "baseline": _metrics(data["现状"]),
            "comparison": table, "caveat": caveat,
            "calibration": (f"{cal['标定方式']}，误差 {cal['误差km/h']} km/h，{cal['标定说明']}"
                            if cal else "按观测车速反推饱和度")}


def results_table(review):
    lines = ["## 方案效果对比", f"仿真引擎 {review['engine']}。{review['calibration']}。",
             review["caveat"], "", "|方案|行程时间（分钟）|车速（km/h）|延误（分钟）|行程时间改善|",
             "|---|---:|---:|---:|---:|"]
    for row in [{"scheme": "现状", **review["baseline"]}, *review["comparison"]]:
        rate = f"{row['improvement_pct']}%" if "improvement_pct" in row else "—"
        lines.append(f"|{row['scheme']}|{row['travel_time_min']}|{row['speed_kmh']}|{row['delay_min']}|{rate}|")
    return "\n".join(lines)
