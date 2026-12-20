"""事件采集与联网检索的接口契约回归测试，全部使用本地响应。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.tools import events, web_search


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch, tmp_path):
    """禁止配置落盘、读取用户凭据及未模拟的外部请求。"""
    values = {
        "anysearch.api_key": "test-secret-never-live",
        "anysearch.endpoint": "https://search.example.invalid/mcp",
        "anysearch.mode": "api",
        "collector.city_name": "北京",
    }
    monkeypatch.setattr(config, "get", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")

    def forbidden(*args, **kwargs):
        raise AssertionError("测试不得读取用户配置或访问网络")

    monkeypatch.setattr(config, "load", forbidden)
    monkeypatch.setattr(web_search.httpx, "AsyncClient", forbidden)
    return values


def api_response(monkeypatch, payload):
    """替代 HTTP 客户端并收集调用参数。"""
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class Client:
        def __init__(self, **kwargs):
            self.options = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()

    monkeypatch.setattr(web_search.httpx, "AsyncClient", Client)
    return calls


def test_batch_search_converts_strings_and_preserves_query_options(monkeypatch):
    requests = ["北京施工公告", {
        "query": "北京交通管制",
        "domain": "general",
        "sub_domain": "general.realtime",
        "max_results": 3,
    }]
    before = json.dumps(requests, ensure_ascii=False)
    calls = []

    async def call(tool, args, timeout):
        calls.append((tool, args, timeout))
        return "两条有效线索"

    monkeypatch.setattr(web_search, "_call", call)
    result = asyncio.run(web_search.batch_search({"queries": requests}))
    assert calls == [("batch_search", {"queries": [
        {"query": requests[0]}, requests[1],
    ]}, 90.0)]
    assert json.dumps(requests, ensure_ascii=False) == before
    assert result == {"批查询数": 2, "结果": "两条有效线索"}


@pytest.mark.parametrize("queries", [[], [" "], [{}], [None], [{"query": 7}]])
def test_invalid_batch_request_stops_before_search(monkeypatch, queries):
    async def forbidden(*args, **kwargs):
        raise AssertionError("无效参数不得调用搜索服务")

    monkeypatch.setattr(web_search, "_call", forbidden)
    with pytest.raises(ValueError):
        asyncio.run(web_search.batch_search({"queries": queries}))


def test_mcp_tool_error_is_not_returned_as_search_material(monkeypatch):
    api_response(monkeypatch, {"result": {
        "isError": True,
        "content": [{"type": "text", "text": "queries[0] must be an object"}],
    }})
    with pytest.raises(RuntimeError, match=r"queries\[0\] must be an object"):
        asyncio.run(web_search._call_api("batch_search", {"queries": ["wrong"]}, 4))


def test_tool_error_redacts_credential_from_message(monkeypatch):
    api_response(monkeypatch, {"result": {
        "isError": True,
        "content": [{"type": "text", "text": "invalid token test-secret-never-live"}],
    }})
    with pytest.raises(RuntimeError) as error:
        asyncio.run(web_search._call_api("search", {"query": "北京"}, 4))
    assert "test-secret-never-live" not in str(error.value)


def test_all_text_blocks_are_combined(monkeypatch):
    calls = api_response(monkeypatch, {"result": {"content": [
        {"type": "text", "text": "施工公告线索"},
        {"type": "image", "data": "irrelevant"},
        {"type": "text", "text": "交通管制线索"},
    ]}})
    result = asyncio.run(web_search._call_api("search", {"query": "北京"}, 4))
    assert "施工公告线索" in result and "交通管制线索" in result
    assert result.index("施工公告线索") < result.index("交通管制线索")
    assert calls[0][1]["json"]["params"] == {
        "name": "search", "arguments": {"query": "北京"},
    }


def test_json_rpc_error_raises(monkeypatch):
    api_response(monkeypatch, {"jsonrpc": "2.0", "id": 1, "error": {
        "code": -32602, "message": "Invalid search arguments",
    }})
    with pytest.raises(RuntimeError, match="Invalid search arguments"):
        asyncio.run(web_search._call_api("search", {"query": "北京"}, 4))


def test_empty_api_content_raises(monkeypatch):
    api_response(monkeypatch, {"result": {"content": []}})
    with pytest.raises(RuntimeError):
        asyncio.run(web_search._call_api("search", {"query": "北京"}, 4))


def test_missing_key_stops_before_request(isolated_configuration):
    isolated_configuration["anysearch.api_key"] = ""
    with pytest.raises(RuntimeError, match="Key"):
        asyncio.run(web_search._call_api("search", {"query": "北京"}, 4))


@pytest.mark.parametrize("text", ["[]", "```json\n[]\n```", "没有事件。\n[]"])
def test_empty_event_array_is_valid(text):
    assert events._parse_json_array(text) == []


@pytest.mark.parametrize("text", [
    "", "上游请求失败", "{}", '{"events": []}', "null", '[{"title":"未闭合"}',
])
def test_invalid_event_output_does_not_become_zero_events(text):
    with pytest.raises(ValueError):
        events._parse_json_array(text)


def test_wrapped_event_array_keeps_event():
    text = '```json\n[{"title": "施工", "area": "北京"}]\n```'
    assert events._parse_json_array(text) == [{"title": "施工", "area": "北京"}]


def test_search_failure_prevents_model_call_and_database_write(monkeypatch):
    async def failed_search(*args, **kwargs):
        raise RuntimeError("检索服务拒绝请求")

    async def forbidden_model(*args, **kwargs):
        raise AssertionError("搜索失败后不得调用模型")

    def forbidden_db(*args, **kwargs):
        raise AssertionError("搜索失败后不得写入数据库")

    monkeypatch.setattr(web_search, "batch_search", failed_search)
    monkeypatch.setattr(events.llm, "chat_once", forbidden_model)
    monkeypatch.setattr(events.db, "db", forbidden_db)
    with pytest.raises(RuntimeError, match="检索服务拒绝请求"):
        asyncio.run(events.collect_events(area="西城区"))
