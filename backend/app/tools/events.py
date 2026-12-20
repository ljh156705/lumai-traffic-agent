"""交通事件情报通道：联网定向检索 → LLM 结构化抽取 → 去重入库。

查询模板按「区域 × 事件类型」生成（施工/管制/事故/大型活动/出行提示），
先用 batch_search 收线索，再对可读的网页 extract 全文，最后让 LLM 把
「线索+正文」抽成结构化事件对象落库。按需检索与定时巡检共用本通道。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta

from .. import config, db
from ..llm import client as llm
from . import web_search

log = logging.getLogger("events")

_QUERY_TEMPLATES = [
    "{city}{area} 施工 占道",
    "{city}{area} 交通管制",
    "{city} 大型活动 交通出行提示",
    "{city} 交通事故 路况",
]

_EXTRACT_PROMPT = """你是交通事件情报抽取器。从下面的搜索线索/网页正文中抽取「影响城市交通的事件」，
输出 JSON 数组（没有事件就输出 []），每个元素的字段：
{{"etype": "施工|管制|事故|大型活动|突发事件|其他", "area": "影响区域或道路", "title": "一句话标题",
  "summary": "2-3句摘要", "start_time": "YYYY-MM-DD HH:MM 或 null", "end_time": "同上或 null",
  "published_at": "报道的发布日期 YYYY-MM-DD 或 null",
  "source_url": "来源链接", "source_name": "来源名称", "confidence": 0.0-1.0}}
