#!/usr/bin/env python3
"""Root-operated, fixed-purpose stdio MCP for scoped Product readiness and Supabase QA.

This server is the restricted operator path for ZARI-716 and ZARI-819. The
legacy entrypoint exposes its existing fixed tool surface; two additional
single-tool entrypoints are installed separately for exporter and trace reads.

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
import hashlib
import math
import os
import re
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, IO, Mapping, Protocol

SERVER_NAME = "harness-scoped-mcp"
SERVER_VERSION = "0.6.0"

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

# Fixed host exporter and Opik readback surfaces. They are installed as
# separate entrypoints so role-local native MCP bindings do not expose each
# other's capability or change the existing legacy surface.
OPIK_RELEASES_DIR = "/opt/operations/multica-opik/releases"
OPIK_CURRENT_RELEASE = OPIK_RELEASES_DIR + "/current"
OPIK_EXPORTER_SERVICE = "multica-opik-export.service"
OPIK_EXPORTER_TIMER = "multica-opik-export.timer"
OPIK_EXPORTER_TIMER_MARKER = "multica-opik-export"
OPIK_EXPORTER_TIMER_MARKER_MESSAGE = "timer-authorized service invocation"
OPIK_PROJECT_ID = "01a1c0be-8b89-7135-9f01-bfb16d3334d8"
OPIK_PRIVATE_API = "http://127.0.0.1:5173/api/v1/private"
SYSTEMCTL_EXECUTABLE = "/usr/bin/systemctl"
JOURNALCTL_EXECUTABLE = "/usr/bin/journalctl"
RELEASE_RE = re.compile(r"^[0-9a-f]{40}$")
INVOCATION_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_TIMER_TRIGGER_START_DELAY_US = 5_000_000
MAX_JOURNAL_ENTRIES = 1024
JOURNAL_OUTPUT_FIELDS = (
    "_PID", "UNIT", "MESSAGE", "__REALTIME_TIMESTAMP", "INVOCATION_ID",
    "JOB_TYPE", "JOB_RESULT", "_SYSTEMD_UNIT", "_SYSTEMD_INVOCATION_ID",
    "RESULT", "EXIT_CODE", "EXIT_STATUS", "SYSLOG_IDENTIFIER", "PRIORITY",
)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SAFE_METRIC_LABEL_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
SAFE_MODEL_LABEL_RE = re.compile(r"^[A-Za-z0-9_./:+-]{1,128}$")

LEGACY_SURFACE = "legacy"
EXPORTER_SURFACE = "exporter_readback"
OPIK_SURFACE = "opik_trace_readback"
PLAYWRIGHT_SURFACE = "playwright_process_readback"
SURFACE_ALIASES = {
    "harness_exporter_readback.py": EXPORTER_SURFACE,
    "harness_opik_trace_readback.py": OPIK_SURFACE,
    "harness_playwright_readback.py": PLAYWRIGHT_SURFACE,
}

MAX_MESSAGE_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_SECRET_BYTES = 4096
MAX_COMMAND_OUTPUT_BYTES = 1024 * 1024
MAX_RELEASE_SOURCE_BYTES = 10 * 1024 * 1024
MAX_HOST_FILE_BYTES = 16 * 1024
MAX_PROC_EXE_BYTES = 4096

CONTAINER_ID_RE = re.compile(r"^[a-f0-9]{12,64}$")
PLAYWRIGHT_SERVICE_UUID = "9e4fzsodixl4qzzap4zg0ntp"
PLAYWRIGHT_SUB_APP_UUID = "buwob80mlgbtouaazlwmev0b"
PLAYWRIGHT_CONTAINER_NAME = "playwright-mcp-" + PLAYWRIGHT_SERVICE_UUID
PROCESS_NAME_RE = re.compile(r"^[A-Za-z0-9_.:+-]{1,128}$")
NODE_PROCESS_COMMS = ("node", "MainThread")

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

    def exporter_status(self) -> dict[str, Any]: ...

    def opik_trace_readback(self, issue_id: Any, run_id: Any) -> dict[str, Any]: ...

    def playwright_process_snapshot(self) -> dict[str, Any]: ...


def _read_host_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read(MAX_HOST_FILE_BYTES + 1)
    except (OSError, UnicodeError):
        raise OperatorError("playwright_telemetry_unavailable") from None
    if len(text) > MAX_HOST_FILE_BYTES:
        raise OperatorError("playwright_telemetry_unavailable")
    return text


def _read_host_link(path: str) -> str:
    try:
        target = os.readlink(path)
    except OSError:
        raise OperatorError("playwright_process_state_invalid") from None
    if not target or len(target) > MAX_PROC_EXE_BYTES:
        raise OperatorError("playwright_process_state_invalid")
    return target


def _read_proc_identity_file(path: str) -> str:
    try:
        return _read_host_file(path)
    except OperatorError:
        raise OperatorError("playwright_process_state_invalid") from None


def _container_cgroup_dir(text: str, container_id: str) -> str:
    entries = [line[3:] for line in text.splitlines() if line.startswith("0::")]
    if len(entries) != 1:
        raise OperatorError("playwright_cgroup_state_invalid")
    cgroup = entries[0]
    parts = cgroup.strip("/").split("/")
    if (
        not cgroup.startswith("/")
        or not parts
        or any(part in ("", ".", "..") for part in parts)
        or parts[-1] not in (container_id, f"docker-{container_id}.scope")
    ):
        raise OperatorError("playwright_cgroup_state_invalid")
    return "/sys/fs/cgroup/" + "/".join(parts)


def _proc_node_identity(
    pid: int,
    *,
    comm: str,
    ppid: int,
    state: str,
    cgroup_dir: str,
    container_id: str,
) -> bool:
    """Resolve one ambiguous process name from exact kernel process identity.

    A `MainThread` comm alone is never Node. The live `/proc` entry must match
    the observed pid/parent/state/comm, belong to the exact target cgroup, and
    point at an executable named `node`. A readable non-Node executable with
    comm `MainThread` is classified as non-Node; missing, racing or unexpected
    identity fails closed.
    """
    stat_text = _read_proc_identity_file(f"/proc/{pid}/stat")
    lparen = stat_text.find("(")
    rparen = stat_text.rfind(")")
    if lparen <= 0 or rparen <= lparen or stat_text[:lparen].strip() != str(pid):
        raise OperatorError("playwright_process_state_invalid")
    stat_name = stat_text[lparen + 1:rparen]
    trailing = stat_text[rparen + 1:].split()
    if (
        stat_name != comm
        or len(trailing) < 2
        or len(trailing[0]) != 1
        or not trailing[1].isdigit()
        or trailing[0] != state[:1]
        or int(trailing[1]) != ppid
    ):
        raise OperatorError("playwright_process_state_invalid")

    try:
        candidate_cgroup = _container_cgroup_dir(
            _read_proc_identity_file(f"/proc/{pid}/cgroup"),
            container_id,
        )
    except OperatorError:
        raise OperatorError("playwright_process_state_invalid") from None
    if candidate_cgroup != cgroup_dir:
        raise OperatorError("playwright_process_state_invalid")

    if state.startswith("Z"):
        # A zombie keeps comm/cgroup/ppid but has no executable link; it is
        # counted as a zombie and cannot be a running Node proxy or backend.
        return False

    executable = _read_host_link(f"/proc/{pid}/exe")
    if executable.endswith(" (deleted)"):
        raise OperatorError("playwright_process_state_invalid")
    basename = executable.rsplit("/", 1)[-1]
    if basename == "node":
        return True
    if comm == "MainThread":
        return False
    raise OperatorError("playwright_process_state_invalid")


def _process_snapshot(
    text: str,
    pid1: int,
    *,
    container_id: str,
    cgroup_dir: str,
) -> dict[str, Any]:
    lines = [line for line in text.splitlines() if line.strip()]
    # Docker's `ps` emits a single header row for the non-suppressed `-eo`
    # form; skip at most that one leading header. Any other non-process line
    # is malformed state and must fail closed rather than be silently dropped.
    if lines and lines[0].split() and not lines[0].split()[0].isdigit():
        lines = lines[1:]
    processes = []
    for line in lines:
        fields = line.split()
        # Some container runtimes print process names with embedded spaces;
        # keep the trailing columns as part of the (single) command name.
        if len(fields) < 4:
            raise OperatorError("playwright_process_state_invalid")
        pid_text, ppid_text, state, *name_parts = fields
        name = " ".join(name_parts).strip()
        if (
            not pid_text.isdigit()
            or not ppid_text.isdigit()
            or not state
            or not name
            or len(name) > 128
            or len(state) > 32
        ):
            raise OperatorError("playwright_process_state_invalid")
        processes.append((int(pid_text), int(ppid_text), state, name))
    if not processes or len({pid for pid, _, _, _ in processes}) != len(processes):
        raise OperatorError("playwright_process_state_invalid")
    pid1_matches = [item for item in processes if item[0] == pid1]
    if len(pid1_matches) != 1:
        raise OperatorError("playwright_process_state_invalid")
    zombies = sum(state.startswith("Z") for _, _, state, _ in processes)

    def is_node_process(pid: int, ppid: int, state: str, name: str) -> bool:
        if name not in NODE_PROCESS_COMMS:
            return False
        return _proc_node_identity(
            pid,
            comm=name,
            ppid=ppid,
            state=state,
            cgroup_dir=cgroup_dir,
            container_id=container_id,
        )

    _, pid1_ppid, pid1_state, pid1_name = pid1_matches[0]
    if pid1_name in NODE_PROCESS_COMMS:
        if not is_node_process(pid1, pid1_ppid, pid1_state, pid1_name):
            raise OperatorError("playwright_process_state_invalid")
        proxy_pid = pid1
    elif pid1_name in ("docker-init", "tini", "init"):
        proxies = [
            pid for pid, ppid, state, name in processes
            if ppid == pid1 and is_node_process(pid, ppid, state, name)
        ]
        # Ambiguous proxy selection is ambiguous process state: fail closed
        # rather than guess, so ZARI-822 evidence cannot be fabricated.
        if len(proxies) != 1:
            raise OperatorError("playwright_process_state_invalid")
        proxy_pid = proxies[0]
    else:
        raise OperatorError("playwright_process_state_invalid")
    backend_running = any(
        pid != proxy_pid
        and ppid == proxy_pid
        and is_node_process(pid, ppid, state, name)
        for pid, ppid, state, name in processes
    )
    browser_process_count = sum(
        name == "chromium" or name.startswith("chrome")
        for _, _, _, name in processes
    )
    return {
        "pid1_state": pid1_state,
        "pid1_name": pid1_name,
        "zombie_count": zombies,
        "browser_backend_running": backend_running,
        "browser_process_count": browser_process_count,
        "backend_and_browser_processes_exited": not backend_running and browser_process_count == 0,
    }

def _systemd_properties(text: str, allowed: tuple[str, ...]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator and key in allowed and re.fullmatch(r"[A-Za-z0-9:._+ -]{0,128}", value):
            values[key] = value
    return values


def _release_file_hash(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RELEASE_SOURCE_BYTES:
            raise OperatorError("exporter_source_invalid")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, 64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_RELEASE_SOURCE_BYTES:
                raise OperatorError("exporter_source_too_large")
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _journal_cycles(
    text: str, *, timer_only_policy_enabled: bool = False
) -> list[dict[str, str]]:
    timer_triggers: list[int] = []
    starts: dict[str, list[int]] = {}
    completions: dict[str, int] = {}
    info_markers: dict[str, list[int]] = {}
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        timestamp = record.get("__REALTIME_TIMESTAMP")
        if not isinstance(timestamp, str) or not timestamp.isdigit() or len(timestamp) > 20:
            continue
        timestamp_us = int(timestamp)

        if (
            record.get("_PID") == "1"
            and record.get("UNIT") == OPIK_EXPORTER_TIMER
            and record.get("MESSAGE") in {
                "Timer elapsed.",
                f"{OPIK_EXPORTER_TIMER}: Timer elapsed.",
            }
        ):
            timer_triggers.append(timestamp_us)
            continue

        invocation = record.get("_SYSTEMD_INVOCATION_ID")
        if (
            record.get("_SYSTEMD_UNIT") == OPIK_EXPORTER_SERVICE
            and record.get("SYSLOG_IDENTIFIER") == OPIK_EXPORTER_TIMER_MARKER
            and record.get("MESSAGE") == OPIK_EXPORTER_TIMER_MARKER_MESSAGE
            and record.get("PRIORITY") == "6"
            and isinstance(invocation, str)
            and INVOCATION_RE.fullmatch(invocation)
        ):
            info_markers.setdefault(invocation, []).append(timestamp_us)
            continue

        if record.get("_PID") == "1" and record.get("UNIT") == OPIK_EXPORTER_SERVICE:
            invocation = record.get("INVOCATION_ID")
            if not isinstance(invocation, str) or not INVOCATION_RE.fullmatch(invocation):
                continue
            if record.get("JOB_TYPE") == "start" and "JOB_RESULT" not in record:
                starts.setdefault(invocation, []).append(timestamp_us)
            if record.get("JOB_TYPE") == "start" and record.get("JOB_RESULT") == "done":
                completions[invocation] = max(timestamp_us, completions.get(invocation, 0))
            continue

        if record.get("_SYSTEMD_UNIT") != OPIK_EXPORTER_SERVICE:
            continue
        invocation = record.get("_SYSTEMD_INVOCATION_ID")
        if not isinstance(invocation, str) or not INVOCATION_RE.fullmatch(invocation):
            continue
        if record.get("RESULT") == "success" or (
            record.get("EXIT_CODE") == "exited" and record.get("EXIT_STATUS") == "0"
        ):
            completions[invocation] = max(timestamp_us, completions.get(invocation, 0))

    unique_starts = {
        invocation: timestamps[0]
        for invocation, timestamps in starts.items()
        if len(timestamps) == 1
    }
    starts_by_trigger: dict[int, list[str]] = {}
    triggers_by_start: dict[str, list[int]] = {}
    for invocation, started_at in unique_starts.items():
        # A stale or merely nearby timer event cannot establish this invocation's trigger.
        matched = [
            trigger for trigger in timer_triggers
            if 0 <= started_at - trigger <= MAX_TIMER_TRIGGER_START_DELAY_US
        ]
        triggers_by_start[invocation] = matched
        if len(matched) == 1:
            starts_by_trigger.setdefault(matched[0], []).append(invocation)

    cycles: list[tuple[str, int]] = []
    for invocation, started_at in unique_starts.items():
        matched = triggers_by_start[invocation]
        legacy_timer_evidence = (
            len(matched) == 1
            and len(starts_by_trigger.get(matched[0], [])) == 1
        )
        marker_times = info_markers.get(invocation, [])
        info_timer_evidence = (
            timer_only_policy_enabled
            and len(marker_times) == 1
            and 0 <= marker_times[0] - started_at
            <= MAX_TIMER_TRIGGER_START_DELAY_US
        )
        if (
            not (legacy_timer_evidence or info_timer_evidence)
            or invocation not in completions
        ):
            continue
        completed_at = completions[invocation]
        if completed_at >= started_at:
            cycles.append((invocation, completed_at))
    return [
        {"invocation_id": invocation, "completed_at_us": str(completed_at)}
        for invocation, completed_at in sorted(cycles, key=lambda item: item[1], reverse=True)[:2]
    ]


def _bounded_number(value: Any) -> int | float | None:
    if value is None:
        return None
    if type(value) is int:
        return value if abs(value) < 10**12 else None
    if type(value) is not float or not math.isfinite(value) or abs(value) >= 10**12:
        return None
    return value


def _project_counts(value: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        key: value[key] if value[key] is None else _bounded_number(value[key])
        for key in fields
        if key in value and (value[key] is None or _bounded_number(value[key]) is not None)
    }


def _project_tool_summary(value: Any) -> dict[str, Any]:
    fields = (
        "count", "duration_measured", "duration_seconds_sum", "duration_missing",
        "wait_measured", "wait_seconds_sum", "wait_missing",
    )
    result = _project_counts(value, fields)
    status_counts = value.get("status_counts") if isinstance(value, dict) else None
    if isinstance(status_counts, dict):
        result["status_counts"] = _project_counts(
            {key: item for key, item in status_counts.items() if isinstance(key, str) and SAFE_METRIC_LABEL_RE.fullmatch(key)},
            tuple(key for key in status_counts if isinstance(key, str) and SAFE_METRIC_LABEL_RE.fullmatch(key)),
        )
    return result


def _project_opik_aggregates(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    fields = (
        "message_count", "tool_count", "rejected_message_count", "rejected_tool_count",
        "token_measured", "token_missing", "tokens_complete", "cost_reported_sum",
        "cost_measured", "ttft_measured", "ttft_seconds_sum", "duration_measured",
        "duration_seconds_sum", "tool_duration_seconds_sum", "tool_duration_measured",
        "tool_duration_missing", "tool_wait_seconds_sum", "tool_wait_measured",
        "tool_wait_missing",
    )
    result = _project_counts(value, fields)
    if type(value.get("tokens_complete")) is bool:
        result["tokens_complete"] = value["tokens_complete"]
    result["tokens"] = _project_counts(
        value.get("tokens"), ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
    )
    models = value.get("by_model")
    if isinstance(models, list):
        projected = []
        for item in models[:20]:
            if not isinstance(item, dict):
                continue
            model = item.get("model")
            if not isinstance(model, dict):
                continue
            safe_model = {
                key: model[key]
                for key in ("id", "provider", "variant")
                if isinstance(model.get(key), str) and SAFE_MODEL_LABEL_RE.fullmatch(model[key])
            }
            projected.append({
                "model": safe_model,
                **_project_counts(item, (
                    "message_count", "token_measured", "token_missing", "ttft_measured",
                    "ttft_seconds_sum", "duration_measured", "duration_seconds_sum",
                )),
                "tokens": _project_counts(
                    item.get("tokens"),
                    ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"),
                ),
            })
        result["by_model"] = projected
    for key in ("by_tool_category", "by_tool_status"):
        groups = value.get(key)
        if isinstance(groups, dict):
            result[key] = {
                label: _project_tool_summary(summary)
                for label, summary in list(groups.items())[:32]
                if isinstance(label, str) and SAFE_METRIC_LABEL_RE.fullmatch(label)
            }
    for key in ("tool_status_counts",):
        counts = value.get(key)
        if isinstance(counts, dict):
            result[key] = {
                label: _bounded_number(count)
                for label, count in counts.items()
                if isinstance(label, str) and SAFE_METRIC_LABEL_RE.fullmatch(label)
                and _bounded_number(count) is not None
            }
    return result


def _project_native_usage(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    state = value.get("state")
    if state in ("match", "mismatch", "partial", "unavailable"):
        result["state"] = state
    reason = value.get("reason")
    if isinstance(reason, str) and SAFE_METRIC_LABEL_RE.fullmatch(reason):
        result["reason"] = reason
    for key in ("native_sum", "local_sum", "deltas"):
        projected = _project_counts(
            value.get(key), ("input_tokens", "output_tokens", "cache_read_tokens")
        )
        if projected:
            result[key] = projected
    return result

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

    def exporter_status(self) -> dict[str, Any]:
        """Read only the fixed installed exporter release and its systemd evidence."""
        try:
            releases_path = Path(OPIK_RELEASES_DIR)
            if releases_path.is_symlink() or not releases_path.is_dir():
                raise OperatorError("exporter_release_unavailable")
            releases = releases_path.resolve(strict=True)
            current = Path(OPIK_CURRENT_RELEASE)
            if not current.is_symlink():
                raise OperatorError("exporter_release_unavailable")
            release = current.resolve(strict=True)
            revision = release.name
            if release.parent != releases or not RELEASE_RE.fullmatch(revision):
                raise OperatorError("exporter_release_identity_invalid")
            source = release / "export.py"
            if source.is_symlink() or not source.is_file():
                raise OperatorError("exporter_source_unavailable")
            current_hash = _release_file_hash(source)
            rollback_artifacts = []
            for candidate in releases.iterdir():
                if (
                    candidate.name == revision
                    or not RELEASE_RE.fullmatch(candidate.name)
                    or candidate.is_symlink()
                    or not candidate.is_dir()
                ):
                    continue
                artifact = candidate / "export.py"
                if artifact.is_file() and not artifact.is_symlink():
                    rollback_artifacts.append({
                        "release_ref": f"releases/{candidate.name}",
                        "exporter_sha256": _release_file_hash(artifact),
                        "modified_ns": artifact.stat().st_mtime_ns,
                    })
            rollback_artifacts.sort(key=lambda item: item["modified_ns"], reverse=True)
            rollback_artifacts = [
                {key: value for key, value in item.items() if key != "modified_ns"}
                for item in rollback_artifacts[:8]
            ]
        except OperatorError:
            raise
        except OSError:
            raise OperatorError("exporter_release_unavailable") from None

        service_fields = (
            "ActiveState", "SubState", "UnitFileState", "Result", "ExecMainStatus",
            "ExecMainStartTimestamp", "ExecMainExitTimestamp", "InvocationID",
            "RefuseManualStart", "NeedDaemonReload",
        )
        timer_fields = (
            "ActiveState", "SubState", "UnitFileState", "LastTriggerUSec",
            "NextElapseUSecRealtime", "Triggers",
        )
        service = self._read_systemd_unit(OPIK_EXPORTER_SERVICE, service_fields)
        timer = self._read_systemd_unit(OPIK_EXPORTER_TIMER, timer_fields)
        if not {"ActiveState", "SubState", "Result", "ExecMainStatus"} <= service.keys():
            raise OperatorError("exporter_systemd_state_incomplete")
        if not {"ActiveState", "SubState", "UnitFileState", "LastTriggerUSec"} <= timer.keys():
            raise OperatorError("exporter_systemd_state_incomplete")
        if (
            service.get("RefuseManualStart") != "yes"
            or service.get("NeedDaemonReload") != "no"
            or OPIK_EXPORTER_SERVICE not in timer.get("Triggers", "").split()
        ):
            raise OperatorError("exporter_timer_evidence_unavailable")
        code, stdout, _stderr = self._run(
            [
                JOURNALCTL_EXECUTABLE, "--unit", OPIK_EXPORTER_SERVICE,
                "--unit", OPIK_EXPORTER_TIMER, "--output=json", "--no-pager",
                "--output-fields=" + ",".join(JOURNAL_OUTPUT_FIELDS),
                "-n", str(MAX_JOURNAL_ENTRIES),
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("exporter_journal_unavailable")
        if len(stdout) >= MAX_COMMAND_OUTPUT_BYTES:
            raise OperatorError("exporter_journal_too_large")
        cycles = _journal_cycles(stdout, timer_only_policy_enabled=True)
        return {
            "release_ref": f"releases/{revision}",
            "exporter_sha256": current_hash,
            "rollback_artifacts": rollback_artifacts,
            "service": service,
            "timer": timer,
            "completed_timer_cycles": cycles,
            "two_distinct_cycles_verified": len(cycles) == 2,
        }

    def _read_systemd_unit(self, unit: str, fields: tuple[str, ...]) -> dict[str, str]:
        code, stdout, _stderr = self._run(
            [
                SYSTEMCTL_EXECUTABLE, "show", unit,
                "--property=" + ",".join(fields), "--no-pager",
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("exporter_systemd_unavailable")
        return _systemd_properties(stdout, fields)

    def playwright_process_snapshot(self) -> dict[str, Any]:
        """Return only fixed-target process and pids counters; never mutate the service."""
        code, stdout, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "inspect",
                "--type",
                "container",
                "--format",
                "{{.Name}}|{{.Id}}|{{.State.Status}}|{{.State.Pid}}|{{.HostConfig.Init}}",
                PLAYWRIGHT_CONTAINER_NAME,
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("playwright_telemetry_unavailable")
        fields = stdout.strip().split("|")
        if (
            len(fields) != 5
            or fields[0] != "/" + PLAYWRIGHT_CONTAINER_NAME
            or not re.fullmatch(r"[a-f0-9]{64}", fields[1])
            or fields[3] == ""
            or not fields[3].isdigit()
            or fields[4] not in ("true", "false", "<nil>")
        ):
            raise OperatorError("playwright_container_identity_invalid")
        container_id, status, pid_text, init_value = fields[1:]
        if status != "running" or int(pid_text) < 1:
            raise OperatorError("playwright_container_not_running")

        cgroup = _container_cgroup_dir(
            _read_host_file(f"/proc/{pid_text}/cgroup"),
            container_id,
        )
        try:
            pids_current = int(_read_host_file(cgroup + "/pids.current").strip())
            pids_max_text = _read_host_file(cgroup + "/pids.max").strip()
            pids_max: int | str = "max" if pids_max_text == "max" else int(pids_max_text)
        except ValueError:
            raise OperatorError("playwright_cgroup_state_invalid") from None
        if (
            pids_current < 0
            or (isinstance(pids_max, int) and (pids_max < 1 or pids_current > pids_max))
        ):
            raise OperatorError("playwright_cgroup_state_invalid")

        code, process_text, _stderr = self._run(
            [
                DOCKER_EXECUTABLE,
                "top",
                PLAYWRIGHT_CONTAINER_NAME,
                "-eo",
                "pid,ppid,stat,comm",
            ],
            self.timeout_seconds,
        )
        if code != 0:
            raise OperatorError("playwright_telemetry_unavailable")
        processes = _process_snapshot(
            process_text,
            int(pid_text),
            container_id=container_id,
            cgroup_dir=cgroup,
        )
        return {
            "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "target": {
                "service_uuid": PLAYWRIGHT_SERVICE_UUID,
                "sub_app_uuid": PLAYWRIGHT_SUB_APP_UUID,
                "container_name": PLAYWRIGHT_CONTAINER_NAME,
            },
            "container_running": True,
            "init_enabled": init_value == "true",
            "pid1": {"name": processes["pid1_name"], "state": processes["pid1_state"]},
            "pids_current": pids_current,
            "pids_max": pids_max,
            "zombie_count": processes["zombie_count"],
            "browser_backend_running": processes["browser_backend_running"],
            "browser_process_count": processes["browser_process_count"],
            "backend_and_browser_processes_exited": processes["backend_and_browser_processes_exited"],
        }

    def opik_trace_readback(self, issue_id: Any, run_id: Any) -> dict[str, Any]:
        """Read one exact lifecycle trace and return aggregate fields only."""
        if (
            not isinstance(issue_id, str) or not UUID_RE.fullmatch(issue_id)
            or not isinstance(run_id, str) or not UUID_RE.fullmatch(run_id)
        ):
            raise ScopeDenied()
        url = (
            OPIK_PRIVATE_API + "/traces/" + urllib.parse.quote(run_id, safe="")
            + "?truncate=true&strip_attachments=true"
        )
        status, _headers, body = self._request(
            url,
            {"Accept": "application/json"},
            None,
            self.timeout_seconds,
        )
        if status == 404:
            raise OperatorError("trace_not_found")
        if status != 200:
            raise OperatorError("opik_read_failed")
        try:
            trace = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise OperatorError("opik_response_invalid") from None
        metadata = trace.get("metadata") if isinstance(trace, dict) else None
        if (
            not isinstance(trace, dict)
            or trace.get("id") != run_id
            or trace.get("project_id") != OPIK_PROJECT_ID
            or trace.get("thread_id") != issue_id
            or not isinstance(metadata, dict)
            or metadata.get("source_issue_id") != issue_id
            or metadata.get("source_run_id") != run_id
            or metadata.get("payload_exported") is not False
        ):
            raise OperatorError("trace_identity_mismatch")
        result: dict[str, Any] = {
            "trace_id": run_id,
            "project_id": OPIK_PROJECT_ID,
            "issue_id": issue_id,
            "run_id": run_id,
            "metadata": {
                "source_issue_id": issue_id,
                "source_run_id": run_id,
                "payload_exported": False,
                "opencode_aggregates": _project_opik_aggregates(metadata.get("opencode_aggregates")),
                "opencode_native_usage": _project_native_usage(metadata.get("opencode_native_usage")),
            },
        }
        for key in ("agent_id", "runtime_id"):
            value = metadata.get(key)
            if isinstance(value, str) and UUID_RE.fullmatch(value):
                result["metadata"][key] = value
        if isinstance(metadata.get("run_status"), str) and metadata["run_status"] in (
            "completed", "failed", "cancelled",
        ):
            result["metadata"]["run_status"] = metadata["run_status"]
        state = metadata.get("opencode_reader_state")
        if isinstance(state, str) and SAFE_METRIC_LABEL_RE.fullmatch(state):
            result["metadata"]["opencode_reader_state"] = state
        for key in ("opencode_session_reuse_observed",):
            if type(metadata.get(key)) is bool:
                result["metadata"][key] = metadata[key]
        for key in ("opencode_out_of_bounds_messages", "opencode_enrichment_version"):
            value = metadata.get(key)
            if type(value) is int and 0 <= value < 10**9:
                result["metadata"][key] = value
        reasons = metadata.get("opencode_reader_reasons")
        if isinstance(reasons, list):
            result["metadata"]["opencode_reader_reasons"] = [
                reason for reason in reasons[:8]
                if isinstance(reason, str) and SAFE_METRIC_LABEL_RE.fullmatch(reason)
            ]
        for key in ("start_time", "end_time"):
            value = trace.get(key)
            if isinstance(value, str) and len(value) <= 40 and re.fullmatch(r"[0-9TZ:.-]+", value):
                result[key] = value
        return result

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

EXPORTER_TOOL_DEFINITIONS = (
    {
        "name": "host_opik_exporter_status",
        "description": (
            "Read-only status of the fixed host-installed Multica Opik exporter: "
            "installed release and source hash, fixed systemd service/timer state, "
            "up to two distinct successful service invocations, and retained "
            "release references. No host target or command is caller-selectable."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
)

OPIK_TOOL_DEFINITIONS = (
    {
        "name": "opik_run_trace_readback",
        "description": (
            "Read one lifecycle trace by exact native issue and run UUID from the "
            "fixed Żar i Szlif Opik project. Verifies all identity fields and "
            "returns allowlisted aggregates only; prompts, outputs, tags and "
            "unrelated trace fields are never returned."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "issue_id": {"type": "string", "pattern": UUID_RE.pattern},
                "run_id": {"type": "string", "pattern": UUID_RE.pattern},
            },
            "required": ["issue_id", "run_id"],
            "additionalProperties": False,
        },
    },
)

PLAYWRIGHT_TOOL_DEFINITIONS = (
    {
        "name": "playwright_process_snapshot",
        "description": (
            "Timestamped, read-only process snapshot for the exact Playwright MCP "
            "service and sub-app. Reports container/init/PID-1 state, cgroup "
            "pids.current/pids.max, zombie count, and whether the backend and "
            "Chromium processes are currently absent. Use after a controlled idle "
            "stop; this snapshot does not itself prove an idle-stop event. No input."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
)

SURFACE_TOOL_DEFINITIONS = {
    LEGACY_SURFACE: TOOL_DEFINITIONS,
    EXPORTER_SURFACE: EXPORTER_TOOL_DEFINITIONS,
    OPIK_SURFACE: OPIK_TOOL_DEFINITIONS,
    PLAYWRIGHT_SURFACE: PLAYWRIGHT_TOOL_DEFINITIONS,
}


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


def handle_message(
    message: Any, operator: ToolSurface, surface: str = LEGACY_SURFACE
) -> dict[str, Any] | None:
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
        return _response(request_id, {"tools": list(SURFACE_TOOL_DEFINITIONS.get(surface, ()))})
    if method == "tools/call":
        return _call_tool(request_id, message.get("params"), operator, surface)
    if method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        return _response(request_id, {key: []})
    return _error(request_id, -32601, "Method not found")


def _call_tool(
    request_id: Any,
    params: Any,
    operator: ToolSurface,
    surface: str = LEGACY_SURFACE,
) -> dict[str, Any]:
    if not isinstance(params, dict):
        return _error(request_id, -32602, "Invalid params")
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        return _error(request_id, -32602, "Invalid params")
    allowed = {tool["name"] for tool in SURFACE_TOOL_DEFINITIONS.get(surface, ())}
    if name not in allowed:
        return _error(request_id, -32602, "Unknown tool")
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
        elif name == "host_opik_exporter_status":
            if arguments:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.exporter_status()
        elif name == "opik_run_trace_readback":
            if set(arguments) != {"issue_id", "run_id"}:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.opik_trace_readback(arguments["issue_id"], arguments["run_id"])
        elif name == "playwright_process_snapshot":
            if arguments:
                return _error(request_id, -32602, "Invalid params")
            payload = operator.playwright_process_snapshot()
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


def serve(
    stdin: IO[bytes],
    stdout: IO[bytes],
    operator: ToolSurface,
    surface: str = LEGACY_SURFACE,
) -> None:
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
        response = handle_message(message, operator, surface)
        if response is not None:
            _write(stdout, response)


def main() -> int:
    surface = SURFACE_ALIASES.get(os.path.basename(sys.argv[0]), LEGACY_SURFACE)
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
        surface,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
