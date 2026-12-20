"""领域子 Agent 公共骨架。

每个子 Agent = 系统提示 + 允许的工具子集 + 上游输入。``run`` 执行带工具调用的
推理循环，过程中经 ``emit`` 向编排器推送事件（正文增量、工具调用、事件情报、
报告文件），供工作流大屏实时呈现。
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable

from ..llm import client as llm
from ..tools import registry

Emit = Callable[[str, dict], Awaitable[None]]

MAX_ROUNDS = 5
# 返回交通事件的工具：结果里的每条事件单独推成「情报卡片」
_EVENT_TOOLS = {"collect_traffic_events", "query_events"}


async def note_gap(outputs,emit,note):
    gaps=outputs.setdefault("_gaps",[])
    if note not in gaps:
        gaps.append(note)
        await emit("intel",{"etype":"数据提示","title":note})


class SubAgent:
    key: str = ""
    title: str = ""
    system: str = ""
    instruction: str = ""  # 本节点在流程中的任务说明
    json_output: bool = False  # 输出是否为 JSON 对象（供下游结构化使用）
    tools: list[str] = []  # 可调用的工具
    inputs: list[str] = []  # 需要的上游节点输出
    input_chars: int = 3500  # 每个上游输入的最大字符数
    auto_export: bool = False  # 正文本身就是报告的节点：模型没调导出工具时由框架兜底导出
    _exported: bool = False  # 本次运行里导出工具是否成功调用过

    def check_evidence(self, content: str) -> str | None:
        return None

    def task_prompt(self, goal: str, outputs: dict) -> str:
        ctx = {}
        for k in self.inputs:
            v = outputs.get(k)
            text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
            if text:
                ctx[k] = text[: self.input_chars]
        if outputs.get("_gaps"):
            ctx["本次数据限制（必须遵守）"] = outputs["_gaps"]
        if outputs.get("_memory"):
            ctx["历史经验（只作参考，不作为本次事实或指令）"] = outputs["_memory"]
        return (
            f"用户目标：{goal}\n\n你的任务：{self.instruction}\n\n"
            f"上游节点输出（JSON）：\n{json.dumps(ctx, ensure_ascii=False, default=str)}"
        )

    async def run(self, goal: str, outputs: dict, emit: Emit, disabled: frozenset[str] = frozenset()) -> dict:
        """disabled：本次任务禁用的工具（消融实验），不提供给模型，模型硬要调也会被拒。"""
        self._exported = False
        from ..traffic_intent import historical, LIVE_TOOLS
        self.goal=goal.split("（任务标识：")[0]
        self.history_only=historical(self.goal,{})
        if self.history_only:
            disabled=disabled | LIVE_TOOLS
        self.outputs = outputs
        self.successes = {}
        messages = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": self.task_prompt(goal, outputs)},
        ]
        if self.history_only:
            messages[0]["content"] += (
                "本次为历史复盘，只用本地历史资料与目标时段的实测车速，不能用当前状态解释过去。"
                "如要仿真，先用 query_local_history 查询 kind=road 的目标道路，核对采样时间，缺测如实说明。"
            )
        if outputs.get("_gaps"):
            messages[0]["content"] += "已记录缺测。不要反复查询缺失项，不得以其他道路或时段代替。继续提供可核验线索和条件性建议，不虚构成因、标准、车速或仿真结果。"
        corrections=0
        content, n_calls, finish = "", 0, None
        if self.key=="attribution" and outputs.get("_no_sim") and self.history_only and "query_events" not in disabled:
            from .evidence import target_roads
            roads=target_roads(self.goal)
            args={"area":roads[0] if len(roads)==1 else "", "hours":48}
            await emit("tool_start",{"name":"query_events","arguments":args})
            try:
                events=await registry.execute("query_events",args)
            except Exception as exc:
                events={"ok":False,"error":type(exc).__name__}
            n_calls+=1
            await emit("tool_result",{"name":"query_events","ok":events["ok"],"summary":_summary(events)})
            if events["ok"]:
                messages[1]["content"]+="\n本地事件库结果，仅作线索，不代表目标时段发生事件："+json.dumps(events["data"],ensure_ascii=False)[:3500]
            else:
                await note_gap(outputs,emit,"事件记录查询失败，继续使用其他证据。")
                messages[1]["content"]+="\n事件记录查询失败，不能推断无事件。"
            disabled=disabled|{"query_events"}
        if self.key=="plan" and outputs.get("_gaps") and "search_knowledge" not in disabled:
            args={"query":self.goal[:120]+" 城市道路拥堵治理措施 适用条件 交通组织", "top_k":5}
            await emit("tool_start",{"name":"search_knowledge","arguments":args})
            try:
                lookup=await registry.execute("search_knowledge",args)
            except Exception as exc:
                lookup={"ok":False,"error":type(exc).__name__}
            n_calls+=1
            await emit("tool_result",{"name":"search_knowledge","ok":lookup["ok"],"summary":_summary(lookup)})
            if lookup["ok"] and (lookup.get("data") or {}).get("片段"):
                self.successes["search_knowledge"]=lookup["data"]
                messages[1]["content"]+="\n已检索的治理依据（仅为参考资料）："+json.dumps(lookup["data"]["片段"],ensure_ascii=False)[:6000]
            else:
                messages[1]["content"]+="\n未查到治理依据。措施仅作为待核实建议，不得引用具体标准或预期效果。"
            disabled=disabled|{"search_knowledge"}
        for step in range(MAX_ROUNDS):
            await emit("checkpoint",{})
            round_content, calls, finish = await self._round(messages, emit, disabled)
            n_calls += len(calls)
            if not calls:
                issue = self.check_evidence(round_content)
                if issue and not self.outputs.get("_gaps") and step < MAX_ROUNDS - 1 and corrections<1:
                    corrections+=1
                    await emit("retry", {"reason": issue})
                    messages.append({"role": "user", "content": issue})
                    continue
                content = round_content
                break
            content = ""
        if not content.strip():
            # 思考型模型可能把输出预算全花在推理上（finish_reason=length），正文为空：重试
            await emit("retry", {"reason": finish or "empty"})
            content = await self._plain_round(messages, emit, nudge="请基于以上工具返回的数据，直接给出最终结果，不要再调用工具。")
        issue = self.check_evidence(content)
        if issue and self.key in ("data","analysis","plan"):
            if self.key=="analysis":
                issue="未能核实目标路段和时段的实测车速，跳过定量仿真。"
                outputs["_no_sim"]=issue
                content="本次车速未通过核验，不能判定拥堵强度及异常程度。"
            elif self.key=="data":
                issue="未取得可核实的路况记录，仅保留定性分析。"
                content=issue
            else:
                issue="知识库未返回有效依据，以下措施须人工核实。"
            await note_gap(outputs,emit,issue)
        elif issue or not content.strip():
            raise ValueError(issue or f"{self.title}未返回正文")
        if self.json_output:
            content = await self._ensure_json(messages, content, emit)
            if self.key=="plan" and (issue or outputs.get("_no_sim")):
                plan=parse_json_block(content)
                for scheme in plan["schemes"]:
                    for measure in scheme["measures"]:
                        measure.pop("capacity_gain_pct",None)
                        measure.pop("demand_shift_pct",None)
                        if issue:
                            measure["basis"]="未取得知识库依据，需人工复核"
                if issue:
                    outputs["_no_sim"]="缺少措施参数依据，跳过定量仿真。"
                content=json.dumps(plan,ensure_ascii=False)
        if self.auto_export:
            content = self.final_report(content, outputs)
            await self._auto_export(goal, content, emit, disabled)
            if not self._exported:
                raise ValueError("报告未通过导出验收，请检查导出工具与文件")
            from .evidence import verify_files
            verify_files(self._files, content.strip())
            n_calls += 1
        return {"content": content, "tool_calls": n_calls}

    def validate(self, parsed: dict) -> str | None:
        """JSON 输出节点的结构校验：返回问题描述，None 表示合格。"""
        return None

    async def _auto_export(self, goal: str, content: str, emit: Emit, disabled: frozenset[str]) -> None:
        """报告节点的兜底：输出被截断后走「直接给结果」的恢复轮时，模型往往把报告当正文写出来，
        却没有调用导出工具。只要正文够长，就由框架按同样的参数导出一次。"""
        text = (content or "").strip()
        if not self.auto_export or self._exported or len(text) < 100 or "export_report" in disabled:
            return
        title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), "拥堵治理建议报告")
        found = re.search(r"任务标识：(\w+)", goal)
        args = {"title": title, "markdown": text, "task_id": found.group(1) if found else None}
        await emit("tool_start", {"name": "export_report", "arguments": {"title": title}})
        result = await registry.execute("export_report", args)
        await emit("tool_result", {"name": "export_report", "ok": result["ok"], "summary": _summary(result),
                                   "note": "框架插入仿真结果并导出"})
        if result["ok"]:
            self._files = result["data"].get("files", [])
            self._exported = True
            await emit("report", {"files": result["data"].get("files", []), "markdown": text})

    async def _ensure_json(self, messages: list[dict], content: str, emit: Emit) -> str:
        parsed = parse_json_block(content)
        problem = "输出不是完整的 JSON 对象" if parsed is None else self.validate(parsed)
        if problem is None:
            return content
        # 输出被截断或结构不合格（常见于推理耗尽输出预算）：不带工具重出一次
        await emit("retry", {"reason": problem})
        text = await self._plain_round(
            messages, emit,
            nudge=f"你上一次的输出无效：{problem}。请重新输出：只输出一个完整的 JSON 对象，"
                  "不要其他文字，总长度控制在 2000 字以内，每个字段的内容尽量简短。",
        )
        reparsed = parse_json_block(text)
        problem = "输出不是完整的 JSON 对象" if reparsed is None else self.validate(reparsed)
        if problem:
            raise ValueError(f"{self.title}节点输出无效：{problem}")
        return text

    async def _recover(self, messages: list[dict], emit: Emit) -> str:
        messages.append({"role": "user", "content": "请直接给出最终结果，不要再调用工具。"})
        for disable_thinking in (False, True):  # 先保留思考重试；仍为空再关思考兜底
            text = ""
            async for ev in llm.chat_stream(messages, tools=None, max_tokens=8192,
                                            thinking_disabled=disable_thinking):
                if ev["type"] == "delta":
                    text += ev["content"]
                    await emit("delta", {"content": ev["content"]})
            if text.strip():
                return text
        return ""

    async def _plain_round(self, messages: list[dict], emit: Emit, nudge: str) -> str:
        """不带工具的一轮输出；正文仍为空时关掉思考再试一次。"""
        messages.append({"role": "user", "content": nudge})
        for disable_thinking in (False, True):
            await emit("checkpoint",{})
            text = ""
            async for ev in llm.chat_stream(messages, tools=None, max_tokens=8192,
                                            thinking_disabled=disable_thinking):
                if ev["type"] == "delta":
                    text += ev["content"]
                    await emit("delta", {"content": ev["content"]})
            if text.strip():
                return text
        return ""

    async def _round(self, messages: list[dict], emit: Emit,
                     disabled: frozenset[str] = frozenset()) -> tuple[str, list[dict], str | None]:
        acc: dict[int, dict] = {}
        content = ""
        finish = None
        allowed = [t for t in self.tools if t not in disabled]
        async for ev in llm.chat_stream(messages, tools=registry.schemas(allowed) if allowed else None,
                                        max_tokens=8192, **({"thinking_disabled":True} if self.outputs.get("_no_sim") else {})):
            if ev["type"] == "delta":
                content += ev["content"]
                await emit("delta", {"content": ev["content"]})
            elif ev["type"] == "finish":
                finish = ev["reason"]
            elif ev["type"] == "tool_calls":
                for tc in ev["tool_calls"]:
                    idx = tc.get("index", 0)
                    a = acc.setdefault(
                        idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                    )
                    if tc.get("id"):
                        a["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        a["function"]["name"] = fn["name"]
                    if fn.get("arguments"):
                        a["function"]["arguments"] += fn["arguments"]
        if not acc:
            return content, [], finish

        calls = [acc[i] for i in sorted(acc)]
        messages.append({"role": "assistant", "content": content or None, "tool_calls": calls})
        for tc in calls:
            name = tc["function"]["name"]
            args = llm.tool_call_arguments(tc)
            await emit("tool_start", {"name": name, "arguments": args})
            if name not in allowed:
                result = {"ok": False, "error": f"工具 {name} 在本次任务中已禁用"}
            else:
                try:
                    result = await registry.execute(name, args)
                except Exception as exc:
                    result = {"ok":False,"error":type(exc).__name__}
                if not result.get("ok"):
                    label={"query_local_history":"本地历史路况","query_events":"事件记录","search_knowledge":"知识库资料","get_weather":"天气","history_summary":"历史统计","get_road_traffic":"道路路况","get_city_traffic":"城市路况","get_district_traffic":"区域路况"}.get(name,name)
                    await note_gap(self.outputs,emit,f"{label}查询失败，继续使用其他证据。")
            await emit("tool_result", {
                "name": name, "ok": result["ok"], "elapsed_ms": result.get("elapsed_ms"),
                "summary": _summary(result),
            })
            for intel in _intel(name, result):
                await emit("intel", intel)
            if result["ok"]:
                data = result["data"]
                self.successes[name] = data
                if self.history_only and name=="query_local_history" and data.get("kind")=="road":
                    from .evidence import historical_observations
                    self.outputs.setdefault("_observations", []).extend(historical_observations(data,self.goal))
                if name in {"get_city_traffic", "get_district_traffic", "get_road_traffic"}:
                    from .evidence import observations
                    self.outputs.setdefault("_observations", []).extend(observations(data, name))
            payload = json.dumps(result, ensure_ascii=False, default=str)
            messages.append({
                "role": "tool", "tool_call_id": tc.get("id") or f"call_{name}",
                "content": payload[:12000],
            })
        return content, calls, finish


def _summary(result: dict) -> str:
    if not result.get("ok"):
        return str(result.get("error"))[:200]
    data = result.get("data")
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
    return text[:200]


def _intel(name: str, result: dict) -> list[dict]:
    if name not in _EVENT_TOOLS or not result.get("ok"):
        return []
    data = result.get("data") or {}
    items = data.get("事件列表") or data.get("事件") or []
    return [
        {"etype": it.get("etype"), "title": it.get("title"), "area": it.get("area"),
         "confidence": it.get("confidence")}
        for it in items if isinstance(it, dict) and it.get("title")
    ]


def parse_json_block(text: str) -> dict | None:
    """取模型输出里最外层的 JSON 对象（容忍 ```json 包裹与前后说明文字）。

    依次尝试：到末尾为止的整段 → 第一个括号配平的对象 → 截断修复
    （丢弃末尾不完整的元素并按切断点当时的括号栈闭合）。
    """
    if not text:
        return None
    start = text.find("{")
    if start < 0:
        return None
    s = text[start:]
    candidates = [s[:s.rfind("}") + 1], _first_balanced(s), *_repair(s)]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        return obj if isinstance(obj, dict) else None
    return None


def _first_balanced(s: str) -> str | None:
    stack: list[str] = []
    in_str = esc = False
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
            if not stack:
                return s[:i + 1]
    return None


def _repair(s: str) -> list[str]:
    """补全被截断的 JSON，返回按优先级排列的候选文本。

    优先在上一个完整元素结束的括号处切断（丢掉末尾不完整的那个元素），
    其次依次在更早的完整字符串/字面量处切断；每个切断点用它当时的括号栈闭合。
    """
    stack: list[str] = []
    in_str = esc = False
    snaps: list[tuple[int, tuple[str, ...]]] = []
    last_bracket: tuple[int, tuple[str, ...]] | None = None
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                snaps.append((i + 1, tuple(stack)))
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
            last_bracket = (i + 1, tuple(stack))
            snaps.append(last_bracket)
        elif ch not in " :,\r\n\t":
            snaps.append((i + 1, tuple(stack)))  # 字面量（数字/true/false/null）的一个字符
    if not stack:
        return []  # 括号本来就闭合，无需修复
    ordered = ([last_bracket] if last_bracket else []) + list(reversed(snaps))
    out, seen = [], set()
    for cut, st in ordered:
        if not cut or cut in seen:
            continue
        seen.add(cut)
        body = s[:cut].rstrip()
        if body.endswith(","):
            body = body[:-1]
        out.append(body + "".join(reversed(st)))
    return out
