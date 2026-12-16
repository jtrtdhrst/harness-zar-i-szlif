import unittest
from pathlib import Path


class Zari546McpImageReleaseWorkflowContractTests(unittest.TestCase):
    def test_mcp_image_release_job_is_bounded_and_fail_closed(self):
        wf = Path('.github/workflows/release-lanes-policy.yml').read_text()
        # Bounded job exists.
        self.assertIn('mcp-image-release:', wf)
        self.assertIn('environment: harness-native-release', wf)
        # Exact allowlist: the six image-only MCP services only.
        for svc in ['emailens-mcp', 'mantic-mcp', 'plasmic-mcp', 'playwright-mcp', 'supabase-mcp', 'ubuntu-mcp']:
            self.assertIn(svc, wf)
        # Must not widen to git-app or blanket services.
        self.assertNotIn('github-ops-mcp', wf.split('mcp-image-release:')[1].split('validate-release-lanes:')[0])
        self.assertNotIn('multica-mcp', wf.split('mcp-image-release:')[1].split('validate-release-lanes:')[0])
        # Main-only / exact ref context enforced.
        self.assertIn("test \"$GITHUB_REF\" = 'refs/heads/main'", wf)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"', wf)
        # Explicit service + exact source/base SHA required.
        self.assertIn('[[ "$SOURCE_SHA" =~ ^[a-f0-9]{40}$ ]]', wf)
        self.assertIn('[[ "$BASE_SHA" =~ ^[a-f0-9]{40}$ ]]', wf)
        # Deploy is selectable but never automatic; plan is default.
        self.assertIn('default: plan', wf)
        self.assertIn('- deploy', wf)
        # Emits canonical host command for existing per-service admission-gated delivery (no new daemon/timer).
        self.assertIn('CANONICAL_HOST_COMMAND=python3 scripts/harness_native_delivery.py --mode', wf)
        self.assertIn('--service', wf)
        self.assertIn('--source-sha', wf)
        self.assertIn('--base-sha', wf)
        self.assertIn('--artifact-dir', wf)
        self.assertIn('--attestation-key', wf)
        # Split dispatch/gate from host execution: gate validates inputs only.
        self.assertIn('this GitHub-hosted gate only validates bounded inputs', wf)
        # Fail-closed prerequisites.
        self.assertIn('test -n "$ARTIFACT_DIR" && test -n "$ATTESTATION_KEY"', wf)
        # No unguarded webhook / no push trigger for deploy job.
        block = wf.split('mcp-image-release:')[1].split('validate-release-lanes:')[0]
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.service != ''", block)
        self.assertNotIn('push:', block)
        # No blanket auto-deploy.
        self.assertNotIn('auto_main', block.lower().replace('auto_main_digest', ''))


if __name__ == '__main__':
    unittest.main()
