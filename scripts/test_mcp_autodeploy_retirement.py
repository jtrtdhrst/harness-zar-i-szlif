"""Offline contract tests for the source-managed legacy timer retirement."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "ops" / "systemd" / "mcp-autodeploy-retirement.json"
RUNBOOK = ROOT / "ops" / "harness" / "INSTALL-RUNBOOK.md"


class McpAutodeployRetirementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = json.loads(POLICY.read_text(encoding="utf-8"))
        cls.runbook = RUNBOOK.read_text(encoding="utf-8")

    def test_declares_only_the_exact_timer_as_masked(self):
        policy = self.policy
        self.assertEqual(policy["schema_version"], 1)
        self.assertEqual(policy["target_unit"], "mcp-autodeploy.timer")
        self.assertEqual(policy["target_path"], "/etc/systemd/system/mcp-autodeploy.timer")
        self.assertEqual(policy["desired_state"], "masked")
        self.assertEqual(policy["service_unit_unchanged"], "mcp-autodeploy.service")
        self.assertEqual(
            policy["apply"][0],
            ["validate-regular-file-no-symlink", "/etc/systemd/system/mcp-autodeploy.timer"],
        )
        self.assertIn("backup-and-verify-sha256", policy["apply"][1][0])
        self.assertIn("atomic-rename-to-same-directory", policy["apply"][3][0])
        self.assertEqual(policy["apply"][4], ["systemctl", "mask", "--force", "mcp-autodeploy.timer"])
        self.assertEqual(policy["apply"][-1], ["systemctl", "daemon-reload"])
        self.assertEqual(len(policy["failure_recovery"]), 4)
        self.assertTrue(any("Never activate" in item for item in policy["failure_recovery"]))
        self.assertTrue(any("exact target is /dev/null" in item for item in policy["failure_recovery"]))
        self.assertTrue(any("SHA-256 equal to the recorded backup" in item for item in policy["failure_recovery"]))

    def test_rollback_restores_exact_timer_without_reactivating_it(self):
        self.assertEqual(
            self.policy["rollback"],
            [
                ["systemctl", "unmask", "mcp-autodeploy.timer"],
                ["restore-backed-up-timer-atomically-and-verify-sha256", "/etc/systemd/system/mcp-autodeploy.timer"],
                ["systemctl", "daemon-reload"],
                ["verify-disabled-and-inactive", "mcp-autodeploy.timer"],
            ],
        )
        self.assertIn("/var/lib/mcp-autodeploy-retirement/backups/timer.before", self.runbook)
        self.assertIn("mv /etc/systemd/system/mcp-autodeploy.timer", self.runbook)
        self.assertIn("cmp /var/lib/mcp-autodeploy-retirement/backups/timer.before /etc/systemd/system/mcp-autodeploy.timer", self.runbook)
        self.assertIn("re-enabling it requires\nseparate explicit authorization", self.runbook)
        self.assertNotIn("systemctl enable --now mcp-autodeploy.timer", self.runbook)

    def test_negative_scope_preserves_service_other_timers_and_deployments(self):
        policy = self.policy
        self.assertEqual(
            set(policy["unmodified_timers"]),
            {
                "zis-ci-image-retention.timer",
                "repowise-freshness-check.timer",
                "repowise-github-sync.timer",
                "multica-opik-export.timer",
            },
        )
        serialized = json.dumps(policy)
        for forbidden in (
            "disable --now mcp-autodeploy.service",
            "mask --force mcp-autodeploy.service",
            "docker",
            "coolify",
            "compose",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, serialized)
        self.assertIn("remains installed and unchanged", self.runbook)
        self.assertIn("They do not stop MCP services", self.runbook)
        self.assertIn("Compose/Coolify", self.runbook)
        self.assertIn("including backup, Opik, and RepoWise timers", self.runbook)

    def test_guarded_recovery_and_negative_path_require_exact_source(self):
        for required in (
            "test ! -L /etc/systemd/system",
            "test ! -L /etc/systemd/system/mcp-autodeploy.timer",
            "test ! -e /etc/systemd/system/.mcp-autodeploy.timer.retirement && test ! -L",
            "SHA-256 matches\nthe recorded backup",
            "unlink /etc/systemd/system/mcp-autodeploy.timer",
            "systemctl mask --force mcp-autodeploy.timer",
            "do not retry unchanged",
            "test ! -e /etc/systemd/system/.mcp-autodeploy.timer.restore",
            "SHA-256 matches",
            "anything else, stop for operator investigation",
            "remains disabled and inactive",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.runbook)

    def test_operator_runbook_requires_readback_and_keeps_hold(self):
        for required in (
            "systemctl show mcp-autodeploy.timer",
            "UnitFileState=masked",
            "ActiveState=inactive",
            "systemctl show mcp-autodeploy.service",
            "retain the per-UUID release HOLD",
            "not an installation or release receipt",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.runbook)


if __name__ == "__main__":
    unittest.main()
