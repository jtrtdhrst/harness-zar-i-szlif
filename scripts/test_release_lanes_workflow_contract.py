import unittest
from pathlib import Path


class ReleaseLanesWorkflowContractTests(unittest.TestCase):
    def test_git_app_release_job_has_real_deploy_path(self):
        wf = Path('.github/workflows/release-lanes-policy.yml').read_text()
        # Existing native workflow contains the git-app release job.
        self.assertIn('git-app-release:', wf)
        # Environment must be provisioned by COO; do not claim protected when absent.
        self.assertNotIn('environment: harness-native-release', wf)
        # Bounded to the two held apps only.
        self.assertIn('github-ops-mcp', wf)
        self.assertIn('multica-mcp', wf)
        # Main-only / exact ref context enforced.
        self.assertIn("test \"$GITHUB_REF\" = 'refs/heads/main'", wf)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"', wf)
        # Actual deploy path is reachable (mode is selectable, not plan-only).
        self.assertIn('default: plan', wf)
        self.assertIn('- deploy', wf)
        self.assertIn('python3 scripts/harness_native_delivery.py git-app-release --mode "$MODE"', wf)
        # Fail-closed prerequisites.
        self.assertIn('test -n "$REQUEST_PATH" && test -n "$GRANT_PATH"', wf)
        # No unguarded webhook / no push trigger for deploy job.
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.service != ''", wf)


if __name__ == '__main__':
    unittest.main()
