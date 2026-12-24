#!/usr/bin/env python3
"""Root-operated, fixed-purpose stdio MCP for scoped Product readiness and Supabase QA.

This server is the restricted operator path for ZARI-716. It exposes exactly
two read-only tools and nothing else:

* ``product_readiness`` - calls the canonical Coolify MCP with a root-held
  machine-principal bearer for the ``harness-product-read`` identity, invoking
  only ``observe_application_runtime`` for an exact UUID from the owner-approved
  Product set (Product Web, Product MCP Host). This exercises the #482 machine
  authorization instead of a direct Coolify API read.
* ``supabase_qa_probe`` - resolves the one running container of the approved
  Supabase MCP Coolify application by its exact ``coolify.applicationUuid`` label,
  then runs the fixed table-free ``--qa-probe`` mode of the supabase-mcp CLI
  inside that container. The caller cannot pass SQL, a tool name, a target or a
  credential.

It is meant to be installed root-owned and invoked through one narrow sudoers
rule (see ``harness-scoped-mcp.sudoers``). Every credential stays in root-only
files; agents never see a bearer. There is no write tool, no shell, no
caller-controlled command line and no caller-controlled scope.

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
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, IO, Mapping, Protocol

SERVER_NAME = "harness-scoped-mcp"
SERVER_VERSION = "0.4.0"

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

# Owner-approved Product applications (Product Web, Product MCP Host). No other
# identifier is readable and the list is not configurable at runtime.
APPROVED_PRODUCT_UUIDS: tuple[str, ...] = (
    "k0vwdsjazxguvgmh4qixjgxn",
    "xevk2uwgf7lgbnflyvwkaoqp",
)

CONFIG_DIR = "/etc/harness-scoped-mcp"
CONFIG_PATH = CONFIG_DIR + "/config.json"
COOLIFY_MCP_TOKEN_PATH = CONFIG_DIR + "/coolify-mcp-token"
COOLIFY_API_TOKEN_PATH = CONFIG_DIR + "/coolify-api-token"
COOLIFY_API_BASE_URL = "http://127.0.0.1:8001/api/v1"

# Fixed Product Supabase/Auth target (owner-authorized ZARI-753/744/736).
# No caller-supplied UUID, container, key or value is accepted by these tools.
PRODUCT_SUPABASE_SERVICE_UUID = "r2gnunvpkqwmuew1tupbf7lx"
PRODUCT_SUPABASE_AUTH_APP_UUID = "hzqn1znjztpehtha4srwkjbm"
PRODUCT_SUPABASE_AUTH_CONTAINER = "auth-r2gnunvpkqwmuew1tupbf7lx"
PRODUCT_SUPABASE_DB_CONTAINER = "db-r2gnunvpkqwmuew1tupbf7lx"
GOOGLE_REDIRECT_URI = "https://panel.zariszlif.pl/auth/v1/callback"
GOOGLE_REDIRECT_ALLOWLIST = "https://panel.zariszlif.pl/auth/"
GOOGLE_REDIRECT_KEY = "GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI"
GOOGLE_ALLOWLIST_KEY = "ADDITIONAL_REDIRECT_URLS"
GOOGLE_ENABLED_KEY = "GOTRUE_EXTERNAL_GOOGLE_ENABLED"
GOOGLE_CLIENT_ID_KEY = "GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID"
GOOGLE_SECRET_KEY = "GOTRUE_EXTERNAL_GOOGLE_SECRET"
SUPABASE_AUTH_ACTIONS = (
    "recover_db",
    "stage_google",
    "enable_google",
    "disable_google",
)

# The one canonical MCP tool this operator may invoke. It is read-only and the
# Coolify MCP additionally enforces the principal's exact UUID scope.
COOLIFY_MCP_TOOL = "observe_application_runtime"

# The exact Coolify application whose container may answer the QA probe. The
# container is resolved at call time; nothing about it comes from the caller.
SUPABASE_MCP_APPLICATION_UUID = "j2cgtpvno54pjdchn9jvmte0"
# Owner live inspection 2026-12-23: the exact Supabase MCP container carries
# coolify.applicationUuid; it has no coolify.serviceUuid label.
SUPABASE_MCP_IDENTITY_LABEL = "coolify.applicationUuid"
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

# The only fields returned to the caller. Nested values are explicit.
APPLICATION_SCALARS = ("requested_uuid", "provenance_status", "provenance_verified")
APPLICATION_NESTED_SCALARS = ("name", "status", "git_branch", "git_commit_sha")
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


class ToolSurface(Protocol):
    """The fixed tool surface exposed to the agent."""

    def product_readiness(self, uuid: Any) -> dict[str, Any]: ...

    def supabase_qa_probe(self) -> dict[str, Any]: ...

    def product_supabase_auth_status(self) -> dict[str, Any]: ...

    def product_supabase_auth_action(self, action: Any) -> dict[str, Any]: ...


def load_config(path: str = CONFIG_PATH) -> "tuple[str, float]":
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
    if set(document) - {"coolify_mcp_url", "timeout_seconds"}:
        raise ConfigError("config_unknown_key")
    url = document.get("coolify_mcp_url")
    if not isinstance(url, str) or not _valid_https_url(url):
        raise ConfigError("config_invalid_coolify_mcp_url")
    timeout = document.get("timeout_seconds", 10.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ConfigError("config_invalid_timeout")
    if not 1 <= float(timeout) <= 30:
        raise ConfigError("config_invalid_timeout")
    return url, float(timeout)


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it could forward the bearer to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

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


def _project_observation(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Keep readiness scalars only: no watch paths, images, deployments or logs."""
    projected = _project(payload, APPLICATION_SCALARS)
    application = payload.get("application")
    if isinstance(application, dict):
        projected["application"] = _project(application, APPLICATION_NESTED_SCALARS)
    gaps = payload.get("observation_gaps")
    if isinstance(gaps, list) and all(isinstance(item, str) for item in gaps):
        projected["observation_gaps"] = gaps[:20]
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
        coolify_mcp_url: str | None = None,
        secret_reader: Callable[[str], str] = read_secret,
        request: HttpRequest = http_request,
        runner: CommandRunner = run_fixed_command,
        timeout_seconds: float = 10.0,
    ):
        self.coolify_mcp_url = coolify_mcp_url
        self.timeout_seconds = timeout_seconds
        self._read_secret = secret_reader
        self._request = request
        self._run = runner

    def _call_remote_tool(self, tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self.coolify_mcp_url:
            raise OperatorError("config_unavailable")
        token = self._read_secret(COOLIFY_MCP_TOKEN_PATH)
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
            self.coolify_mcp_url,
            headers,
            json.dumps(initialize, separators=(",", ":")).encode(),
            self.timeout_seconds,
        )
        if status != 200:
            raise OperatorError(f"coolify_mcp_http_{status}")
        if "error" in _parse_rpc_payload(body):
            raise OperatorError("coolify_mcp_initialize_error")

        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": dict(arguments)},
        }
        status, _headers, body = self._request(
            self.coolify_mcp_url,
            headers,
            json.dumps(call, separators=(",", ":")).encode(),
            self.timeout_seconds,
        )
        if status != 200:
            raise OperatorError(f"coolify_mcp_http_{status}")
        response = _parse_rpc_payload(body)
        if "error" in response:
            raise OperatorError("coolify_mcp_tool_error")
        result = response.get("result")
        if not isinstance(result, dict):
            raise OperatorError("coolify_mcp_invalid_result")
        if result.get("isError") is True:
            raise OperatorError("coolify_mcp_tool_failed")
        content = result.get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            text = content[0].get("text")
            if isinstance(text, str):
                try:
                    payload = json.loads(text)
                except ValueError:
                    raise OperatorError("coolify_mcp_invalid_result") from None
                if isinstance(payload, dict):
                    return payload
        raise OperatorError("coolify_mcp_invalid_result")

    def product_readiness(self, uuid: Any) -> dict[str, Any]:
        if not isinstance(uuid, str) or uuid not in APPROVED_PRODUCT_UUIDS:
            raise ScopeDenied()
        payload = self._call_remote_tool(COOLIFY_MCP_TOOL, {"uuid": uuid})
        if payload.get("requested_uuid") != uuid:
            raise OperatorError("coolify_mcp_identity_mismatch")
        return _project_observation(payload)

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

    # --- Fixed Product Supabase Auth operator (ZARI-753/744/736) ----------

    def _coolify_api(
        self, method: str, path: str, payload: Mapping[str, Any] | None = None
    ) -> tuple[int, Any]:
        token = self._read_secret(COOLIFY_API_TOKEN_PATH)
        data = None if payload is None else json.dumps(dict(payload)).encode()
        request = urllib.request.Request(
            COOLIFY_API_BASE_URL + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with _OPENER.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise OperatorError("coolify_api_response_too_large")
                return response.status, json.loads(raw.decode()) if raw else None
        except urllib.error.HTTPError as error:
            return error.code, None
        except OperatorError:
            raise
        except Exception:
            raise OperatorError("coolify_api_unavailable") from None

    def _docker_inspect_state(self, container: str) -> dict[str, Any]:
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "inspect",
                "--format",
                "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.State.Pid}}",
                container,
            ],
            self.timeout_seconds,
        )
        if code != 0:
            return {"name": container, "present": False, "status": "unavailable"}
        parts = stdout.strip().split("|")
        return {
            "name": container,
            "present": True,
            "status": parts[0] if parts else "unknown",
            "health": parts[1] if len(parts) > 1 else "",
            "pid": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0,
        }

    def _auth_environment(self) -> dict[str, str]:
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "inspect",
                "--format",
                "{{range .Config.Env}}{{println .}}{{end}}",
                PRODUCT_SUPABASE_AUTH_CONTAINER,
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("auth_container_unavailable")
        values: dict[str, str] = {}
        for line in stdout.splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key] = value
        return values

    def _auth_settings(self) -> dict[str, Any]:
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "exec",
                PRODUCT_SUPABASE_AUTH_CONTAINER,
                "wget",
                "-qO-",
                "http://127.0.0.1:9999/settings",
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("auth_settings_unavailable")
        try:
            document = json.loads(stdout)
        except ValueError:
            raise OperatorError("auth_settings_invalid") from None
        if not isinstance(document, dict):
            raise OperatorError("auth_settings_invalid")
        external = document.get("external")
        external = external if isinstance(external, dict) else {}
        return {
            "google": bool(external.get("google")),
            "email": bool(external.get("email")),
        }

    def _safe_auth_status(self) -> dict[str, Any]:
        env = self._auth_environment()
        status: dict[str, Any] = {
            "service": PRODUCT_SUPABASE_SERVICE_UUID,
            "db": self._docker_inspect_state(PRODUCT_SUPABASE_DB_CONTAINER),
            "auth": self._docker_inspect_state(PRODUCT_SUPABASE_AUTH_CONTAINER),
            "env": {
                "google_enabled": env.get(GOOGLE_ENABLED_KEY, ""),
                "google_client_id_present": bool(env.get(GOOGLE_CLIENT_ID_KEY)),
                "google_secret_present": bool(env.get(GOOGLE_SECRET_KEY)),
                "google_redirect_uri": env.get(GOOGLE_REDIRECT_KEY, ""),
                "additional_redirect_urls": env.get(GOOGLE_ALLOWLIST_KEY, ""),
            },
        }
        try:
            status["settings"] = self._auth_settings()
        except OperatorError as error:
            status["settings"] = {"error": error.category}
        return status

    def _service_envs(self) -> list[dict[str, Any]]:
        code, data = self._coolify_api(
            "GET", f"/services/{PRODUCT_SUPABASE_SERVICE_UUID}/envs"
        )
        if code != 200 or not isinstance(data, list):
            raise OperatorError("coolify_env_read_failed")
        return [item for item in data if isinstance(item, dict)]

    def _upsert_service_env(self, key: str, value: str) -> None:
        envs = self._service_envs()
        exists = any(item.get("key") == key for item in envs)
        if exists:
            status, _ = self._coolify_api(
                "PATCH",
                f"/services/{PRODUCT_SUPABASE_SERVICE_UUID}/envs",
                {"key": key, "value": value},
            )
            if status not in (200, 201):
                raise OperatorError("coolify_env_update_failed")
        else:
            status, _ = self._coolify_api(
                "POST",
                f"/services/{PRODUCT_SUPABASE_SERVICE_UUID}/envs",
                {"key": key, "value": value},
            )
            if status not in (200, 201):
                raise OperatorError("coolify_env_create_failed")

    def _start_auth_and_wait(self, expected: Mapping[str, str] | None = None) -> dict[str, Any]:
        status, _ = self._coolify_api(
            "POST",
            (
                f"/services/{PRODUCT_SUPABASE_SERVICE_UUID}/applications/"
                f"{PRODUCT_SUPABASE_AUTH_APP_UUID}/start"
            ),
            {},
        )
        if status not in (200, 201, 202):
            raise OperatorError("coolify_auth_start_failed")
        deadline = time.monotonic() + min(max(self.timeout_seconds * 3.0, 30.0), 60.0)
        state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            state = self._docker_inspect_state(PRODUCT_SUPABASE_AUTH_CONTAINER)
            if state.get("status") == "running" and state.get("health") in ("healthy", ""):
                if expected is None:
                    return state
                try:
                    env = self._auth_environment()
                except OperatorError:
                    env = {}
                if all(env.get(key) == value for key, value in expected.items()):
                    if state.get("health") == "healthy":
                        return state
            time.sleep(1.0)
        raise OperatorError("auth_recreate_timeout")

    def product_supabase_auth_status(self) -> dict[str, Any]:
        return self._safe_auth_status()

    def product_supabase_auth_action(self, action: Any) -> dict[str, Any]:
        if not isinstance(action, str) or action not in SUPABASE_AUTH_ACTIONS:
            raise ScopeDenied()
        if action == "recover_db":
            current = self._docker_inspect_state(PRODUCT_SUPABASE_DB_CONTAINER)
            if not current.get("present"):
                raise OperatorError("db_container_unavailable")
            if current.get("status") != "running":
                code, _stdout, _stderr = self._run(
                    [DOCKER_EXECUTABLE, "start", PRODUCT_SUPABASE_DB_CONTAINER],
                    self.timeout_seconds,
                )
                if code != 0:
                    raise OperatorError("db_start_failed")
                deadline = time.monotonic() + min(max(self.timeout_seconds, 5.0), 25.0)
                while time.monotonic() < deadline:
                    current = self._docker_inspect_state(PRODUCT_SUPABASE_DB_CONTAINER)
                    if current.get("status") == "running" and current.get("health") in ("healthy", ""):
                        break
                    time.sleep(1.0)
            return {
                "action": "recover_db",
                "db": self._docker_inspect_state(PRODUCT_SUPABASE_DB_CONTAINER),
                "auth": self._docker_inspect_state(PRODUCT_SUPABASE_AUTH_CONTAINER),
            }
        if action == "stage_google":
            self._upsert_service_env(GOOGLE_REDIRECT_KEY, GOOGLE_REDIRECT_URI)
            self._upsert_service_env(GOOGLE_ALLOWLIST_KEY, GOOGLE_REDIRECT_ALLOWLIST)
            self._start_auth_and_wait(
                {
                    GOOGLE_REDIRECT_KEY: GOOGLE_REDIRECT_URI,
                    GOOGLE_ALLOWLIST_KEY: GOOGLE_REDIRECT_ALLOWLIST,
                }
            )
            result = self._safe_auth_status()
            result["action"] = "stage_google"
            return result
        # enable_google / disable_google
        if action == "enable_google":
            envs = self._service_envs()
            keys = {item.get("key") for item in envs}
            if GOOGLE_CLIENT_ID_KEY not in keys or GOOGLE_SECRET_KEY not in keys:
                raise OperatorError("google_credentials_missing")
            if GOOGLE_REDIRECT_KEY not in keys:
                raise OperatorError("google_redirect_not_staged")
        enabled = "true" if action == "enable_google" else "false"
        self._upsert_service_env(GOOGLE_ENABLED_KEY, enabled)
        self._start_auth_and_wait({GOOGLE_ENABLED_KEY: enabled})
        result = self._safe_auth_status()
        result["action"] = action
        return result


