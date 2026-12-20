"""anysearch 联网检索工具（内置封装）。

两种模式（config.anysearch.mode）：
- ``api``：直接调用 MCP 端点（JSON-RPC tools/call），密钥前端配置，交付版用；
- ``local_cli``：经本机官方 wrapper 脚本调用（密钥由 wrapper 自读），开发期用；
- ``auto``（默认）：配了 key 走 api，没配 key 且本机有 wrapper 则走 local_cli。
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import httpx

from .. import config

_DEFAULT_WRAPPER = str(Path.home() / ".agents" / "skills" / "anysearch" / "tools" / "anysearch_wrapper.py")


def _pick_mode() -> str:
    mode = config.get("anysearch.mode", "auto")
    if mode in ("api", "local_cli"):
        return mode
    if config.get("anysearch.api_key", ""):
        return "api"
    if Path(config.get("anysearch.local_wrapper", _DEFAULT_WRAPPER)).exists():
        return "local_cli"
    return "api"


async def _call_api(tool: str, arguments: dict, timeout: float) -> str:
    endpoint = config.get("anysearch.endpoint", "https://api.anysearch.com/mcp")
    headers = {"Content-Type": "application/json"}
    key = config.get("anysearch.api_key", "")
    if not key:
        raise RuntimeError("联网检索尚未配置 AnySearch API Key，请在系统设置中填写并保存")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    async with httpx.AsyncClient(timeout=timeout) as cli:
        r = await cli.post(endpoint, json=payload, headers=headers)
    r.raise_for_status()
    data = r.json()
    if data.get("error"):
        raise RuntimeError(f"anysearch错误: {data['error'].get('message')}")
    result = data.get("result", {})
    text = "\n\n".join(item.get("text", "") for item in result.get("content", [])
                         if item.get("type") == "text")
    if result.get("isError"):
        detail = (text or "检索服务未完成请求").replace(key, "[已隐藏]")[:500]
        raise RuntimeError(f"联网检索失败：{detail}")
    if not text.strip():
        raise RuntimeError("联网检索未返回可用内容，请稍后重试")
    return text


def _cli_command(tool: str, arguments: dict) -> list[str]:
    wrapper = config.get("anysearch.local_wrapper", _DEFAULT_WRAPPER)
    out_file = config.DATA_DIR / "tmp" / "anysearch" / f"{uuid.uuid4().hex[:8]}.md"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    base = [sys.executable, wrapper, "--output", str(out_file)]
    if tool == "search":
        base += ["search", arguments["query"],
                 "--max_results", str(min(int(arguments.get("max_results", 5)), 10))]
        if arguments.get("domain"):
            base += ["--domain", arguments["domain"]]
    elif tool == "batch_search":
        import json
        # CLI 的 queries 每项须是对象；纯字符串会触发其内部 .get 崩溃
        norm = []
        for q in arguments["queries"][:5]:
            if isinstance(q, str):
                norm.append({"query": q})
            else:
                norm.append(q)
        base += ["batch_search", "--queries", json.dumps(norm, ensure_ascii=False)]
    elif tool == "extract":
        base += ["extract", arguments["url"]]
    else:
        raise ValueError(f"local_cli 不支持工具: {tool}")
    return base, out_file


async def _call_cli(tool: str, arguments: dict, timeout: float) -> str:
    cmd, out_file = _cli_command(tool, arguments)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError("anysearch local_cli 超时")
    if proc.returncode != 0:
        err = (stderr or b"").decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"anysearch local_cli 失败(exit={proc.returncode}): {err}")
    if not out_file.exists():
        raise RuntimeError("anysearch local_cli 未产出结果文件")
    try:
        return out_file.read_text(encoding="utf-8")
    finally:
        out_file.unlink(missing_ok=True)  # 中间文件用完即删


async def _call(tool: str, arguments: dict, timeout: float = 60.0) -> str:
    mode = _pick_mode()
    if mode == "local_cli":
        return await _call_cli(tool, arguments, timeout + 60)
    return await _call_api(tool, arguments, timeout)


async def web_search(args: dict) -> dict:
    """通用/垂直联网搜索。args: {query, max_results?: 5, domain?: str}"""
    text = await _call("search", {
        "query": args["query"],
        "max_results": min(int(args.get("max_results", 5)), 10),
        **({"domain": args["domain"]} if args.get("domain") else {}),
    })
    return {"查询": args["query"], "结果": text}


async def batch_search(args: dict) -> dict:
    """批量搜索（最多5条并行）。args: {queries: [str | {query, domain, max_results}]}"""
    queries = []
    for item in args["queries"][:5]:
        if isinstance(item, str):
            item = {"query": item}
        if not isinstance(item, dict) or not isinstance(item.get("query"), str) or not item["query"].strip():
            raise ValueError("每条联网检索请求必须包含非空 query")
        queries.append(dict(item))
    if not queries:
        raise ValueError("至少填写一条联网检索请求")
    text = await _call("batch_search", {"queries": queries}, timeout=90.0)
    return {"批查询数": len(queries), "结果": text}


async def read_page(args: dict) -> dict:
    """网页全文提取（HTML，5万字截断）。args: {url}"""
    text = await _call("extract", {"url": args["url"]}, timeout=90.0)
    return {"url": args["url"], "正文": text[:20000]}


def register_all() -> None:
    from .registry import register

    register("web_search", {
        "name": "web_search",
        "description": "联网搜索：查新闻、政策、施工公告、大型活动等公开信息",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "max_results": {"type": "integer", "description": "条数1-10，默认5"},
            "domain": {"type": "string", "description": "垂直领域，可选"},
        }, "required": ["query"]},
    }, web_search)

    register("batch_search", {
        "name": "batch_search",
        "description": "批量联网搜索（1-5条关键词并行），适合多角度收集同一事件的情报",
        "parameters": {"type": "object", "properties": {
            "queries": {"type": "array", "items": {"type": "string"}, "description": "关键词列表，最多5条"},
        }, "required": ["queries"]},
    }, batch_search)

    register("read_page", {
        "name": "read_page",
        "description": "读取网页全文（新闻正文、交管通告等）",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
        }, "required": ["url"]},
    }, read_page)
