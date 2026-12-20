"""APScheduler 定时任务：数据采集轮询 + 事件定时巡检（值守）。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import config, db
from .tools import collector, events

log = logging.getLogger("scheduler")
_scheduler: AsyncIOScheduler | None = None


async def _collect_job() -> None:
    from .traffic_control import tick
    await tick()


async def run_patrol() -> dict:
    """执行一次事件巡检：采集事件并生成值守简报入库。定时任务与手动触发共用。"""
    from datetime import datetime

    result = await events.collect_events(area="")
    city = config.get("collector.city_name", "北京")
    now = datetime.now()
    confirmed = int(result.get("其中有效期内", 0))
    clues = int(result.get("其中时间待核实", 0))
    brief_md = (
        f"## 🚨 事件巡检简报 · {now.strftime('%Y-%m-%d %H:%M')}\n\n"
        f"监测城市：{city}（全市巡检）\n\n"
        f"- 当前有效事件：**{confirmed}** 条\n"
        f"- 时间待核实的线索：{clues} 条（只作线索，不能直接作为归因依据）\n"
        f"- 排除的旧闻或已结束事件：{result.get('排除旧闻', 0)} 条；重复跳过：{result.get('重复跳过', 0)} 条\n\n"
    )
    if not confirmed and not clues:
        brief_md += "本轮未发现影响当前交通的事件线索。\n"
    events_list = [ev for ev in result.get("事件列表", []) if isinstance(ev, dict) and ev.get("title")]
    events_list.sort(key=lambda ev: ev.get("validity") != "有效期内")  # 时间明确的排前面
    for ev in events_list[:10]:
        mark = "" if ev.get("validity") == "有效期内" else "（时间待核实）"
        brief_md += f"- **[{ev.get('etype', '其他')}]** {ev['title']}（{ev.get('area', '')}）{mark}\n"
    batch_id = result.get("batch_id", f"patrol_{now.strftime('%Y%m%d%H%M%S')}")
    with db.db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO briefings (batch_id, kind, content_md, n_events) VALUES (?,?,?,?)",
            (batch_id, "event_patrol", brief_md, confirmed),
        )
    log.info("值守简报已生成: %s", batch_id)
    return {"batch_id": batch_id, "content_md": brief_md, "new_events": confirmed,
            "valid_events": confirmed, "clue_events": clues,
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S")}


async def _patrol_job() -> None:
    await run_patrol()


def start() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")

    interval = "分时"
    _scheduler.add_job(_collect_job,CronTrigger(minute="*/5",timezone="Asia/Shanghai"),
                       id="collector",max_instances=1,coalesce=True,misfire_grace_time=45)
    if config.get("patrol.enabled", True):
        for i, hhmm in enumerate(config.get("patrol.times", ["07:30", "17:00"])):
            hh, mm = hhmm.split(":")
            _scheduler.add_job(
                _patrol_job, CronTrigger(day_of_week="mon-fri", hour=int(hh), minute=int(mm)),
                id=f"patrol_{i}", max_instances=1, coalesce=True, misfire_grace_time=300,
            )

    _scheduler.start()
    log.info("调度器已启动：采集模式 %s，巡检 %s", interval, config.get("patrol.times"))


def stop() -> None:
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        globals()["_scheduler"] = None
