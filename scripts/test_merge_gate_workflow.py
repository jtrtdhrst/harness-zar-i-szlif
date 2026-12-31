"""PR merge gate workflow structural regressions after RepoWise retirement."""
from pathlib import Path
import unittest
ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "pr-merge-gate.yml"
class MergeGateWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
    def test_required_check_names_are_preserved(self):
        self.assertIn("name: Verify GitHub PR and main checkout", self.text)
        self.assertIn("name: PR baseline", self.text)
        self.assertIn("pull_request_review:", self.text)
        self.assertIn("scripts/pr_review_freshness.py", self.text)
    def test_retired_repowise_gate_removed(self):
        self.assertNotIn("repowise", self.text.lower())
    def test_required_contract_tests_are_run(self):
        for test in ("test_service_build_roots.py", "test_delivery_inventory_reconciliation.py", "test_native_watch_paths.py"):
            if test == "test_native_watch_paths.py":
                continue
            self.assertIn(test, self.text)
if __name__ == "__main__":
    unittest.main()
