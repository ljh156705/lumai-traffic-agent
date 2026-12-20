"""SQLite 数据层。

全系统统一一个库文件 ``data/traffic_agent.db``，WAL 模式。表结构一次建齐：
会话/消息、分层记忆、知识库分块、交通事件、流量时序、工作流任务与节点、值守简报。
访问统一走 ``get_conn()``（row_factory=Row），写并发靠 SQLite WAL + 短事务。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

DB_PATH = config.DATA_DIR / "traffic_agent.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id          TEXT PRIMARY KEY,
  title       TEXT NOT NULL DEFAULT '新会话',
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
  updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS messages (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  TEXT NOT NULL REFERENCES sessions(id),
  role        TEXT NOT NULL,            -- user / assistant / tool / system
  content     TEXT,
  tool_calls  TEXT,                     -- JSON（assistant 的工具调用请求）
  tool_call_id TEXT,
  name        TEXT,
  meta        TEXT,                     -- JSON（耗时/用量等）
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

-- 分层记忆：level ∈ L2情景(会话摘要) / L3语义(知识库条目) / L4沉淀(持续学习)
-- status: pending(待审核) / approved / rejected
CREATE TABLE IF NOT EXISTS memory_entries (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  level       TEXT NOT NULL,
  kind        TEXT NOT NULL DEFAULT 'fact',   -- fact / preference / event_pattern / case
  content     TEXT NOT NULL,
  source      TEXT,                     -- 会话id / 文档名 / 工具实测
  evidence    TEXT,                     -- JSON 证据链
  confidence  REAL NOT NULL DEFAULT 0.5,
  status      TEXT NOT NULL DEFAULT 'approved',
  session_id  TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
  updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 知识库文档与分块（L3 RAG）
CREATE TABLE IF NOT EXISTS kb_documents (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  title         TEXT NOT NULL,
  source_path   TEXT,
  n_chunks      INTEGER NOT NULL DEFAULT 0,
  content_hash  TEXT,                     -- 正文哈希；预置文档内容变了就重建索引
  created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS kb_chunks (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id      INTEGER NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  idx         INTEGER NOT NULL,
  content     TEXT NOT NULL,
  embedding   TEXT,                     -- JSON float 数组
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 交通事件（事件通道产出，去重后入库）
CREATE TABLE IF NOT EXISTS events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  etype       TEXT NOT NULL,            -- 施工/管制/事故/大型活动/突发事件/其他
  area        TEXT,                     -- 影响区域或道路
  title       TEXT NOT NULL,
  summary     TEXT,
  start_time  TEXT,
  end_time    TEXT,
  source_url  TEXT,
  source_name TEXT,
  published_at TEXT,
  confidence  REAL NOT NULL DEFAULT 0.5,
  dedup_key   TEXT UNIQUE,              -- 标题+区域哈希，去重
  batch_id    TEXT,                     -- 所属巡检批次/任务id
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 高德轮询入库的时序数据
CREATE TABLE IF NOT EXISTS traffic_usage (
  day TEXT, provider TEXT, service TEXT, calls INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day,provider,service)
);
CREATE TABLE IF NOT EXISTS peak_windows (
  start TEXT PRIMARY KEY, cancelled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS peak_slots (
  slot TEXT PRIMARY KEY, ts TEXT, source TEXT, status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS peak_by_ts ON peak_slots(ts);
CREATE TABLE IF NOT EXISTS traffic_series (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          TEXT NOT NULL,            -- 采集时间
  city_adcode TEXT NOT NULL,
  kind        TEXT NOT NULL,            -- city / district / road
  name        TEXT NOT NULL,            -- 全市 / 区名 / 路名+方向
  congestion_index REAL,                -- 拥堵指数（延时指数）
  speed       REAL,                     -- km/h
  extra       TEXT                      -- JSON（健康指数/ travel time 等）
);
CREATE INDEX IF NOT EXISTS idx_series_time ON traffic_series(city_adcode,ts);
CREATE INDEX IF NOT EXISTS idx_series ON traffic_series(city_adcode, kind, name, ts);

-- 长程工作流任务与节点（DAG 持久化，页面刷新可恢复）
CREATE TABLE IF NOT EXISTS tasks (
  id          TEXT PRIMARY KEY,
  session_id  TEXT,
  goal        TEXT NOT NULL,
  dag         TEXT,                     -- JSON（节点+边定义）
  status      TEXT NOT NULL DEFAULT 'running',  -- running / done / failed / cancelled
  result      TEXT,                     -- JSON 最终汇总
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS task_nodes (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     TEXT NOT NULL REFERENCES tasks(id),
  node_key    TEXT NOT NULL,            -- 节点标识（data/analysis/...）
  agent       TEXT NOT NULL,
  title       TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'pending', -- pending/running/done/failed
  input       TEXT,                     -- JSON
  output      TEXT,                     -- JSON（结论 + 产物文件引用）
  artifact    TEXT,                     -- 产物文件路径
  started_at  TEXT,
  finished_at TEXT,
  UNIQUE(task_id, node_key)
);

-- 值守简报（定时巡检产出）
CREATE TABLE IF NOT EXISTS briefings (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id    TEXT UNIQUE,
  kind        TEXT NOT NULL DEFAULT 'event_patrol',
  content_md  TEXT NOT NULL,
  n_events    INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 工作流事件流（非增量事件持久化，供刷新后回放）
CREATE TABLE IF NOT EXISTS task_events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     TEXT NOT NULL REFERENCES tasks(id),
  event       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_events ON task_events(task_id, id);
"""


def get_conn() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript(_SCHEMA)
        # 轻量迁移：老库补上新列（已有列则跳过）
        for table, col, ddl in (
            ("kb_chunks", "provider", "TEXT DEFAULT 'api'"),
            ("kb_documents", "content_hash", "TEXT"),
        ):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