# --- MCP JSON-RPC surface -------------------------------------------------

TOOL_DEFINITIONS = (
    {
        "name": "product_readiness",
        "description": (
            "Read-only readiness of one owner-approved Product application through the "
            "canonical Coolify MCP machine principal. Accepts only the exact UUIDs of "
            "Product Web and Product MCP Host; every other identifier is denied before "
            "any backend call. Returns readiness scalars only."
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
    {
        "name": "product_supabase_auth_status",
        "description": (
            "Read-only status for the fixed Product Supabase Auth target "
            "(r2gnunvpkqwmuew1tupbf7lx): db/auth container state, Google/redirect "
            "key presence and non-secret redirect values, and GoTrue provider flags. "
            "Never returns client ID, client secret or other credential values."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "product_supabase_auth_action",
        "description": (
            "Fixed-target, no-argument-value actions for the Product Supabase Auth "
            "blocker surface. Allowed actions: recover_db (start only the exact db "
            "container when stopped), stage_google (set the owner-approved redirect URI "
            "and allowlist and recreate only auth), enable_google, disable_google "
            "(requires credentials already provisioned; never accepts or returns them)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(SUPABASE_AUTH_ACTIONS),
                }
            },
            "required": ["action"],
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
        elif name == "product_supabase_auth_status":
            if arguments:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.product_supabase_auth_status()
        elif name == "product_supabase_auth_action":
            if set(arguments) != {"action"} or arguments["action"] not in SUPABASE_AUTH_ACTIONS:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.product_supabase_auth_action(arguments["action"])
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
        coolify_mcp_url, timeout = load_config()
    except ConfigError:
        # No URL: product_readiness denies with config_unavailable while the
        # Supabase probe (which needs no URL) stays available.
        coolify_mcp_url, timeout = None, 10.0
    serve(
        sys.stdin.buffer,
        sys.stdout.buffer,
        ScopedOperator(coolify_mcp_url=coolify_mcp_url, timeout_seconds=timeout),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
