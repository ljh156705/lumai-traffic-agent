"""六个领域子 Agent：数据采集 → 拥堵分析 → 归因分析 → 方案生成 → 方案评审 → 报告生成。"""
from __future__ import annotations

import json

from .base import SubAgent
from .evidence import target_roads, select_observation, comparison, results_table
from ..tools import registry

_COMMON = (
    "你是「城市交通智脑」多智能体工作流中的成员。规则：结论先行；"
    "数字只来自工具返回或上游节点，并注明来源；拿不到的数据如实说明，不得编造。\n"
    "历史数据分口径：全市（kind=city）、区县（kind=district，需给区名）、道路（kind=road）。"
    "判断某个区/某条路当前是常态还是异常，只能拿它自己同口径的历史来比；"
    "该口径没有历史样本时如实写「历史不足，无法判断」，不得用全市历史代替。\n"
    "高德仅统计北京中心城区5个约5公里半径采样区内的有向分段。样本指数为有效分段等级均值，1畅通、2缓行、3拥堵，区级按分段中点归属，同名道路按最堵分段展示。不能推断全市或未覆盖区域。仅引用高德路况。"
)

_HISTORY_RULE = (
    "注意：本地历史刚开始积累时跨度很短（可能不足一天），同期有效天数不足三天时不得判断常态或异常，"
    "并写明有效历史跨度。"
)


class DataAgent(SubAgent):
    key, title = "data", "证据检索"
    system = _COMMON + "你负责按用户目标选择必要的证据。"
    instruction = (
        "先判断需要历史、现况还是对比。复盘用 query_local_history、history_summary，"
        "按目标时段和道路筛选。需要仿真时查询 kind=road 的实测速度，保留道路名与时间。"
        "仅需现况时按目标范围选择 get_road_traffic、get_district_traffic 或 get_city_traffic，避免重复。"
        "必要时查事件库。摘要须标注来源、时刻、覆盖和缺测，不足以判断异常时说明限制。"
    )
    tools = ["scan_congestion", "get_city_traffic", "get_road_traffic", "get_district_traffic",
             "query_local_history", "history_summary", "query_events"]
    inputs = []


    def check_evidence(self, content):
        if not self.successes.keys() & {"get_city_traffic","get_district_traffic","get_road_traffic","query_local_history","history_summary","scan_congestion"}:
            return "缺少路况证据。按任务时间和范围选择必要的路况或本地历史工具。"


class AnalysisAgent(SubAgent):
    key, title = "analysis", "拥堵分析"
    system = _COMMON + "你是拥堵分析智能体，负责从数据中筛出重点拥堵区域与道路。"
    instruction = (
        "基于数据节点的结果（不足时可补充调用工具），筛选重点拥堵区域与道路：给出 TOP 榜"
        "（按拥堵程度排序，每项含拥堵指数、车速、拥堵路段数及数据依据），并指出拥堵的空间分布特征。"
        + _HISTORY_RULE +
        "单独用一行写明「最拥堵道路实测车速：{道路名} = {数值} km/h」，数值取数据节点或工具返回的"
        "目标时段该道路实测车速；确实没有车速数据时写「最拥堵道路实测车速：无数据」，不得估算。"
        "这一行是下游仿真评估的走廊：道路要从 TOP 榜里的主干道/快速路中选，车速取该道路主干段的实测值；"
        "匝道、辅路、路口转向段的极低车速（如低于 5 km/h）往往是个别车辆停滞或转向的瞬时读数，"
        "不要把它们当作评估走廊，除非榜上确实没有别的道路，并在报告里标注存疑。"
    )
    tools = ["get_district_traffic", "get_road_traffic", "history_summary", "query_local_history"]
    inputs = ["data"]


    def check_evidence(self, content):
        rows = self.outputs.get("_observations", [])
        if self.history_only and not rows:
            return "目标时段缺少可用于仿真的实测车速，请查该道路的本地历史。仍缺测时无法进行仿真。"
        targets=target_roads(self.goal)
        if not select_observation(content, rows,targets):
            if targets:
                return "请核对目标道路的实测车速，仅允许使用"+"、".join(targets)+"。不可用其他道路替代。按「最拥堵道路实测车速：道路名 = 数值 km/h」输出。"+json.dumps([r for r in rows if any(t in r["name"] for t in targets)][:8],ensure_ascii=False)
            return ("未匹配实测车速。请补查目标道路或从本次工具记录中选择目标范围内的主干段，"
                    "严格按「最拥堵道路实测车速：道路名 = 数值 km/h」输出，不要改写路名。"
                    + json.dumps(rows[-20:], ensure_ascii=False))


