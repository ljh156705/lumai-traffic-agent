"""可审计的界面动作和数据摘要。仅允许查询及切换工作区。"""
from datetime import datetime
import re
import json
from . import monitor
from ..tools import events
from .. import config

LEVELS = ["缺测","畅通","缓行","拥堵","严重拥堵"]
ACTIONS = {
    "scan_congestion":("map","筛查主干道路况"), "get_city_traffic":("map","查询城市路况"),
    "get_district_traffic":("map","核查区域路况"), "get_road_traffic":("map","查询道路实况"),
    "query_local_history":("history","调取历史采样"), "history_summary":("history","核对历史基线"),
    "query_events":("events","筛选事件与有效期"),"collect_traffic_events":("events","检索交通事件"),
    "search_knowledge":("","查阅专业知识库"), "web_search":("","查询公开资料"),
    "read_page":("","核对来源正文"), "run_corridor_simulation":("","计算治理效果"),
    "export_report":("","导出研判报告")}

def evidence(name,result):
    data=result.get("data") or {}
    items=[]
    if not result.get("ok"):
        err=result.get("error","").removeprefix("RuntimeError: ")
        return [{"title":"查询未成功","text":"高德"+"路况当日配额已用完" if "配额" in err else err if err.startswith("高德") and len(err)<40 else "未获得可靠结果，请检查服务配置或稍后重试。"}]
    if name=="get_road_traffic" and data.get("provider")=="amap":
        speed=data.get("样本平均车速km/h")
        text=data["概览描述"]+(f"。样本平均车速 {speed:g} km/h。" if speed is not None else "。")
        return [{"title":"高德 · "+data["road"]+" · 定位点周边约 5 公里","text":text}]
    def visit(v):
        if len(items)>=8: return
        if isinstance(v,list):
            for x in v: visit(x)
        elif isinstance(v,dict):
            url=v.get("source_url") or v.get("url") or v.get("link")
            if v.get("title") or url:
                items.append({"title":str(v.get("title") or url)[:140],
                    "url":url if isinstance(url,str) and url.startswith(("https://","http://")) else None,
                    "text":str(v.get("validity") or "")+" "+str(v.get("content") or v.get("summary") or v.get("snippet") or v.get("正文") or "")[:420]})
            for x in v.values():visit(x)
        elif isinstance(v,str) and "http" in v:
            for u in re.findall(r"https?://[^\s<>\]）)\"]+",v)[:5]:
                items.append({"title":u.split("/")[2],"url":u,"text":"联网检索原文"})
    visit(data)
    if not items:
        label=ACTIONS.get(name,("",name))[1]
        text=json.dumps(data,ensure_ascii=False,default=str)
        if isinstance(data,dict):
            text=" · ".join(f"{k} {v}" for k,v in data.items() if v is not None and isinstance(v,(str,int,float)) and "目录" not in k) or text
        items.append({"title":label,"text":text[:500]})
    return items[:8]


from functools import lru_cache

@lru_cache(maxsize=1)
def road_names():
    names=set(monitor.BEIJING_TRUNK_ROADS)
    try:
        geo=json.loads((config.PROJECT_ROOT/"frontend/public/data/beijing_roads.json").read_text("utf8"))
        names.update(r["name"] for r in geo["roads"] if r.get("name"))
    except (OSError, ValueError, KeyError):
        pass
    return sorted(names,key=len,reverse=True)

from ..traffic_intent import historical, LOCAL_TOOLS

