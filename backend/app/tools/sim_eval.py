"""走廊仿真评估工具：对治理方案做 before/after 对比。

- 装了 SUMO 时走微观仿真（见 sumo_sim：一条主干道走廊，按实测车速标定，方案映射成信号/车道参数），
  并附解析模型结果作对照；
- 没装 SUMO（或配置 sim.engine = analytic）时只用解析模型，输出里的 ``engine`` 字段如实标注。

解析模型（宏观、透明），行程时间 = 自由流时间 + max(两种延误)：
  1) 不饱和段用 BPR 路阻函数：t = t0 · (1 + 0.15 · x^4)，x 为饱和度（v/c）；
  2) 过饱和段（x > 1）BPR 已不适用，按确定性排队：高峰时长 T 内队列以 c·(x−1) 线性增长，
     车均延误 ≈ T · (x − 1) / 2（T 默认 60 分钟，可由 corridor.peak_duration_min 给出）。
  两者取大：x 略高于 1 时 BPR 略大，继续沿用；更拥堵时排队延误占主导。
  评估步骤：
  a) 由实测车速反解现状饱和度 x0（行程时间关于 x 单调，二分求解）——保证「现状」与实测车速一致；
  b) 措施作用：x' = x0 · (1 − demand_shift) / (1 + capacity_gain)；
  c) 由 x' 回算行程时间、车速、延误、拥堵指数。
它给出的是量级估计，用于方案间横向比较，不能替代实测或微观仿真。
"""
from __future__ import annotations

from .. import config

DEFAULT_FREE_FLOW = 60.0  # km/h，城市主干道自由流参考值
DEFAULT_PEAK_MIN = 60.0  # 过饱和排队的峰值时长（分钟）
ALPHA, BETA = 0.15, 4.0
X_MIN, X_MAX = 0.05, 10.0


def _bpr_delay(x: float, t0_min: float) -> float:
    return t0_min * ALPHA * x ** BETA


def _queue_delay(x: float, peak_min: float) -> float:
    return 0.5 * peak_min * max(x - 1.0, 0.0)


def _travel_time(x: float, t0_min: float, peak_min: float) -> float:
    return t0_min + max(_bpr_delay(x, t0_min), _queue_delay(x, peak_min))


def _saturation(observed_kmh: float, t0_min: float, length_km: float, peak_min: float) -> float:
    """由观测车速反推饱和度。"""
    target_min = length_km / max(observed_kmh, 0.5) * 60.0  # 实测行程时间
    if _travel_time(X_MAX, t0_min, peak_min) <= target_min:
        return X_MAX
    lo, hi = X_MIN, X_MAX
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if _travel_time(mid, t0_min, peak_min) < target_min:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _metrics(x: float, length_km: float, free_flow_kmh: float, peak_min: float) -> dict:
    t0 = length_km / free_flow_kmh * 60.0
    t = _travel_time(x, t0, peak_min)
    queued = _queue_delay(x, peak_min) > _bpr_delay(x, t0)
    return {
        "饱和度(v/c)": round(x, 3),
        "行程时间min": round(t, 1),
        "平均车速km/h": round(length_km / (t / 60.0), 1),
        "延误min/车": round(t - t0, 1),
        "拥堵指数(行程时间比)": round(t / t0, 2),
        "主导机制": "过饱和排队" if queued else "BPR路阻",
    }


def sumo_available() -> bool:
    from . import sumo_sim

    return sumo_sim.sumo_home() is not None


async def run_corridor_simulation(args: dict) -> dict:
    """走廊 before/after 评估。args:
      corridor: {name, length_km, observed_speed_kmh, free_flow_speed_kmh?, peak_duration_min?, lanes?}
      schemes:  [{name, measures: [{type, capacity_gain_pct?, demand_shift_pct?}]}]

    装了 SUMO（且配置 sim.engine 不是 analytic）时以微观仿真为主、解析模型作对照；
    SUMO 运行失败则回退解析模型，并在结果里写明原因。
    """
    corridor = args.get("corridor") or {}
    schemes = args.get("schemes") or []
    if not corridor.get("name") or not schemes:
        raise ValueError("需要 corridor（含 name）与至少一个 scheme")
    if corridor.get("observed_speed_kmh") is None:
        # 不给默认值：车速必须来自实测，否则评估结果没有校准依据
        raise ValueError("缺少实测车速 observed_speed_kmh：请传入上游节点给出的该道路当前车速")

    observed = float(corridor["observed_speed_kmh"])
    free_flow = float(corridor.get("free_flow_speed_kmh") or DEFAULT_FREE_FLOW)
    if not 0 < observed <= free_flow <= 150:
        raise ValueError("车速应满足 0 < 实测速度 ≤ 自由流速度 ≤ 150 km/h")
    for scheme in schemes:
        for m in scheme.get("measures") or []:
            for key in ("capacity_gain_pct", "demand_shift_pct"):
                if not 0 <= float(m.get(key) or 0) <= 100:
                    raise ValueError(f"{key} 应在0到100之间")
    analytic = _analytic(corridor, schemes)
    if config.get("sim.engine", "auto") == "analytic":
        return analytic
    from . import sumo_sim

    if sumo_sim.sumo_home() is None:
        analytic["口径说明"] += "（未安装 SUMO：pip install eclipse-sumo 后可用微观仿真）"
        return analytic
    try:
        sim = await sumo_sim.evaluate(corridor, schemes)
    except Exception as exc:  # 仿真环境问题不应让整个工作流失败：回退并留痕
        analytic["SUMO回退原因"] = str(exc)[:300]
        return analytic
    return {
        **sim,
        "解析模型对照": {
            "口径说明": analytic["口径说明"],
            "现状": analytic["现状"],
            "方案评估": [{k: r[k] for k in ("方案", "行程时间min", "平均车速km/h", "延误min/车", "行程时间改善%")}
                     for r in analytic["方案评估"]],
        },
    }


