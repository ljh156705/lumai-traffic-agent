"""只读本地采样，快速筛查是否需要升级调查。"""
import re
from datetime import datetime,timedelta
from . import monitor
from ..traffic_intent import historical

def assess(goal):
    date=re.search(r"20\d\d-\d\d-\d\d(?: \d\d:\d\d(?::\d\d)?)?",goal)
    prefix=date[0] if date else ""
    if not prefix and re.search("昨天|昨日|昨晚|前天",goal):
        prefix=str(datetime.now().date()-timedelta(days=2 if "前天" in goal else 1))
    am="早高峰" in goal
    pm="晚高峰" in goal
    if not (prefix or am or pm) and historical(goal,{}):
        return {"title":"请指定要核查的日期","note":"可输入 YYYY-MM-DD 和道路名，跨日趋势请到「查变化」对比。"}
    frames=monitor.frames(date=prefix[:10]) if prefix else monitor.frames(24)
    frames=[f for f in frames if f["ts"].startswith(prefix) and (not(am or pm) or
            (am and 7<=int(f["ts"][11:13])<10) or (pm and 17<=int(f["ts"][11:13])<20))]
    if not frames:return {"title":"所选时段暂无高德样本","note":"初判只读取本地记录。补齐目标时段样本后再评估。"}
    names={n for f in frames for n in f["roads"] if n}
    from .assistant import road_names
    road=next((n for n in sorted(names.union(road_names()),key=len,reverse=True) if n in goal),"")
    if road and road not in names and road+"路" in names:road+="路"
    f=frames[-1]
    ts=f["ts"]
    scope=road or "中心城区样本（未匹配具体道路）"
    meta={"scope":scope,"ts":ts}
    if road and road not in f["roads"]:
        return {**meta,"title":"该道路在此轮缺测","note":"无法判断拥堵程度。请核对路名和采样时段。"}
    if not f["sufficient"] and not road:
        return {**meta,"title":"区域覆盖不足","note":"请先补充观测，不宜给出区域判断。"}
    rows=[r for r in monitor.snapshot(ts)["alerts"] if not road or r["name"]==road]
    return {**meta,**classify(rows)}

def classify(rows):
    if not rows:
        return {"title":"样本中未见拥堵","note":"维持现有组织，继续监测。未覆盖路段状态未知。"}
    flagged=[r for r in rows if {"高于同期","突发加重"}.intersection(r["reasons"])]
    unknown=[r for r in rows if r["normal"] is None]
    r=(flagged or unknown or rows)[0]
    evidence=f"拥堵 {len(rows)} 条 · {r['name']} · 同期可比 {r['days']} 天 · "+"、".join(r["reasons"])
    if flagged:
        return dict(title="建议核查现场",evidence=evidence,note="优先核对异常方向、排队范围及事件时效。若持续或外溢，再做专项推演。")
    if unknown:
        return dict(title="同期证据不足，继续观察",evidence=evidence,note="至少需要 3 个同类日的同期样本。先记录排队长度和消散时间，单次拥堵不足以支持改道或调整车道。")
    return dict(title="未见明显偏离同期，维持现状",evidence=evidence,note="先观察高峰结束后的消散情况。若反复排队外溢或公交延误明显，再评估配时微调和路口秩序管理。")

