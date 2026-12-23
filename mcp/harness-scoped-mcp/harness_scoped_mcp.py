#!/usr/bin/env python3
"""Root-operated, fixed-purpose stdio MCP for scoped Product readiness and Supabase QA.

This server is the restricted operator path for ZARI-716. It exposes exactly
two read-only tools and nothing else:

* ``product_readiness`` - reads one Coolify application for an exact UUID from
  the owner-approved Product set (Product Web, Product MCP Host).
* ``supabase_qa_probe`` - invokes the existing fixed, table-free
  ``qa_authorization_probe`` on the deployed supabase-mcp through its own HTTP
  backend. It never accepts SQL, a tool name or a credential from the caller.

It is meant to be installed root-owned and invoked through one narrow sudoers
rule (see ``harness-scoped-mcp.sudoers``). It holds the Coolify read token and
the bounded QA identity token in root-only files; agents never see them. There
is no write tool, no shell, no subprocess and no caller-controlled
configuration or command line.

Stdlib only: the process runs as root with a minimal environment and must not
depend on an agent-owned package tree.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, IO, Mapping, Protocol

SERVER_NAME = "harness-scoped-mcp"
SERVER_VERSION = "0.1.0"

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

# Owner-approved Product applications (Product Web, Product MCP Host). No other
# identifier is readable and the list is not configurable at runtime.
APPROVED_PRODUCT_UUIDS: tuple[str, ...] = (
    "k0vwdsjazxguvgmh4qixjgxn",
    "xevk2uwgf7lgbnflyvwkaoqp",
)

COOLIFY_API_BASE = "http://127.0.0.1:8001"
CONFIG_DIR = "/etc/harness-scoped-mcp"
CONFIG_PATH = CONFIG_DIR + "/config.json"
COOLIFY_TOKEN_PATH = CONFIG_DIR + "/coolify-token"
SUPABASE_QA_TOKEN_PATH = CONFIG_DIR + "/supabase-qa-token"

SUPABASE_QA_TOOL = "qa_authorization_probe"

MAX_MESSAGE_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_SECRET_BYTES = 4096

# Scalars only: a backend object can never smuggle a nested secret through.
APPLICATION_FIELDS = ("uuid", "name", "status", "fqdn", "created_at", "updated_at")
PROBE_FIELDS = ("probe", "caller_role", "authorized", "privileged_read", "proves", "does_not_prove")


class OperatorError(Exception):
    """A sanitized, caller-visible failure. The message is a fixed category."""

    def __init__(self, category: str):
        super().__init__(category)
        self.category = category


class ScopeDenied(OperatorError):
    def __init__(self) -> None:
        super().__init__("scope_denied")


class ConfigError(OperatorError):
    pass


@dataclass(frozen=True)
class OperatorConfig:
    """Validated runtime configuration.

    ``coolify_api_base`` is fixed in production and only varied by tests.
    """

    coolify_api_base: str
    supabase_mcp_url: str
    timeout_seconds: float = 10.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it could forward the bearer to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


class ToolSurface(Protocol):
    """The only two operations the transport can reach."""

    def product_readiness(self, uuid: Any) -> dict[str, Any]: ...

    def supabase_qa_probe(self) -> dict[str, Any]: ...


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def load_config(path: str = CONFIG_PATH) -> OperatorConfig:
    """Strictly validate the root-only configuration file. Fails closed."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read(MAX_SECRET_BYTES + 1)
    except OSError:
        raise ConfigError("config_unavailable") from None
    if len(raw) > MAX_SECRET_BYTES:
        raise ConfigError("config_too_large")
    try:
        document = json.loads(raw)
    except ValueError:
        raise ConfigError("config_invalid_json") from None
    if not isinstance(document, dict):
        raise ConfigError("config_invalid")
    if set(document) - {"supabase_mcp_url", "timeout_seconds"}:
        raise ConfigError("config_unknown_key")
    url = document.get("supabase_mcp_url")
    if not isinstance(url, str) or not _valid_https_url(url):
        raise ConfigError("config_invalid_supabase_url")
    timeout = document.get("timeout_seconds", 10.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ConfigError("config_invalid_timeout")
    if not 1 <= float(timeout) <= 30:
        raise ConfigError("config_invalid_timeout")
    return OperatorConfig(
        coolify_api_base=COOLIFY_API_BASE,
        supabase_mcp_url=url,
        timeout_seconds=float(timeout),
    )


def _valid_https_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and not parsed.fragment
    )


