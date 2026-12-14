import copy
import re
import unittest

from policy_contract import (
    EXPECTED_OPERATIONS,
    EXPECTED_COMMAND_PATTERNS,
    PolicyError,
    authorize_operation,
    load_policy,
    redact_audit_record,
    validate_policy,
)


class PolicyContractTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy()

    def test_checked_in_policy_is_valid_and_dormant(self):
        validate_policy(self.policy)
        self.assertFalse(self.policy["maintenance"]["enabled"])
        self.assertTrue(self.policy["maintenance"]["default_deny"])

    def test_only_exact_fixed_diagnostic_commands_are_allowed(self):
        for operation_id, command in EXPECTED_OPERATIONS.items():
            with self.subTest(operation=operation_id):
                self.assertTrue(authorize_operation(operation_id, command))
        for operation_id, command in (
            ("host.disk_usage", "df -P /; id"),
            ("host.memory_usage", "free -b && cat /etc/shadow"),
            ("host.uptime", "uptime -p $(id)"),
            ("host.logs", "journalctl --no-pager"),
            ("host.disk_usage", "df -P /srv"),
            ("host.uptime", "uptime -p\nwhoami"),
        ):
            with self.subTest(command=command):
                self.assertFalse(authorize_operation(operation_id, command))

    def test_manager_patterns_are_anchored_and_accept_only_fixed_commands(self):
        for pattern, command in zip(EXPECTED_COMMAND_PATTERNS, EXPECTED_OPERATIONS.values()):
            with self.subTest(pattern=pattern):
                self.assertTrue(re.fullmatch(pattern, command))
                self.assertFalse(re.fullmatch(pattern, command + "; id"))

    def test_role_or_credential_scope_widening_fails_closed(self):
        mutations = (
            ("principal", "sudo_allowed", True),
            ("principal", "non_root_required", False),
            ("principal", "minimum_uid", 999),
            ("authentication", "allow_shared_bridge_token", True),
            ("authentication", "allow_operator_ssh_key", True),
            ("authentication", "allow_cross_role_fallback", True),
            ("ssh_manager", "mode", "unrestricted"),
            ("maintenance", "enabled", True),
            ("audit", "redact_before_persist", False),
            ("rollback", "requires_independent_approval", False),
        )
        for section, key, value in mutations:
            candidate = copy.deepcopy(self.policy)
            candidate[section][key] = value
            with self.subTest(section=section, key=key):
                with self.assertRaises(PolicyError):
                    validate_policy(candidate)

    def test_tool_allowlist_cannot_include_transfer_or_privileged_tools(self):
        candidate = copy.deepcopy(self.policy)
        candidate["ssh_manager"]["enabled_tools"].append("ssh_upload")
        with self.assertRaisesRegex(PolicyError, "ssh_manager_scope_widened"):
            validate_policy(candidate)

    def test_new_or_changed_operation_requires_explicit_reviewed_allowlist(self):
        candidate = copy.deepcopy(self.policy)
        candidate["operations"]["host.processes"] = "ps aux"
        with self.assertRaisesRegex(PolicyError, "operation_allowlist_changed"):
            validate_policy(candidate)

    def test_audit_redaction_happens_before_size_check(self):
        record = {
            "operation_id": "host.uptime",
            "token": "secret-value",
            "details": ["Bearer not-a-secret-demo-value", "password=hunter2"],
        }
        redacted = redact_audit_record(record)
        serialized = str(redacted)
        for secret in ("secret-value", "not-a-secret-demo-value", "hunter2"):
            self.assertNotIn(secret, serialized)
        self.assertIn("[REDACTED]", serialized)

    def test_oversized_audit_record_is_rejected(self):
        with self.assertRaisesRegex(PolicyError, "audit_record_too_large"):
            redact_audit_record({"message": "x" * 100}, max_bytes=32)


if __name__ == "__main__":
    unittest.main()
