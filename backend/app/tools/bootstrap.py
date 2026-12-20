"""工具统一注册入口：import 本模块即完成全部工具注册。"""
from __future__ import annotations

from . import (amap_traffic, events, local_history, rag, registry, report_export, sim_eval,
               web_search)


def register_all() -> None:
    from . import alerts
    registry._REGISTRY.clear()
    alerts.register_all()
    amap_traffic.register_all()
    local_history.register_all()
    web_search.register_all()
    events.register_all()
    rag.register_all()
    sim_eval.register_all()
    report_export.register_all()