def _analytic(corridor: dict, schemes: list[dict]) -> dict:
    length_km = max(float(corridor.get("length_km") or 5.0), 0.5)
    free_flow = float(corridor.get("free_flow_speed_kmh") or DEFAULT_FREE_FLOW)
    peak_min = max(float(corridor.get("peak_duration_min") or DEFAULT_PEAK_MIN), 10.0)
    observed = min(float(corridor["observed_speed_kmh"]), free_flow)

    x0 = _saturation(observed, length_km / free_flow * 60.0, length_km, peak_min)
    base = _metrics(x0, length_km, free_flow, peak_min)
    rows = []
    for scheme in schemes:
        cap_gain = sum(float(m.get("capacity_gain_pct") or 0) for m in scheme.get("measures") or []) / 100.0
        dem_shift = sum(float(m.get("demand_shift_pct") or 0) for m in scheme.get("measures") or []) / 100.0
        cap_gain, dem_shift = min(cap_gain, 0.6), min(dem_shift, 0.4)
        x1 = min(x0 * (1.0 - dem_shift) / (1.0 + cap_gain), X_MAX)
        after = _metrics(x1, length_km, free_flow, peak_min)
        rows.append({
            "方案": scheme.get("name"),
            "措施": [m.get("type") for m in scheme.get("measures") or []],
            "通行能力提升%": round(cap_gain * 100, 1),
            "需求转移%": round(dem_shift * 100, 1),
            **after,
            "行程时间改善%": round((base["行程时间min"] - after["行程时间min"]) / base["行程时间min"] * 100, 1),
        })
    return {
        "engine": "analytic_bpr",
        "口径说明": "情景推演，能力提升与需求转移是输入假设，非实测治理效果。解析模型仅供横向比较。"
                    "不饱和段用 BPR 路阻函数，过饱和段按确定性排队（车均延误≈峰值时长×(v/c−1)/2）。"
                    "过饱和路段对通行能力变化很敏感：v/c 降到 1 以下后排队不再累积，改善幅度会出现跳变",
        "走廊": {"name": corridor["name"], "length_km": length_km,
                 "observed_speed_kmh": observed, "free_flow_speed_kmh": free_flow,
                 "peak_duration_min": peak_min, "lanes": corridor.get("lanes")},
        "现状": base,
        "方案评估": rows,
    }


def register_all() -> None:
    from .registry import register

    register("run_corridor_simulation", {
        "name": "run_corridor_simulation",
        "description": "对一条拥堵走廊评估治理方案的前后效果（行程时间/车速/延误，装了 SUMO 时为微观仿真"
                       "并附解析模型对照）。一次调用传入全部方案，返回现状标定与各方案的对比",
        "parameters": {"type": "object", "properties": {
            "corridor": {"type": "object", "properties": {
                "name": {"type": "string", "description": "走廊/道路名"},
                "length_km": {"type": "number", "description": "走廊长度公里，未知按5"},
                "lanes": {"type": "integer"},
                "observed_speed_kmh": {"type": "number", "description": "该道路当前实测平均车速（必填，取自上游节点）"},
                "free_flow_speed_kmh": {"type": "number", "description": "自由流车速，默认60"},
                "peak_duration_min": {"type": "number", "description": "该路段高峰持续时长（分钟），未知按60"},
            }, "required": ["name", "observed_speed_kmh"]},
            "schemes": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"},
                "measures": {"type": "array", "items": {"type": "object", "properties": {
                    "type": {"type": "string", "description": "措施类型，如 信号配时优化"},
                    "capacity_gain_pct": {"type": "number", "description": "通行能力提升百分比"},
                    "demand_shift_pct": {"type": "number", "description": "交通需求转移百分比"},
                }}},
            }, "required": ["name", "measures"]}},
        }, "required": ["corridor", "schemes"]},
    }, run_corridor_simulation)
