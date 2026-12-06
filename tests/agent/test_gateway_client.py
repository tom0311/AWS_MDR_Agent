import json

import pytest

from agent.gateway.client import GatewayClient, GatewayError

URL = "https://gw.example.com/mcp"
INBOUND = {"authorization": "Bearer abc.def.ghi", "X-MDR-Session-Id": "s1", "Cookie": "c=1",
           "X-Forwarded-For": "1.2.3.4", "X-Amz-Security-Token": "zzz"}


def make(responses):
    calls = []

    def post(url, body, headers, timeout):
        calls.append((url, json.loads(body), headers, timeout))
        return responses.pop(0)
    return GatewayClient(URL, post), calls


def ok(result, i=1):
    return 200, json.dumps({"jsonrpc": "2.0", "id": i, "result": result})


def test_https_only():
    with pytest.raises(ValueError):
        GatewayClient("http://gw/mcp", lambda *a: (200, ""))


def test_forwards_only_two_headers():
    c, calls = make([ok({"tools": []})])
    c.list_tools(INBOUND)
    _, body, headers, _ = calls[0]
    assert body["method"] == "tools/list" and body["jsonrpc"] == "2.0"
    assert headers["Authorization"] == "Bearer abc.def.ghi"
    assert headers["X-Mdr-Session-Id"] == "s1"
    assert {k.lower() for k in headers} == {"authorization", "x-mdr-session-id", "content-type", "accept"}


def test_missing_headers_not_invented():
    c, calls = make([ok({})])
    c.initialize({})
    assert "Authorization" not in calls[0][2]
    assert calls[0][1]["method"] == "initialize"


def test_call_tool_and_sse():
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,\ndata: "result":{"content":[]}}\n\n'
    c, calls = make([(200, sse)])
    assert c.call_tool("mdr-read-tools___check_prerequisites", {"a": 1}, INBOUND) == {"content": []}
    assert calls[0][1]["params"] == {"name": "mdr-read-tools___check_prerequisites", "arguments": {"a": 1}}


def test_list_tools_pagination():
    c, calls = make([ok({"tools": [{"name": "a"}], "nextCursor": "n"}, 1), ok({"tools": [{"name": "b"}]}, 2)])
    assert [t["name"] for t in c.list_tools(INBOUND)] == ["a", "b"]
    assert calls[1][1]["params"] == {"cursor": "n"}


def test_errors_do_not_leak_headers():
    c, _ = make([(401, "Bearer abc.def.ghi")])
    with pytest.raises(GatewayError) as e:
        c.list_tools(INBOUND)
    assert "abc.def.ghi" not in str(e.value)
    c, _ = make([(200, json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "denied"}}))])
    with pytest.raises(GatewayError, match="denied"):
        c.call_tool("x", None, INBOUND)
    for bad in ["", "not json", "data: nope\n\n"]:
        c, _ = make([(200, bad)])
        with pytest.raises(GatewayError):
            c.list_tools(INBOUND)
