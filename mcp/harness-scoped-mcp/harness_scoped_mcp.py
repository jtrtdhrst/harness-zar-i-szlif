#!/usr/bin/env python3
"""Root-operated, fixed-purpose stdio MCP for scoped Product readiness and Supabase QA.

This server is the restricted operator path for ZARI-716. It exposes exactly
two read-only tools and nothing else:

* ``product_readiness`` - reads one Coolify application for an exact UUID from
  the owner-approved Product set (Product Web, Product MCP Host).
* ``supabase_qa_probe`` - resolves the one running container of the approved
  Supabase MCP Coolify application by its exact ``coolify.serviceUuid`` label,
  then runs the fixed table-free ``--qa-probe`` mode of the supabase-mcp CLI
  inside that container. The caller cannot pass SQL, a tool name, a target or a
  credential.

It is meant to be installed root-owned and invoked through one narrow sudoers
rule (see ``harness-scoped-mcp.sudoers``). It holds the Coolify read token in a
root-only file; agents never see it, and no QA JWT is needed because the
container's own backend credentials never leave the container. There is no
write tool, no shell, no caller-controlled command line and no
caller-controlled configuration.

Stdlib only: the process runs as root with a minimal environment and must not
depend on an agent-owned package tree.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, IO, Mapping, Protocol

SERVER_NAME = "harness-scoped-mcp"
SERVER_VERSION = "0.2.0"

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
COOLIFY_TOKEN_PATH = CONFIG_DIR + "/coolify-token"

# The exact Coolify application whose container may answer the QA probe. The
# container is resolved at call time; nothing about it comes from the caller.
SUPABASE_MCP_APPLICATION_UUID = "j2cgtpvno54pjdchn9jvmte0"
SUPABASE_MCP_IDENTITY_LABEL = "coolify.serviceUuid"
DOCKER_EXECUTABLE = "/usr/bin/docker"
DOCKER_HOST = "unix:///var/run/docker.sock"
DOCKER_ENV = {"PATH": "/usr/bin:/bin", "DOCKER_HOST": DOCKER_HOST}
SUPABASE_QA_EXEC = ("bun", "run", "dist/index.js", "--qa-probe")
SUPABASE_QA_WORKDIR = "/app"
SUPABASE_QA_TOOL = "qa_authorization_probe"

MAX_MESSAGE_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_SECRET_BYTES = 4096
MAX_COMMAND_OUTPUT_BYTES = 1024 * 1024

CONTAINER_ID_RE = re.compile(r"^[a-f0-9]{12,64}$")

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


class ToolSurface(Protocol):
    """The only two operations the transport can reach."""

    def product_readiness(self, uuid: Any) -> dict[str, Any]: ...

    def supabase_qa_probe(self) -> dict[str, Any]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it could forward the bearer to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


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


CommandRunner = Callable[[list[str], float], "tuple[int, str, str]"]


def run_fixed_command(argv: list[str], timeout: float) -> tuple[int, str, str]:
    """Run one fixed argv without a shell, with a fixed environment.

    The caller never contributes an element of ``argv`` beyond validated
    identifiers, and ``DOCKER_ENV`` drops every inherited variable.
    """
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=DOCKER_ENV,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise OperatorError("docker_unavailable") from None
    stdout = completed.stdout[:MAX_COMMAND_OUTPUT_BYTES]
    stderr = completed.stderr[:MAX_COMMAND_OUTPUT_BYTES]
    return completed.returncode, stdout, stderr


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


def _last_json_object(text: str) -> dict[str, Any]:
    """The last complete JSON object line, ignoring any surrounding log noise."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise OperatorError("qa_probe_invalid_result")


class ScopedOperator:
    """The fixed read surface. Every external dependency is injectable for tests."""

    def __init__(
        self,
        *,
        coolify_api_base: str = COOLIFY_API_BASE,
        secret_reader: Callable[[str], str] = read_secret,
        request: HttpRequest = http_request,
        runner: CommandRunner = run_fixed_command,
        timeout_seconds: float = 10.0,
    ):
        self.coolify_api_base = coolify_api_base
        self.timeout_seconds = timeout_seconds
        self._read_secret = secret_reader
        self._request = request
        self._run = runner

    def product_readiness(self, uuid: Any) -> dict[str, Any]:
        if not isinstance(uuid, str) or uuid not in APPROVED_PRODUCT_UUIDS:
            raise ScopeDenied()
        token = self._read_secret(COOLIFY_TOKEN_PATH)
        url = f"{self.coolify_api_base}/api/v1/applications/{urllib.parse.quote(uuid, safe='')}"
        status, _headers, body = self._request(
            url,
            {"Authorization": f"Bearer {token}", "Accept": "application/json"},
            None,
            self.timeout_seconds,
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

    def _approved_container(self) -> str:
        """Resolve exactly one running container whose Coolify identity is approved."""
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "ps",
                "--filter",
                f"label={SUPABASE_MCP_IDENTITY_LABEL}={SUPABASE_MCP_APPLICATION_UUID}",
                "--format",
                "{{.ID}}",
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("docker_unavailable")
        ids = [line.strip() for line in stdout.splitlines() if line.strip()]
        if len(ids) != 1 or not CONTAINER_ID_RE.fullmatch(ids[0]):
            raise OperatorError("container_missing_or_ambiguous")
        container = ids[0]
        code, stdout, _stderr = self._run(
            [DOCKER_EXECUTABLE, "inspect", container, "--format", "{{json .Config.Labels}}"],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("container_inspect_failed")
        try:
            labels = json.loads(stdout)
        except ValueError:
            raise OperatorError("container_identity_invalid") from None
        if not isinstance(labels, dict) or labels.get(SUPABASE_MCP_IDENTITY_LABEL) != SUPABASE_MCP_APPLICATION_UUID:
            raise OperatorError("container_identity_mismatch")
        return container

    def supabase_qa_probe(self) -> dict[str, Any]:
        container = self._approved_container()
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "exec",
                "-w",
                SUPABASE_QA_WORKDIR,
                container,
                *SUPABASE_QA_EXEC,
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("qa_probe_exec_failed")
        payload = _last_json_object(stdout)
        if payload.get("probe") != SUPABASE_QA_TOOL:
            raise OperatorError("qa_probe_invalid_result")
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
            "Runs the fixed, table-free qa probe inside the approved Supabase MCP container. "
            "Takes no input: no SQL, no tool name, no target and no credential can be "
            "supplied by the caller."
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
    serve(sys.stdin.buffer, sys.stdout.buffer, ScopedOperator())
    return 0


if __name__ == "__main__":
    sys.exit(main())