class AttributionAgent(SubAgent):
    key, title = "attribution", "归因分析"
    system = _COMMON + "你是拥堵归因智能体，按证据强度给结论，证据不足就明说。"
    instruction = (
        "对分析节点给出的重点拥堵区域/道路做拥堵归因。仅按需要核对目标时段的事件库和历史规律。当前任务才可按需调查实时事件、天气和周边设施。"
        + _HISTORY_RULE +
        "可用 search_knowledge 检索归因方法。每条结论包含【结论】【证据】【置信度：高/中/低】，"
        "证据不足的写「待人工核实」。最后用一句话总结主因。"
    )
    tools = ["collect_traffic_events", "query_events", "history_summary", "query_local_history",
             "get_weather", "search_poi", "search_knowledge", "web_search"]
    inputs = ["analysis", "data"]


class PlanAgent(SubAgent):
    key, title = "plan", "方案生成"
    json_output = True
    system = _COMMON + "你是拥堵治理方案生成智能体，措施必须有知识库依据。"
    instruction = (
        "针对归因节点给出的成因，先用 search_knowledge 检索治理措施、适用条件与预期效果，"
        "生成 3 个可比较选项。第一个为维持现状并观察，能力和需求变化均为0。第二个为低成本可逆试点，第三个为条件触发的"
        "组合方案）。只输出一个 JSON 对象，不要任何其他文字：\n"
        '{"schemes":[{"name":"方案名","target":"治理对象","measures":[{"type":"措施名",'
        '"capacity_gain_pct":0到30,"demand_shift_pct":0到20,"cost":"低/中/高","period":"实施周期",'
        '"basis":"知识库依据与预期效果"}],"rationale":"方案思路"}]}\n'
        "数值须与知识库的预期效果区间一致，缺乏依据时写0。未确认异常、方向流量和安全条件时，不提潮汐车道等道路改造。"
    )
    tools = ["search_knowledge"]
    inputs = ["attribution", "analysis"]

    def check_evidence(self, content):
        if not (self.successes.get("search_knowledge") or {}).get("片段"):
            return "请调整关键词，调用 search_knowledge 检索治理措施后再生成方案。"

    def validate(self, parsed: dict) -> str | None:
        schemes = parsed.get("schemes")
        if not isinstance(schemes, list) or len(schemes) != 3:
            return f"schemes 需要 3 个方案，当前只有 {len(schemes) if isinstance(schemes, list) else 0} 个"
        for s in schemes:
            if not isinstance(s, dict) or not s.get("name") or not isinstance(s.get("measures"), list) or not s["measures"]:
                return "存在缺少 name 或 measures 的方案"
            if any(not isinstance(m, dict) or not m.get("type") for m in s["measures"]):
                return "measures 需要有效的措施名"
            if not isinstance(s["name"], str) or not s["name"].strip():
                return "方案名须为非空文本"
            for measure in s["measures"]:
                for field, maximum in (("capacity_gain_pct", 30), ("demand_shift_pct", 20)):
                    value = measure.get(field, 0)
                    if type(value) not in (float, int) or not 0 <= value <= maximum:
                        return f"{field} 需填写 0 至 {maximum} 的数字"
        if hasattr(self, "outputs") and len({s["name"].strip() for s in schemes}) != len(schemes):
            return "请为不同方案指定不同名称"
        return None