def inspect_question(question, context):
    """直接操作请求由本机执行；复杂问题将这些带时点的证据交给模型。"""
    names=road_names()
    if config.get("traffic.provider")=="amap":
        from .. import db
        with db.db() as c:
            extra=c.execute("SELECT name FROM traffic_series WHERE kind='road' AND ts=(SELECT max(ts) FROM traffic_series WHERE kind='city' AND json_extract(extra,'$.zones') IS NOT NULL)").fetchall()
        names=sorted(set(names).union(r[0] for r in extra),key=len,reverse=True)
    explicit=next((n for n in names if n in question),"")
    road=explicit or (context.get("road") if context.get("road") in names and not re.search("全市|各路|哪些路|所有",question) else "")
    hist=historical(question,context) and not re.search("回看|回放|快照|这张地图|打开.*地图",question)
    hours=168 if re.search("168 ?小时|7 天|7天|一周",question) else 6 if re.search("6 ?小时",question) else 24
    if re.search("回放.*仿真|播放.*仿真|打开.*仿真|演示.*仿真|看.*教学案例",question):
        return {"view":"replay","title":"打开 SUMO 教学案例","answer":"已打开教学走廊的基准与方案对比。可切换方案，点击色图查看该时刻的车辆分布。","local":True}
    if re.search("生成.*(报告|治理方案)|启动.*研判|打开.*推演|制定.*方案",question):
        return {"view":"workflow","title":"准备治理任务","goal":question,"answer":"已填入研判目标。点击「开始研判」后将调用模型及交通接口，生成方案对比与报告。","local":True}
    if re.search("事件|管制|施工|事故",question) and not hist:
        rows=events.list_events(168,200,road)
        valid=sum(r["validity"]=="有效期内" for r in rows)
        return {"view":"events","road":road,"title":"核查事件有效期","answer":f"{road or '事件库'}检索到 {len(rows)} 条线索，{valid} 条处于有效期，其余时间待核实。事件与拥堵是否有关，还需核对位置与时段。",
                "refs":evidence("query_events",{"ok":True,"data":rows}) if rows else []}
    if hist:
        source="amap"
        fs=monitor.same_source(monitor.frames(hours),source)
        if road and any(road+"路" in f["roads"] for f in fs) and not any(road in f["roads"] for f in fs):road+="路"
        vals=[(x["ts"],x["roads"].get(road,{}).get("index") if road else x["index"]) for x in fs]
        valid=[r for r in vals if r[1] is not None]
        text="高德中心城区 · "+f"{road or '主干道样本'}近 {hours} 小时有 {len(valid)} / {len(vals)} 轮有效。"
        if valid:
            ts,peak=max(valid,key=lambda v:v[1])
            text+=f"最高点出现在 {ts[5:16]}，"+("状态为"+LEVELS[int(peak)] if road else f"指数为 {peak:.2f}")+"。"
        text+="缺测时段不能据此推断畅通。"
        return {"view":"history","source":source,"title":"比较本地采样","hours":hours,"road":road,"answer":text,
                "refs":[{"title":"本地历史 · 北京主干道","text":text}]}
    if not road and not re.search("路况|拥堵|地图|哪.*堵|路段|高峰|回看|回放|交通态势",question):
        return None
    s=monitor.snapshot()
    ts=""
    if re.search("回看|回放|上次|晚高峰|早高峰|最近达标",question):
        from datetime import timedelta
        cutoff=(datetime.now()-timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        choices=[x for x in s["timeline"] if x["index"] is not None and x["ts"]>=cutoff]
        if "晚高峰" in question: choices=[x for x in choices if 17<=int(x["ts"][11:13])<20]
        if "早高峰" in question: choices=[x for x in choices if 7<=int(x["ts"][11:13])<10]
        if not choices:
            period="晚高峰" if "晚高峰" in question else "早高峰" if "早高峰" in question else "该时段"
            return {"view":"history","source":"amap","hours":24,"title":"核对高德历史覆盖","answer":f"近 24 小时没有可回放的高德{period}有效快照，无法判断最堵时刻。","local":True}
        ts=(choices[-1] if "达标" in question else max(choices,key=lambda r:r["index"]))["ts"]
    elif context.get("ts") and not re.search("实时|现在|当前|最新",question):
        ts=context["ts"]
    if ts:
        s=monitor.snapshot(ts)
    if road and any(r["name"]==road+"路" for r in s["roads"]) and not any(r["name"]==road for r in s["roads"]):road+="路"
    a=s["alerts"]
    pick=road or (a[0]["name"] if a else "")
    text=(s["provider"] or "")+("历史回放" if ts else "最近一次采样")+f" {s['ts'] or '暂无'}，有效 {s['valid']}/{s['total']} 条。"
    if s.get("provider")=="高德":
        text=f"高德中心城区{'历史回放' if ts else '最近采样'} {s['ts'] or '暂无'}，{s.get('zones',0)}/5 个区域，{s.get('validSegments',0)} 个有效分段，按同名道路最堵分段归类。"
    if not s["sufficient"]:text+="覆盖不足，不发布整体指数。"
    if s.get("issue") and not ts:text+=s["issue"]+"。"
    if road:
        v=next((r for r in s["roads"] if r["name"]==road),{"index":None,"desc":"未纳入定时采样。"})
        text+=road+" "+LEVELS[int(v["index"] or 0)]+"。"+(v.get("desc") or "")
    elif a:
        text+="列入核查的道路有 "+str(len(a))+" 条，优先查看 "+ "、".join(r["name"] for r in a[:3])+"。"
    elif s["valid"]:text+="已采样道路中未见拥堵，其他道路未知。"
    return {"view":"map","ts":ts,"road":pick,"title":"定位监测道路" if pick else "读取路网快照",
            "answer":text,"refs":[{"title":(s["provider"] or "本地")+" · 主干道快照","text":text}],
            "live":bool(road and not ts and re.search("实时|现在|当前|即时|最新",question))}


def direct(q):
    return bool(re.match(r"^(?:请|帮我)?(?:即时查询|打开|显示|定位|查看|回看|播放|切换|回放|带我看)",q)) and not re.search("分析|原因|为什么|如何|建议|解释",q)

