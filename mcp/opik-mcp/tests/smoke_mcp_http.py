#!/usr/bin/env python3
"""Dependency-free HTTP smoke test for an Opik MCP backend.

Checks health, the denied anonymous boundary and one MCP read (initialize +
tools/list). It is a probe, not a release controller: it reads no credential
file, mutates nothing and never contacts Coolify.

    python3 mcp/opik-mcp/tests/smoke_mcp_http.py --base-url http://127.0.0.1:8080
"""
import argparse
import http.client
import json
import sys
from urllib.parse import urlsplit

MAX_BODY = 1_000_000


def _request(base, method, path, body=None, headers=None):
    parts = urlsplit(base)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    payload = json.dumps(body).encode() if body is not None else None
    request_headers = dict(headers or {})
    if payload is not None:
        request_headers.setdefault("Content-Type", "application/json")
    request_headers.setdefault("Accept", "application/json, text/event-stream")
    try:
        connection.request(method, path, body=payload, headers=request_headers)
        response = connection.getresponse()
        data = response.read(MAX_BODY).decode("utf-8", "replace")
        return response.status, dict(response.getheaders()), data
    finally:
        connection.close()


def _rpc_result(data):
    for line in data.splitlines():
        if line.startswith("data: "):
            message = json.loads(line[len("data: "):])
            if "result" in message:
                return message["result"]
    raise AssertionError(f"no JSON-RPC result in response: {data[:300]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--bearer", default="local-public")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    status, _headers, _body = _request(base, "GET", "/health")
    assert status == 200, f"health: {status}"

    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "smoke", "version": "1"}}}
    status, _headers, _body = _request(base, "POST", "/mcp", initialize)
    assert status == 401, f"anonymous MCP must be denied, got {status}"

    authorized = {"Authorization": f"Bearer {args.bearer}"}
    status, headers, body = _request(base, "POST", "/mcp", initialize, authorized)
    assert status == 200, f"initialize: {status} {body[:300]}"
    session = next((value for name, value in headers.items()
                    if name.lower() == "mcp-session-id"), None)
    assert session, "initialize did not mint a session"
    _rpc_result(body)
    session_headers = dict(authorized, **{"Mcp-Session-Id": session})

    status, _headers, _body = _request(
        base, "POST", "/mcp",
        {"jsonrpc": "2.0", "method": "notifications/initialized"}, session_headers)
    assert status in (200, 202, 204), f"initialized: {status}"

    status, _headers, body = _request(
        base, "POST", "/mcp",
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        session_headers)
    assert status == 200, f"tools/list: {status} {body[:300]}"
    tools = _rpc_result(body).get("tools") or []
    assert tools, "tools/list returned no tools"
    print(json.dumps({"health": 200, "anonymous": 401, "authorized": 200,
                      "tools": len(tools),
                      "names": [tool["name"] for tool in tools]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
