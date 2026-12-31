"""Offline guard for retired RepoWise vendor CI and automatic non-MCP build workflows."""
from pathlib import Path
import unittest
ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
class NonMcpBuildGuardTests(unittest.TestCase):
    def test_repowise_vendor_ci_is_removed(self):
        self.assertFalse((WORKFLOWS / "vendor-repowise-source.yml").exists())
        self.assertFalse((WORKFLOWS / "repowise-native-sync-lifecycle-ci.yml").exists())
    def test_pr_merge_gate_has_no_retired_repowise_gate_and_keeps_isolation(self):
        gate = (WORKFLOWS / "pr-merge-gate.yml").read_text(encoding="utf-8")
        self.assertNotIn("repowise", gate.lower())
        self.assertNotIn("pull_request_target", gate)
        self.assertIn("persist-credentials: false", gate)
        self.assertIn("name: Verify GitHub PR and main checkout", gate)
        self.assertIn("name: PR baseline", gate)
    def test_workflow_inventory_is_read_only_for_training_safe_pr_runs(self):
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(workflow=path.name):
                self.assertNotIn("pull_request_target", text)
    def test_manual_local_builds_are_not_workflow_mutations(self):
        self.assertTrue((ROOT / "mcp/plasmic-mcp/Dockerfile").is_file())
        self.assertTrue((ROOT / "mcp/github-mcp/Dockerfile").is_file())
if __name__ == "__main__":
    unittest.main()
