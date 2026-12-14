"""Fail-closed checks for the dormant Ubuntu HE diagnostics policy contract.

This module validates policy fixtures only. It does not connect to SSH, execute
host commands, provision credentials, or grant maintenance authority.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

POLICY_PATH = Path(__file__).with_name("ubuntu-he-diagnostics-policy.json")
EXPECTED_OPERATIONS = {
    "host.disk_usage": "df -P /",
    "host.memory_usage": "free -b",
    "host.uptime": "uptime -p",
}
EXPECTED_COMMAND_PATTERNS = ["^df -P /$", "^free -b$", "^uptime -p$"]
SECRET_KEY = re.compile(r"password|secret|token|api[_-]?key|private[_-]?key|credential", re.I)
SECRET_TEXT = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*|"
    r"(gh[pousr]_[A-Za-z0-9_]{8,})|"
    r"((?:password|secret|token|api[_-]?key)\s*[:=]\s*)[^\s,;]+"
)


class PolicyError(ValueError):
    """The role policy is incomplete, widened, or malformed."""


def load_policy(path: Path = POLICY_PATH) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError("policy_unreadable") from exc
    validate_policy(value)
    return value


def validate_policy(policy: dict[str, Any]) -> None:
    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        raise PolicyError("unsupported_schema")
    scope = policy.get("scope", {})
    if scope != {
        "repository": "jtrtdhrst/harness-zar-i-szlif",
        "component": "ubuntu-mcp",
        "coolify_uuid": "lcnjb3vreec7saihkhan6akh",
        "role": "harness-engineer",
    }:
        raise PolicyError("scope_mismatch")
    principal = policy.get("principal", {})
    if (principal.get("proposed_unix_user") != "harness-he-diagnostics"
            or principal.get("non_root_required") is not True
            or principal.get("sudo_allowed") is not False
            or type(principal.get("minimum_uid")) is not int
            or principal["minimum_uid"] < 1000):
        raise PolicyError("principal_not_least_privilege")
    auth = policy.get("authentication", {})
    if (auth.get("binding") != "dedicated-role-instance"
            or auth.get("credential_source") != "native-role-local-secret-projection"
            or any(auth.get(k) is not False for k in (
                "allow_shared_bridge_token",
                "allow_operator_ssh_key",
                "allow_cross_role_fallback",
            ))):
        raise PolicyError("authentication_not_role_bound")
    manager = policy.get("ssh_manager", {})
    if (manager.get("mode") != "restricted"
            or manager.get("allowed_command_patterns") != EXPECTED_COMMAND_PATTERNS
            or manager.get("enabled_tools") != ["ssh_list_servers", "ssh_execute"]
            or not {"ssh_execute_sudo", "ssh_upload", "ssh_download", "ssh_sync",
                    "ssh_tunnel", "ssh_tail", "ssh_key_manage"}.issubset(
                        set(manager.get("disabled_tools", []))
                    )):
        raise PolicyError("ssh_manager_scope_widened")
    if policy.get("operations") != EXPECTED_OPERATIONS:
        raise PolicyError("operation_allowlist_changed")
    maintenance = policy.get("maintenance", {})
    if maintenance.get("enabled") is not False or maintenance.get("default_deny") is not True:
        raise PolicyError("maintenance_must_fail_closed")
    audit = policy.get("audit", {})
    if (audit.get("required") is not True
            or audit.get("sink") != "/audit/harness-he-diagnostics.jsonl"
            or audit.get("scope") != "dedicated-role-instance"
            or audit.get("redact_before_persist") is not True
            or audit.get("secret_values_allowed") is not False
            or type(audit.get("max_record_bytes")) is not int
            or audit["max_record_bytes"] > 4096):
        raise PolicyError("audit_contract_unsafe")
    rollback = policy.get("rollback", {})
    if any(rollback.get(k) is not True for k in (
        "requires_exact_prior_profile_digest",
        "requires_independent_approval",
        "disable_only_dedicated_role_instance",
        "must_not_restart_healthy_shared_services",
    )):
        raise PolicyError("rollback_contract_incomplete")


def authorize_operation(operation_id: str, command: str) -> bool:
    """Return true only for an exact, fixed diagnostic operation pair."""
    return EXPECTED_OPERATIONS.get(operation_id) == command


def redact_audit_record(record: dict[str, Any], *, max_bytes: int = 4096) -> dict[str, Any]:
    """Redact secret-named fields and common credential strings before logging."""
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                str(key): "[REDACTED]" if SECRET_KEY.search(str(key)) else clean(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, str):
            return SECRET_TEXT.sub(lambda match: (match.group(1) or "") + "[REDACTED]", value)[:2048]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return "[OMITTED]"

    safe = clean(record)
    encoded = json.dumps(safe, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > max_bytes:
        raise PolicyError("audit_record_too_large")
    return safe