只抽确实影响交通的事件；confidence 按来源权威性给（政府公告高、自媒体低）。
材料里多是旧闻：start_time、end_time、published_at 一律按原文里的日期填，原文没有日期就填 null，不要用今天的日期。
城市：{city}。材料：
{material}"""

# 有开始（或发布）时间、没有结束时间的事件，过了这么久就视为旧闻（单位：天）。
# 事故几小时就清撤，应急响应几天就解除，施工可能持续数月。搜索引擎返回的多是几个月前的报道，
# 没有这一道判断，12 月的早高峰简报里会出现 7 月的防汛响应
_STALE_DAYS = {"事故": 2, "大型活动": 3, "突发事件": 7, "管制": 14, "施工": 180}
_STALE_DAYS_DEFAULT = 30


async def collect_events(area: str = "", max_pages: int = 2) -> dict:
    """执行一轮事件采集并入库。area 为空则面向全市。"""
    city = config.get("collector.city_name", "北京")
    if city not in ("北京", "北京市"):
        raise ValueError("事件监测暂仅支持北京")
    area = area or "全市"
    queries = [t.format(city=city, area=area) for t in _QUERY_TEMPLATES]

    # 1) 批量搜索收线索
    leads_text = (await web_search.batch_search({"queries": queries})).get("结果", "")

    # 2) 对线索里前几个 URL 抓全文（限流保护，最多 max_pages 个）
    urls = []
    for line in leads_text.split("\n"):
        line = line.strip()
        if line.startswith("- **URL**:"):
            u = line.split(":", 1)[1].strip(" *")
            if u.startswith("http") and u not in urls:
                urls.append(u)
    pages = []
    for u in urls[:max_pages]:
        try:
            page = await web_search.read_page({"url": u})
            pages.append(page.get("正文", "")[:6000])
        except Exception as exc:
            log.info("extract失败 %s: %s", u, exc)

    # 3) LLM 结构化抽取
    material = leads_text[:8000] + "\n\n" + "\n\n".join(pages)
    prompt = _EXTRACT_PROMPT.format(city=city, material=material[:16000])
    raw = await llm.chat_once(
        [{"role": "user", "content": prompt}],
        temperature=0.1, max_tokens=4096, thinking_disabled=True,
    )
    if raw.get("finish_reason") == "length":
        raise ValueError("事件整理结果超过模型输出上限，本轮未写入事件；请缩小道路或区域范围后重试")
    events = _parse_json_array(raw.get("content") or "")

    # 4) 去重入库。已结束和疑似旧闻不入库，只计数
    batch_id = f"evt_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    saved, skipped, stale = 0, 0, 0
    confirmed, clues = 0, 0
    visible = []
    now = datetime.now()
    with db.db() as conn:
        for ev in events:
            if not isinstance(ev, dict) or not ev.get("title"):
                continue
            ev["validity"] = event_validity(ev, now)
            if ev["validity"] in ("已过期", "疑似过期"):
                stale += 1
                continue
            key = hashlib.md5(f"{ev.get('title')}|{ev.get('area')}|{ev.get('start_time')}|{ev.get('end_time')}".encode()).hexdigest()
            try:
                conn.execute(
                    "INSERT INTO events (etype, area, title, summary, start_time, end_time,"
                    " source_url, source_name, published_at, confidence, dedup_key, batch_id)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ev.get("etype") or "其他", ev.get("area") or area, ev["title"],
                        ev.get("summary"), ev.get("start_time"), ev.get("end_time"),
                        ev.get("source_url"), ev.get("source_name"),
                        _publish_date(ev.get("published_at")),
                        min(1.0, max(0.0, float(ev["confidence"] if ev.get("confidence") is not None else 0.5))), key, batch_id,
                    ),
                )
                saved += 1
                if ev["validity"] == "有效期内":
                    confirmed += 1
                elif ev["validity"] == "时间待核实":
                    clues += 1
                if ev["validity"] != "未开始":
                    visible.append(ev)
            except (ValueError, TypeError):
                log.warning("跳过置信度格式异常的事件")
            except sqlite3.IntegrityError:
                skipped += 1
    log.info("事件采集完成[%s/%s]: 新增%d 重复%d 排除旧闻%d", city, area, saved, skipped, stale)
    return {"city": city, "area": area, "batch_id": batch_id,
            "新增事件": saved, "其中有效期内": confirmed, "其中时间待核实": clues,
            "排除旧闻": stale, "重复跳过": skipped, "事件列表": visible,
            "说明": "仅列新增线索，排除已结束和疑似旧闻。时间待核实的线索不能作为当前归因证据"}


def _parse_json_array(text: str) -> list:
    """宽容解析 LLM 输出的 JSON 数组（容忍 ```json 包裹与尾随文本）。"""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    try:
        arr = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("["), text.rfind("]")
        if start < 0 or end <= start or text.lstrip().startswith("{"):
            raise ValueError("事件整理失败：模型未返回事件数组，本轮未写入事件") from None
        try:
            arr = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            raise ValueError("事件整理失败：模型返回的数据格式不完整，请重试") from None
    if not isinstance(arr, list):
        raise ValueError("事件整理失败：模型返回格式应为事件数组")
    return arr


async def collect_events_tool(args: dict) -> dict:
    return await collect_events(
        area=args.get("area", ""),
        max_pages=int(args.get("max_pages", 2)),
    )


def event_validity(event: dict, now: datetime) -> str:
    """按北京时间判断影响窗口。日期型结束时间包含当天，``24:00`` 按次日零点。

    返回 有效期内 / 未开始 / 已过期 / 疑似过期 / 时间待核实。``疑似过期`` 指有开始（或发布）
    时间、没有结束时间，且已经过去太久——按事件类型用 ``_STALE_DAYS`` 判断。
    """
    def parse(value, end=False):
        try:
            raw = str(value or "").strip()
            next_day = raw.endswith("24:00")
            raw = raw[:10] if next_day else raw
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is not None:
                dt = dt.astimezone().replace(tzinfo=None)
            if (end and len(raw) == 10) or next_day:
                dt += timedelta(days=1)
            return dt
        except (ValueError, OverflowError):
            return None

    start = parse(event.get("start_time"))
    end = parse(event.get("end_time"), True)
    if end and end <= now:
        return "已过期"
    if start and start > now:
        return "未开始"
    if start and end:
        return "有效期内"
    anchor = start or parse(event.get("published_at"))
    if anchor:
        limit = timedelta(days=_STALE_DAYS.get(event.get("etype") or "", _STALE_DAYS_DEFAULT))
        if now - anchor > limit:
            return "疑似过期"
    return "时间待核实"


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _publish_date(value) -> str | None:
    """抽取结果里的发布日期只认开头的 YYYY-MM-DD，其余一律当作没有。"""
    found = _DATE.match(str(value or "").strip())
    return found.group(0) if found else None


def list_events(hours: int = 168, limit: int = 200, area: str = "") -> list[dict]:
    now = datetime.now()
    since = (now - timedelta(hours=max(1, min(hours, 87600)))).strftime("%Y-%m-%d %H:%M:%S")
    sql = "SELECT * FROM events WHERE (created_at>=? OR end_time IS NOT NULL)"
    params = [since]
    if area:
        sql += " AND (area LIKE ? OR title LIKE ?)"
        params.extend([f"%{area}%"] * 2)
    active, unknown = [], []
    with db.db() as conn:
        for row in conn.execute(sql + " ORDER BY confidence DESC, id DESC", params):
            item = dict(row)
            item["validity"] = event_validity(item, now)
            if item["validity"] == "有效期内":
                active.append(item)
            elif item["validity"] == "时间待核实" and item["created_at"] >= since:
                unknown.append(item)
    return (active + unknown)[:max(0, limit)]


async def query_events(args: dict) -> dict:
    hours = int(args.get("hours", 48))
    items = list_events(hours, 30, args.get("area") or "")
    return {"回看小时": hours, "事件数": len(items), "事件": items,
            "说明": "有效期内含更早入库的长期事件。时间待核实只作线索，禁止据此认定当前成因。"}


def register_all() -> None:
    from .registry import register

    register("collect_traffic_events", {
        "name": "collect_traffic_events",
        "description": "执行一轮交通事件采集：按区域定向联网检索施工/管制/事故/大型活动，"
                       "结构化抽取后入库（返回新发现的事件列表）",
        "parameters": {"type": "object", "properties": {
            "area": {"type": "string", "description": "区域/道路名，空=全市"},
            "max_pages": {"type": "integer", "description": "抓全文的网页数上限，默认2"},
        }},
    }, collect_events_tool)

    register("query_events", {
        "name": "query_events",
        "description": "查询已采集入库的交通事件（按区域过滤，回看指定小时数）",
        "parameters": {"type": "object", "properties": {
            "area": {"type": "string", "description": "区域/道路过滤，可选"},
            "hours": {"type": "integer", "description": "回看小时数，默认48"},
        }},
    }, query_events)
