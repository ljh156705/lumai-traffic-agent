"""核心模块单元测试（全部离线，不访问外部接口）。

运行：在 backend/ 目录下 ``python -m pytest -q``
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config  # noqa: E402
from app.agents.base import parse_json_block  # noqa: E402
from app.tools import local_history, rag, sim_eval  # noqa: E402
from app.tools.web_search import _cli_command  # noqa: E402


@pytest.fixture(autouse=True)
def _analytic_engine_unless_slow(request, monkeypatch):
    """默认只测解析模型：装了 SUMO 的机器上，真实仿真留给标记 slow 的用例。"""
    if "slow" in request.keywords:
        return
    real_get = config.get

    def get(key, default=None):
        return "analytic" if key == "sim.engine" else real_get(key, default)

    monkeypatch.setattr(sim_eval.config, "get", get)


# ---------- 配置 ----------

def test_deep_merge_keeps_existing_and_overrides():
    base = {"llm": {"model": "a", "max_tokens": 1}, "amap": {"key": "k"}}
    out = config._deep_merge(base, {"llm": {"model": "b"}, "new": 1})
    assert out["llm"] == {"model": "b", "max_tokens": 1}
    assert out["amap"] == {"key": "k"}
    assert out["new"] == 1


# ---------- 仿真评估（解析模型） ----------

def _run(cap: list[float]) -> dict:
    schemes = [{"name": f"s{i}", "measures": [{"type": "x", "capacity_gain_pct": c}]} for i, c in enumerate(cap)]
    return asyncio.run(sim_eval.run_corridor_simulation({
        "corridor": {"name": "测试走廊", "length_km": 5, "observed_speed_kmh": 15},
        "schemes": schemes,
    }))


def test_sim_improvement_is_monotonic_in_capacity_gain():
    rows = _run([0, 10, 25])["方案评估"]
    times = [r["行程时间min"] for r in rows]
    assert times[0] > times[1] > times[2]
    assert rows[0]["行程时间改善%"] == 0


def test_sim_marks_engine_and_bottleneck():
    out = _run([20])
    assert out["engine"] in ("analytic_bpr", "sumo")
    assert out["现状"]["行程时间min"] > 5.0  # 5 km 自由流(60km/h)需 5 分钟，拥堵时更长
    assert set(out["方案评估"][0]) >= {"行程时间min", "平均车速km/h", "延误min/车", "拥堵指数(行程时间比)"}


def test_sim_saturation_is_inverse_of_travel_time():
    """已知饱和度 → 行程时间 → 反推的观测车速 → 应回到同一饱和度（不饱和与过饱和两段都要成立）。"""
    length_km, free_flow, peak_min = 5.0, 60.0, 60.0
    t0_min = length_km / free_flow * 60.0
    for x in (0.5, 0.8, 1.0, 1.4, 2.2):
        t_min = sim_eval._travel_time(x, t0_min, peak_min)
        observed_kmh = length_km / (t_min / 60.0)
        assert math.isclose(sim_eval._saturation(observed_kmh, t0_min, length_km, peak_min), x, abs_tol=0.01)


def test_sim_baseline_reproduces_observed_speed():
    """严重拥堵路段的「现状」必须等于实测车速。

    回归：旧版把饱和度截断在 1.5，实测 7.73 km/h 的路段现状被算成 34.1 km/h，校准形同虚设。
    """
    out = asyncio.run(sim_eval.run_corridor_simulation({
        "corridor": {"name": "东三环北路", "length_km": 5, "observed_speed_kmh": 7.73},
        "schemes": [{"name": "s", "measures": [{"type": "x", "capacity_gain_pct": 20}]}],
    }))
    assert out["现状"]["平均车速km/h"] == 7.7  # 保留一位小数的实测值
    assert out["现状"]["饱和度(v/c)"] > 1.5
    assert out["现状"]["主导机制"] == "过饱和排队"
    assert out["方案评估"][0]["行程时间改善%"] > 0


def test_sim_oversaturated_delay_follows_queueing():
    """v/c=1.5、高峰 60 分钟：车均延误 ≈ 60×0.5/2 = 15 分钟，远大于 BPR 给出的不足 4 分钟。"""
    delay = sim_eval._travel_time(1.5, 5.0, 60.0) - 5.0
    assert math.isclose(delay, 15.0, abs_tol=0.01)
    assert sim_eval._travel_time(0.8, 5.0, 60.0) == pytest.approx(5.0 * (1 + 0.15 * 0.8 ** 4))


@pytest.mark.slow
@pytest.mark.skipif(not sim_eval.sumo_available(), reason="未安装 SUMO")
def test_sumo_calibrates_to_observed_speed(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    monkeypatch.setattr(config,"get",lambda key,default=None: "sumo" if key=="sim.engine" else default)
    """真实 SUMO 仿真（约半分钟）：现状车速应对上实测，方案应有改善，并附解析模型对照。"""
    out = asyncio.run(sim_eval.run_corridor_simulation({
        "corridor": {"name": "测试走廊", "observed_speed_kmh": 30},
        "schemes": [{"name": "s", "measures": [{"type": "信号配时优化", "capacity_gain_pct": 10}]}],
    }))
    assert out["engine"] == "sumo"
    replay = json.loads((tmp_path/"replays"/(out["replay_id"]+".json")).read_text("utf8"))
    assert len(replay["scenarios"])==2
    assert len(replay["scenarios"][0]["frames"])==120
    assert replay["scenarios"][1]["travel"]==out["方案评估"][0]["平均行程时间min"]
    assert abs(out["标定"]["仿真现状车速km/h"] - 30) <= 2.0
    assert out["方案评估"][0]["行程时间改善%"] > 0
    assert "解析模型对照" in out and abs(out["解析模型对照"]["现状"]["平均车速km/h"] - 30) <= 0.1


def test_sim_rejects_missing_input():
    with pytest.raises(ValueError):
        asyncio.run(sim_eval.run_corridor_simulation({"corridor": {"name": "x"}, "schemes": []}))


# ---------- 知识库 ----------

def test_split_text_chunks_with_overlap():
    text = "第一句话。第二句话。第三句话。" * 40
    chunks = rag.split_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= rag.CHUNK_SIZE for c in chunks)
    assert "".join(c[:10] for c in chunks)  # 每块非空


def test_local_embed_is_deterministic_and_ranked():
    q, near, far = "潮汐车道适用条件", "潮汐车道的适用场景与条件", "信号配时优化的预期效果"
    vq, vn, vf = (rag.local_embed([t])[0] for t in (q, near, far))

    def cos(a, b):
        return sum(x * y for x, y in zip(a, b))

    assert rag.local_embed([q])[0] == vq
    assert math.isclose(math.sqrt(sum(x * x for x in vq)), 1.0, abs_tol=1e-4)
    assert cos(vq, vn) > cos(vq, vf)


def test_bm25_ranks_the_chunk_that_answers_the_question():
    """纯哈希向量会被常见字带偏；BM25 能把真正回答问题的片段排到第一。"""
    docs = [
        "全市路况指数是 24 条主干道整体状态的算术平均，主干道状态值越高越拥堵",
        "## 四、公交优先 - 常用手段：公交专用道、公交信号优先（TSP）、大站快车",
        "拥堵路段严重度只统计拥堵路段，衡量的是堵的地方有多堵",
    ]
    scores = rag.bm25_scores("公交优先包括哪些具体做法", docs)
    assert int(scores.argmax()) == 1
    assert rag.lexical_tokens("潮汐车道 TSP") == ["潮汐", "汐车", "车道", "tsp"]


# ---------- 坐标转换 ----------

def test_parse_json_block_variants():
    obj = {"a": 1, "b": {"c": "含 {花括号} 的字符串", "d": [1, {"e": 2}]}}
    text = "说明文字\n```json\n" + str(obj).replace("'", '"') + "\n```"
    assert parse_json_block(text) == obj
    assert parse_json_block("没有 JSON") is None
    assert parse_json_block('{"x": 1} 后面还有 {"y": 2}') == {"x": 1}


def test_parse_json_block_repairs_truncated_output():
    """输出在第三个方案的字符串中间被截断：应丢掉不完整的第三个，保留前两个。"""
    whole = (
        '{"schemes":[{"name":"a","measures":[{"type":"x"}]},'
        '{"name":"b","measures":[{"type":"y"}]},'
        '{"name":"c","measures":[{"type":"z","basis":"被截断'
    )
    parsed = parse_json_block(whole)
    assert [s["name"] for s in parsed["schemes"]] == ["a", "b"]


def test_json_output_validation():
    from app.agents.domain import PlanAgent, ReviewAgent

    plan_ok = {"schemes": [{"name": "a", "measures": [{"type": "x"}]}] * 3}
    assert PlanAgent().validate(plan_ok) is None
    assert "schemes" in PlanAgent().validate({"schemes": [{"name": "only one", "measures": [{}]}]})
    assert "measures" in PlanAgent().validate({"schemes": [{"name": "a", "measures": []}] * 3})
    review = {"comparison": [{"scheme": "a"}], "recommended": "a"}
    assert ReviewAgent().validate(review) is None
    assert ReviewAgent().validate({"error": "上游未提供可评估的方案"})
    assert ReviewAgent().validate({"comparison": [], "recommended": "a"})


def test_sim_requires_observed_speed():
    """不给实测车速就不评估：避免用默认值算出看似合理的结果。"""
    with pytest.raises(ValueError):
        asyncio.run(sim_eval.run_corridor_simulation({
            "corridor": {"name": "x", "length_km": 5},
            "schemes": [{"name": "s", "measures": [{"type": "t", "capacity_gain_pct": 10}]}],
        }))


def test_events_parse_json_array_tolerates_fence():
    from app.tools.events import _parse_json_array
    assert _parse_json_array('```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert _parse_json_array("[]") == []
    with pytest.raises(ValueError, match="未返回事件数组"):
        _parse_json_array("不是 JSON")


# ---------- 记忆审核 ----------
def test_audit_verdicts_align_with_candidates():
    """审核结论按序号对回候选：模型从 1 起编号时整体减一，从 0 起则原样，缺结论的候选不乱配。

    回归：旧实现直接拿 0 起的候选序号去匹配模型给的 1 起序号，结论整体错位一格。
    """
    from app.memory.consolidation import _verdict_map

    one_based = [{"index": 1, "approve": True, "reason": "a"}, {"index": 2, "approve": False, "reason": "b"}]
    mapped = _verdict_map(one_based, 2)
    assert mapped[0]["reason"] == "a" and mapped[1]["approve"] is False
    zero_based = [{"index": 0, "approve": False, "reason": "x"}, {"index": 1, "approve": True, "reason": "y"}]
    assert _verdict_map(zero_based, 2)[0]["approve"] is False
    assert set(_verdict_map([{"index": 5, "approve": True}], 3)) == {5}  # 序号超出范围：不整体平移
    assert _verdict_map([], 2) == {} and _verdict_map(["垃圾"], 2) == {}


# ---------- 子智能体 ----------
def test_report_agent_exports_when_model_did_not(monkeypatch):
    """报告输出被截断后走恢复轮时，模型常把报告当正文写出来却不调导出工具：框架要兜底导出。

    回归：消融实验里有一次任务报告全文都在，却没有生成 Word。
    """
    from app.agents import base
    from app.agents.domain import ReportAgent

    calls, events = [], []

    async def fake_execute(name, args):
        calls.append((name, args))
        return {"ok": True, "data": {"files": [{"name": "a.docx"}]}}

    async def emit(kind, payload):
        events.append(kind)

    monkeypatch.setattr(base.registry, "execute", fake_execute)
    agent = ReportAgent()
    asyncio.run(agent._auto_export("目标（任务标识：abc123def456）", "# 标题\n" + "正文" * 80, emit, frozenset()))
    assert calls[0][0] == "export_report"
    assert calls[0][1]["title"] == "标题" and calls[0][1]["task_id"] == "abc123def456"
    assert "report" in events
    # 已经导出过、正文太短、导出工具被禁用：都不重复导出
    for exported, text, disabled in ((True, "正文" * 80, frozenset()), (False, "太短", frozenset()),
                                     (False, "正文" * 80, frozenset({"export_report"}))):
        calls.clear()
        agent._exported = exported
        asyncio.run(agent._auto_export("g", text, emit, disabled))
        assert calls == []


# ---------- 本地历史 ----------

def test_history_summary_empty_db(tmp_path, monkeypatch):
    from app import db as db_mod

    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "t.db")
    db_mod.init_db()
    out = asyncio.run(local_history.history_summary({"days": 7}))
    assert out["样本数"] == 0 and "各时段拥堵里程占比均值%" not in out


def test_history_summary_buckets_by_hour(tmp_path, monkeypatch):
    monkeypatch.setattr(config,"_cache",{**config.DEFAULTS,"traffic":{"provider":"amap"}})
    import json

    from app import db as db_mod

    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "t.db")
    db_mod.init_db()
    with db_mod.db() as conn:
        for ts, pct in (("2026-12-17 08:05:00", [50, 20, 20, 10]), ("2026-12-17 08:20:00", [40, 20, 30, 10]),
                        ("2026-12-17 14:05:00", [80, 10, 10, 0])):
            conn.execute(
                "INSERT INTO traffic_series (ts, city_adcode, kind, name, extra) VALUES (?,?,?,?,?)",
                (ts, "110000", "city", "全市", json.dumps({"provider":"amap","mileage_pct": pct})),
            )
    out = asyncio.run(local_history.history_summary({"days": 7}))
    assert out["样本数"] == 3
    assert out["各时段拥堵里程占比均值%"]["08时"] == 55.0
    assert out["各时段拥堵里程占比均值%"]["14时"] == 20.0


_WEIGHTS = {"路1": {"甲区": 1.0}, "路2": {"甲区": 0.5, "乙区": 0.5}}


def test_district_index_is_length_weighted_mean_of_trunk_status():
    """区级指数 = 区内主干道状态按里程加权：甲区 = (2×1 + 4×0.5)/1.5 ≈ 2.67，乙区只有路2 的一半 = 4。"""
    from app.tools import district_index

    out = district_index.district_indexes({"路1": 2.0, "路2": 4.0}, _WEIGHTS)
    assert out["甲区"]["index"] == 2.67 and out["甲区"]["roads"] == ["路1", "路2"]
    assert out["乙区"]["index"] == 4.0
    # 区内主干道里程不足 0.25 条路的不出指数；没采到的路不参与（自动归一）
    assert "乙区" not in district_index.district_indexes({"路1": 2.0, "路2": None}, {"路1": _WEIGHTS["路1"], "路2": {"乙区": 0.1, "丙区": 0.9}})
    assert district_index.district_indexes({"路2": 4.0}, _WEIGHTS)["甲区"]["index"] == 4.0


def test_district_geometry_helpers():
    from app.tools import district_index as di

    ring = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]
    assert di._in_ring(5, 5, ring) and not di._in_ring(15, 5, ring)
    pts = di.sample_along([(116.30, 39.90), (116.40, 39.90)], step_m=1000.0)  # 约 8.5 公里
    assert 7 <= len(pts) <= 9
    lng, lat = di.wgs84_to_gcj02(116.4, 39.9)
    assert 0.003 < lng - 116.4 < 0.009 and 0.001 < lat - 39.9 < 0.004


def test_district_history_is_stored_and_kept_apart_from_city(tmp_path, monkeypatch):
    """区级历史与全市历史各成口径：全市历史不能冒充某个区的历史；缺区名要报错。"""
    from app import db as db_mod
    from app.tools import district_index

    monkeypatch.setattr(config,"_cache",{**config.DEFAULTS,"traffic":{"provider":"amap"}})
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(district_index, "road_district_weights", lambda: _WEIGHTS)
    db_mod.init_db()
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")  # latest() 只认 15 分钟内的快照
    assert district_index.store(ts, {"路1": 2.0, "路2": 4.0}) == 2
    with db_mod.db() as conn:  # 一条全市历史
        conn.execute(
            "INSERT INTO traffic_series (ts, city_adcode, kind, name, congestion_index, extra) VALUES (?,?,?,?,?,?)",
            (ts, "110000", "city", "全市", 2.1, "{}"),
        )
        conn.execute("UPDATE traffic_series SET extra=json_set(extra,'$.provider','amap')")
    district = asyncio.run(local_history.history_summary({"kind": "district", "name": "甲区"}))
    assert district["范围"] == "甲区" and district["甲区分段等级均值"] == 2.67
    assert district["甲区分段等级各时段均值"][ts[11:13] + "时"] == 2.67
    city = asyncio.run(local_history.history_summary({}))
    assert city["范围"] == "高德中心城区样本" and city["高德中心城区样本分段等级均值"] == 2.1
    assert "error" in asyncio.run(local_history.history_summary({"kind": "district"}))
    assert "说明" in asyncio.run(local_history.history_summary({"kind": "district", "name": "不存在的区"}))
    series = asyncio.run(local_history.query_history({"kind": "district", "name": "甲"}))
    assert list(series["序列"]) == ["甲区"] and series["序列"]["甲区"][0]["主干道拥堵指数"] == 2.67
    snap = district_index.latest()
    assert snap["甲区"]["index"] == 2.67 and snap["甲区"]["roads"] == ["路1", "路2"]
    # 补算：再放一轮只有主干道的快照，应补出该时刻的区级指数；已有的时刻不重复写
    with db_mod.db() as conn:
        conn.execute(
            "INSERT INTO traffic_series (ts, city_adcode, kind, name, congestion_index, extra) VALUES (?,?,?,?,?,?)",
            ((datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"), "110000", "road", "路2", 3.0, "{}"),
        )
    assert district_index.backfill() == 2 and district_index.backfill() == 0


# ---------- anysearch 本地 CLI 模式 ----------

def test_cli_command_normalizes_string_queries():
    cmd, out_file = _cli_command("batch_search", {"queries": ["甲", "乙"]})
    assert "--queries" in cmd
    assert '"query"' in cmd[cmd.index("--queries") + 1]  # 字符串已包装成对象
    assert out_file.suffix == ".md"


# ---------- 事件情报 ----------

def test_event_validity_flags_stale_news_without_end_time():
    """搜索引擎返回的多是旧闻：有开始时间、没有结束时间的事件，过了该类型的时效就不算当前线索。

    回归：12 月的早高峰巡检简报里出现了 7 月的防汛应急响应。
    """
    from app.tools.events import event_validity

    now = datetime(2026, 12, 18, 7, 30)

    def ago(days: int) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")

    assert event_validity({"etype": "施工", "start_time": "2026-06-01", "end_time": "2027-05-31"}, now) == "有效期内"
    assert event_validity({"etype": "管制", "start_time": "2026-08-11", "end_time": "2026-08-13 24:00"}, now) == "已过期"
    assert event_validity({"etype": "大型活动", "start_time": "2027-01-05"}, now) == "未开始"
    assert event_validity({"etype": "事故", "start_time": ago(3)}, now) == "疑似过期"
    assert event_validity({"etype": "事故", "start_time": ago(1)}, now) == "时间待核实"
    assert event_validity({"etype": "施工", "start_time": ago(100)}, now) == "时间待核实"
    assert event_validity({"etype": "施工", "start_time": ago(200)}, now) == "疑似过期"
    assert event_validity({"etype": "突发事件", "published_at": "2025-07-29"}, now) == "疑似过期"
    assert event_validity({"title": "没有日期的线索"}, now) == "时间待核实"


def test_collect_skips_stale_and_reports_breakdown(tmp_path, monkeypatch):
    from app import db as db_mod
    from app.tools import events as evt

    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "t.db")
    db_mod.init_db()

    async def fake_batch(args):
        return {"结果": ""}

    captured = {}

    async def fake_chat(messages, **kwargs):
        captured["prompt"] = messages[0]["content"]
        return {"content": json.dumps([
            {"etype": "突发事件", "area": "北京全市", "title": "防汛一级应急响应",
             "start_time": "2025-07-28 20:00", "published_at": "2025-07-29"},
            {"etype": "事故", "area": "北三环", "title": "今晨多车事故", "published_at": None, "confidence": 0.7},
            {"etype": "施工", "area": "广安门内大街", "title": "占道施工", "start_time": "2026-06-01",
             "end_time": "2027-05-25", "published_at": "2026年5月", "confidence": 0.9},
        ])}

    monkeypatch.setattr(evt.web_search, "batch_search", fake_batch)
    monkeypatch.setattr(evt.llm, "chat_once", fake_chat)
    out = asyncio.run(evt.collect_events())
    assert (out["排除旧闻"], out["其中有效期内"], out["其中时间待核实"], out["新增事件"]) == (1, 1, 1, 2)
    assert "published_at" in captured["prompt"] and "不要用今天的日期" in captured["prompt"]
    with db_mod.db() as conn:
        rows = conn.execute("SELECT title, published_at FROM events ORDER BY id").fetchall()
    assert [(r["title"], r["published_at"]) for r in rows] == [("今晨多车事故", None), ("占道施工", None)]


def test_patrol_briefing_separates_confirmed_from_clues(tmp_path, monkeypatch):
    from app import db as db_mod
    from app import scheduler

    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "t.db")
    db_mod.init_db()

    async def fake_collect(area=""):
        return {"batch_id": "evt_t1", "其中有效期内": 1, "其中时间待核实": 2, "排除旧闻": 4, "重复跳过": 1,
                "事件列表": [{"etype": "事故", "title": "待核实线索", "area": "甲路", "validity": "时间待核实"},
                             {"etype": "施工", "title": "在施工程", "area": "乙街", "validity": "有效期内"}]}

    monkeypatch.setattr(scheduler.events, "collect_events", fake_collect)
    text = asyncio.run(scheduler.run_patrol())["content_md"]
    assert "当前有效事件：**1** 条" in text and "排除的旧闻或已结束事件：4 条" in text
    assert text.index("在施工程") < text.index("待核实线索") and "待核实线索（甲路）（时间待核实）" in text