class ReviewAgent(SubAgent):
    key, title = "review", "方案评审"
    json_output = True
    system = _COMMON + "你是方案评审智能体，效果数字必须来自评估工具，不得自行估算。"
    instruction = (
        "仿真已由系统完成。根据 simulation 中的真实指标和 plan 中的措施，综合成本、对向影响和未建模部分，"
        "同期样本不足、常规高峰没有异常证据或缺乏安全论证时，选择维持现状并说明复核条件。只返回 JSON 对象，recommended 必须逐字选择一个方案名，reason 给出理由，注明不确定性。不要重写数值。"
    )
    inputs = ["plan", "simulation"]
    input_chars = 10000

    async def qualitative(self, outputs, emit, reason):
        from .base import note_gap
        from .snapshot_flow import brief
        outputs["_no_sim"]=reason
        await note_gap(outputs,emit,reason)
        schemes=outputs["plan"]["schemes"]
        text=await brief(self, json.dumps(schemes,ensure_ascii=False)[:4500],
            reason+"仅做定性评审，200字以内，简述各方案的适用条件、潜在风险与补采建议，不得提供效果数字或推荐排名。",
            "先补采同路段同时段车速、流量与排队长度，核实事件影响和下游容量后再做定量比较。",emit)
        review={"engine":"qualitative","comparison":[],"recommended":None,"caveat":reason,"reason":text}
        return {"content":json.dumps(review,ensure_ascii=False),"tool_calls":0}

    async def run(self, goal, outputs, emit, disabled=frozenset()):
        if outputs.get("_no_sim"):
            return await self.qualitative(outputs,emit,outputs["_no_sim"])
        tool = "run_corridor_simulation"
        if tool in disabled:
            raise ValueError("本次未启用仿真，无法进行效果评审")
        schemes = outputs["plan"]["schemes"]
        obs = select_observation(outputs["analysis"], outputs.get("_observations", []),target_roads(goal))
        if not obs:
            return await self.qualitative(outputs,emit,"未取得目标时段的有效实测车速，跳过定量仿真。")
        args = {"corridor": {"name": obs["road"], "observed_speed_kmh": obs["speed"],
                             "length_km": 5, "free_flow_speed_kmh": max(60, obs["speed"]),
                             "peak_duration_min": 60}, "schemes": schemes}
        await emit("tool_start", {"name": tool, "arguments": args})
        result = await registry.execute(tool, args)
        await emit("tool_result", {"name": tool, "ok": result["ok"], "elapsed_ms": result.get("elapsed_ms"),
                                   "summary": result.get("error") or result["data"].get("口径说明", "")})
        if not result["ok"]:
            return await self.qualitative(outputs,emit,"仿真未成功，无法提供量化效果。")
        verified = comparison(result["data"], schemes, obs)
        raw = await super().run(goal, {**outputs, "simulation": verified}, emit, disabled)
        from .base import parse_json_block
        choice = parse_json_block(raw["content"])
        verified.update(recommended=choice["recommended"], reason=choice["reason"])
        return {"content": json.dumps(verified, ensure_ascii=False), "tool_calls": 1}

    def validate(self, parsed):
        if parsed.get("error"):
            return str(parsed["error"])
        table = getattr(self, "outputs", {}).get("simulation", parsed).get("comparison")
        if not table or parsed.get("recommended") not in [row["scheme"] for row in table]:
            return "推荐方案必须从实际仿真列表中选择"
        if hasattr(self, "outputs") and not parsed.get("reason"):
            return "请补充方案推荐理由"


class ReportAgent(SubAgent):
    key, title = "report", "报告生成"
    auto_export = True  # 模型没调导出工具时，由框架按正文兜底导出
    system = _COMMON + "你是交通治理报告撰写智能体，文风专业、克制、可执行。"
    instruction = (
        "直接输出完整《拥堵治理建议报告》Markdown 正文，1200~2000字。依次写现状、重点道路、成因与证据、"
        "治理方案、近期及中期建议、数据来源与局限。仿真只作假设对比。证据不足或没有偏离同期时优先维持现状，说明需监测的外溢、消散时间、公交延误及复核条件，不以模型排名代替决策。仿真数据由系统插入，正文不写改善率。"
        "在治理方案之后单独一行输出 [[对比表]] 供系统插入。"
    )
    inputs = ["data", "analysis", "attribution", "plan", "review"]
    input_chars = 10000

    def task_prompt(self,goal,outputs):
        prompt=super().task_prompt(goal,outputs)
        if outputs.get("_no_sim"):
            prompt+="本次仅出定性建议。没有仿真结果，不写任何效果数值、推荐名次或确定性归因。明确写出缺测项和补采条件。"
        return prompt

    def final_report(self, content, outputs):
        if len(content.strip()) < 100:
            raise ValueError("报告正文过短")
        if outputs.get("_gaps"):
            title,_,body=content.strip().partition("\n")
            if not title.startswith("# "):
                title,body="# 拥堵治理建议报告",content
            content=title+"\n\n## 资料限制\n"+"\n".join("- "+s for s in outputs["_gaps"])+"\n\n"+body
        if outputs["review"].get("engine")=="qualitative":
            table="## 定性评审（无定量仿真结果）\n"+outputs["review"]["reason"]
        else:
            table = results_table(outputs["review"])
        if "[[对比表]]" in content:
            return content.replace("[[对比表]]", "\n\n" + table + "\n\n", 1)
        return content + "\n\n" + table


NODES = [DataAgent, AnalysisAgent, AttributionAgent, PlanAgent, ReviewAgent, ReportAgent]