def jwt_expiry(token: str) -> float | None:
    """The unverified JWT ``exp`` claim, if the value states one.

    The token is operator-supplied from a root-only file, so this is only a
    fail-closed preflight against an expired credential; the MCP backend still
    verifies the bearer. It never returns or logs the token.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    try:
        decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        document = json.loads(decoded)
    except (ValueError, binascii.Error):
        return None
    if not isinstance(document, dict):
        return None
    exp = document.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    return float(exp)


def read_secret(path: str) -> str:
    """Read one protected secret without following symlinks or leaking it."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise OperatorError("secret_unavailable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OperatorError("secret_insecure")
        if info.st_mode & 0o077:
            raise OperatorError("secret_insecure")
        if os.geteuid() == 0 and info.st_uid != 0:
            raise OperatorError("secret_insecure")
        data = os.read(fd, MAX_SECRET_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_SECRET_BYTES:
        raise OperatorError("secret_too_long")
    try:
        value = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise OperatorError("secret_invalid") from None
    if not value or any(character in value for character in "\r\n\t "):
        raise OperatorError("secret_invalid")
    return value


HttpRequest = Callable[[str, Mapping[str, str], "bytes | None", float], "tuple[int, Mapping[str, str], bytes]"]


def http_request(
    url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> tuple[int, Mapping[str, str], bytes]:
    """One bounded HTTP request. Returns the status instead of raising on 4xx/5xx."""
    request = urllib.request.Request(
        url,
        data=body,
        headers=dict(headers),
        method="POST" if body is not None else "GET",
    )
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
            if len(payload) > MAX_RESPONSE_BYTES:
                raise OperatorError("response_too_large")
            return response.status, dict(response.headers), payload
    except urllib.error.HTTPError as error:
        try:
            payload = error.read(MAX_RESPONSE_BYTES)
        finally:
            error.close()
        return error.code, dict(error.headers or {}), payload
    except OperatorError:
        raise
    except Exception:
        raise OperatorError("transport_failure") from None


def _project(document: Mapping[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    projected: dict[str, Any] = {}
    for field in fields:
        value = document.get(field)
        if isinstance(value, (str, int, float, bool)) or value is None:
            projected[field] = value
    return projected


def _project_probe(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only the probe's documented, sanitized shape - never arbitrary fields."""
    projected = _project(payload, ("probe", "caller_role", "authorized"))
    privileged = payload.get("privileged_read")
    if isinstance(privileged, dict):
        projected["privileged_read"] = _project(
            privileged, ("attempted", "ok", "backend", "row_count", "error_category")
        )
    for field in ("proves", "does_not_prove"):
        value = payload.get(field)
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            projected[field] = value[:20]
    return projected


def _parse_rpc_payload(body: bytes) -> dict[str, Any]:
    """Parse a JSON or SSE JSON-RPC payload and return the last response object."""
    text = body.decode("utf-8", "replace").strip()
    if not text:
        raise OperatorError("empty_response")
    candidates: list[str] = []
    try:
        json.loads(text)
        candidates.append(text)
    except ValueError:
        # SSE framing: one event per blank-line separated block of data: lines.
        for block in re.split(r"\r?\n\r?\n", text):
            data_lines = [
                line[5:].lstrip() for line in block.splitlines() if line.startswith("data:")
            ]
            if data_lines:
                candidates.append("\n".join(data_lines))
    parsed: list[Any] = []
    for candidate in candidates:
        try:
            parsed.append(json.loads(candidate))
        except ValueError:
            continue
    for item in reversed(parsed):
        if isinstance(item, list):
            item = item[-1] if item else None
        if isinstance(item, dict) and ("result" in item or "error" in item):
            return item
    raise OperatorError("invalid_response")


class ScopedOperator:
    """The fixed read surface. Every dependency is injectable for tests."""

    def __init__(
        self,
        config: OperatorConfig,
        *,
        secret_reader: Callable[[str], str] = read_secret,
        request: HttpRequest = http_request,
    ):
        self.config = config
        self._read_secret = secret_reader
        self._request = request

    def product_readiness(self, uuid: Any) -> dict[str, Any]:
        if not isinstance(uuid, str) or uuid not in APPROVED_PRODUCT_UUIDS:
            raise ScopeDenied()
        token = self._read_secret(COOLIFY_TOKEN_PATH)
        url = f"{self.config.coolify_api_base}/api/v1/applications/{urllib.parse.quote(uuid, safe='')}"
        status, _headers, body = self._request(
            url,
            {"Authorization": f"Bearer {token}", "Accept": "application/json"},
            None,
            self.config.timeout_seconds,
        )
        if status != 200:
            raise OperatorError(f"coolify_http_{status}")
        try:
            document = json.loads(body)
        except ValueError:
            raise OperatorError("coolify_invalid_response") from None
        if not isinstance(document, dict) or document.get("uuid") != uuid:
            raise OperatorError("coolify_identity_mismatch")
        return _project(document, APPLICATION_FIELDS)

    def supabase_qa_probe(self) -> dict[str, Any]:
        token = self._read_secret(SUPABASE_QA_TOKEN_PATH)
        expiry = jwt_expiry(token)
        if expiry is not None and expiry <= time.time():
            # No refresh, no fallback: after the bounded QA window the tool is
            # unusable until an authorized operator supplies a fresh token.
            raise OperatorError("qa_token_expired")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        initialize = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": DEFAULT_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
        status, _headers, body = self._request(
            self.config.supabase_mcp_url,
            headers,
            json.dumps(initialize, separators=(",", ":")).encode(),
            self.config.timeout_seconds,
        )
        if status != 200:
            raise OperatorError(f"supabase_mcp_http_{status}")
        if "error" in _parse_rpc_payload(body):
            raise OperatorError("supabase_mcp_initialize_error")

        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": SUPABASE_QA_TOOL, "arguments": {}},
        }
        status, _headers, body = self._request(
            self.config.supabase_mcp_url,
            headers,
            json.dumps(call, separators=(",", ":")).encode(),
            self.config.timeout_seconds,
        )
        if status != 200:
            raise OperatorError(f"supabase_mcp_http_{status}")
        response = _parse_rpc_payload(body)
        if "error" in response:
            raise OperatorError("supabase_mcp_tool_error")
        result = response.get("result")
        if not isinstance(result, dict):
            raise OperatorError("supabase_mcp_invalid_result")
        if result.get("isError") is True:
            raise OperatorError("supabase_mcp_tool_failed")
        content = result.get("content")
        text = None
        if isinstance(content, list) and content and isinstance(content[0], dict):
            candidate = content[0].get("text")
            if isinstance(candidate, str):
                text = candidate
        if text is None:
            raise OperatorError("supabase_mcp_invalid_result")
        try:
            payload = json.loads(text)
        except ValueError:
            raise OperatorError("supabase_mcp_invalid_result") from None
        if not isinstance(payload, dict) or payload.get("probe") != SUPABASE_QA_TOOL:
            raise OperatorError("supabase_mcp_invalid_result")
        return _project_probe(payload)


# --- MCP JSON-RPC surface -------------------------------------------------

TOOL_DEFINITIONS = (
    {
        "name": "product_readiness",
        "description": (
            "Read-only readiness of one owner-approved Product application. Accepts only "
            "the exact UUIDs of Product Web and Product MCP Host; every other identifier "
            "is denied before any backend call. Returns status, name and timestamps only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "uuid": {
                    "type": "string",
                    "description": "Approved Product application UUID",
                }
            },
            "required": ["uuid"],
            "additionalProperties": False,
        },
    },
    {
        "name": "supabase_qa_probe",
        "description": (
            "Runs the existing fixed, table-free qa_authorization_probe on the deployed "
            "supabase-mcp backend as the bounded QA identity. Takes no input: no SQL, no "
            "tool name and no credential can be supplied by the caller."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
)

def _response(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result(request_id: Any, payload: Mapping[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return _response(
        request_id,
        {
            "content": [{"type": "text", "text": json.dumps(dict(payload), sort_keys=True)}],
            "isError": is_error,
        },
    )


def handle_message(message: Any, operator: ToolSurface) -> dict[str, Any] | None:
    """Dispatch one JSON-RPC message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    method = message.get("method")
    request_id = message.get("id")
    if not isinstance(method, str):
        return _error(request_id, -32600, "Invalid Request")
    if "id" not in message or method.startswith("notifications/"):
        # A JSON-RPC notification is never answered and never executes a tool.
        return None
    if method == "initialize":
        params = message.get("params")
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _response(
            request_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _response(request_id, {})
    if method == "tools/list":
        return _response(request_id, {"tools": list(TOOL_DEFINITIONS)})
    if method == "tools/call":
        return _call_tool(request_id, message.get("params"), operator)
    if method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        return _response(request_id, {key: []})
    return _error(request_id, -32601, "Method not found")


def _call_tool(request_id: Any, params: Any, operator: ToolSurface) -> dict[str, Any]:
    if not isinstance(params, dict):
        return _error(request_id, -32602, "Invalid params")
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        return _error(request_id, -32602, "Invalid params")
    try:
        if name == "product_readiness":
            if set(arguments) != {"uuid"} or not isinstance(arguments["uuid"], str):
                return _error(request_id, -32602, "Invalid params")
            payload = operator.product_readiness(arguments["uuid"])
        elif name == "supabase_qa_probe":
            if arguments:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.supabase_qa_probe()
        else:
            return _error(request_id, -32602, "Unknown tool")
    except ScopeDenied:
        return _tool_result(request_id, {"error": "scope_denied"}, is_error=True)
    except OperatorError as error:
        return _tool_result(request_id, {"error": error.category}, is_error=True)
    except Exception:
        return _tool_result(request_id, {"error": "internal_error"}, is_error=True)
    return _tool_result(request_id, payload)


def _write(stream: IO[bytes], message: Mapping[str, Any]) -> None:
    stream.write(json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")
    stream.flush()


def serve(stdin: IO[bytes], stdout: IO[bytes], operator: ToolSurface) -> None:
    """Newline-delimited JSON-RPC over stdio, bounded and fail-closed."""
    while True:
        raw = stdin.readline(MAX_MESSAGE_BYTES + 1)
        if not raw:
            return
        if len(raw) > MAX_MESSAGE_BYTES or not raw.endswith(b"\n"):
            _write(stdout, _error(None, -32600, "Message too large"))
            return
        try:
            message = json.loads(raw)
        except ValueError:
            _write(stdout, _error(None, -32700, "Parse error"))
            continue
        if isinstance(message, list):
            _write(stdout, _error(None, -32600, "Invalid Request"))
            continue
        response = handle_message(message, operator)
        if response is not None:
            _write(stdout, response)


def main() -> int:
    try:
        config = load_config()
    except ConfigError:
        # Keep the MCP handshake available so the failure is observable and
        # every tool call is denied with a fixed category, never a stack trace.
        config = None
    if config is None:
        operator_config = OperatorConfig(coolify_api_base=COOLIFY_API_BASE, supabase_mcp_url="")
        operator = _MissingConfigOperator(operator_config)
    else:
        operator = ScopedOperator(config)
    serve(sys.stdin.buffer, sys.stdout.buffer, operator)
    return 0


class _MissingConfigOperator(ScopedOperator):
    """Fail closed: no backend is reachable without a valid configuration."""

    def product_readiness(self, uuid: Any) -> dict[str, Any]:
        raise ConfigError("config_unavailable")

    def supabase_qa_probe(self) -> dict[str, Any]:
        raise ConfigError("config_unavailable")


if __name__ == "__main__":
    sys.exit(main())
