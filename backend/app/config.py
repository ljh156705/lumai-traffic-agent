"""全局配置管理。

配置落盘 ``data/config.json``，前端配置页经 API 读写；默认值与用户配置
深度合并，新增字段自动补齐。线程安全（多请求并发读写同一份配置）。
"""
from __future__ import annotations

import json
from . import vault
import sys
import threading
from pathlib import Path
from typing import Any


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))  # PyInstaller 打包后运行


# 资源根目录（只读：前端 dist、知识库预置文档、路网与区界）。打包后资源在 PyInstaller 的
# 解包目录里（onedir 为 _internal），源码运行时就是项目根 backend/ 的上两级
PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
# 数据目录（可写，随程序走）：打包后在 exe 旁边的 data/，源码运行时在项目根下的 data/
DATA_DIR = (Path(sys.executable).resolve().parent / "data") if _frozen() else PROJECT_ROOT / "data"
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULTS: dict[str, Any] = {
    "llm": {
        # OpenAI SDK 形式的 base_url（SDK 自动追加 /chat/completions）
        "base_url": "https://api.modelverse.cn/v1",
        "api_key": "",
        "model": "deepseek-v4.1-flash-1214",
        "temperature": 0.7,
        "max_tokens": 4096,
    },
    "embedding": {
        # 独立配置文档向量服务，避免把推理服务的密钥发送给其他平台。
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "api_key": "",
        "model": "embedding-3",
    },
    "amap": {"key": "", "sig_private_key": ""},
    "traffic": {
        "provider": "amap",
    },
    "anysearch": {
        "endpoint": "https://api.anysearch.com/mcp",
        "api_key": "",  # 为空时走匿名（限流更低）
    },
    "memory": {
        "cross_session_enabled": True,  # 跨会话记忆，默认打开，前端可勾选
    },
    "sim": {
        "engine": "auto",  # auto=装了 SUMO 就用微观仿真；analytic=只用解析模型
        "sumo_home": "",  # 留空则用虚拟环境里 pip 装的 eclipse-sumo
    },
    "collector": {
        "city_adcode": "110000",
        "city_name": "北京",
        "enabled": False,
        "interval_minutes": 5,  # 对齐高德官方榜刷新频率
        # 区级指数：接口慢且限流，按较低频率单独采集（入库 + 刷新大屏区级快照）
        "districts": ["东城区", "西城区", "朝阳区", "海淀区", "丰台区", "石景山区", "通州区", "昌平区"],
        "district_interval_minutes": 15,
    },
    "patrol": {
        "enabled": False,
        "times": ["07:30", "17:00"],  # 工作日早晚高峰前巡检
        "weekdays": "mon-fri",
    },
}

_lock = threading.RLock()
_cache: dict[str, Any] | None = None


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并：override 里的值覆盖 base，base 独有字段保留。"""
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is None:
            file_cfg: dict[str, Any] = {}
            if CONFIG_PATH.exists():
                file_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            file_cfg,legacy=vault.unlock(file_cfg)
            if legacy:vault.store(CONFIG_PATH,file_cfg)
            _cache = _deep_merge(DEFAULTS, file_cfg)
            _cache["traffic"] = {"provider":"amap"}
        return _cache


def save(update: dict[str, Any]) -> dict[str, Any]:
    """合并写入并持久化；返回合并后的完整配置。"""
    global _cache
    with _lock:
        current = _cache if _cache is not None else load()
        merged = _deep_merge(current, update)
        merged["traffic"] = {"provider":"amap"}
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        vault.store(CONFIG_PATH,merged)
        _cache = merged
        return merged


def get(key_path: str, default: Any = None) -> Any:
    """按点路径取值，如 get("llm.api_key")。"""
    node: Any = load()
    for part in key_path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def effective_embedding() -> dict[str, str]:
    """返回独立的文档向量服务配置。"""
    cfg = load()
    emb = dict(cfg["embedding"])
    return emb
