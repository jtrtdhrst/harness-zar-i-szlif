#!/usr/bin/env python3
"""Verify the root-owned Product-only GitHub grant scope."""
import runpy
import unittest
from pathlib import Path

SRC = Path(__file__).with_name("multica-zar-github-app-refresh.py")


class ScopedMcpWriter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = runpy.run_path(str(SRC))

    def test_no_agent_token_projection(self):
        for name in ("AGENT_BINDINGS", "project_scoped_agent_grants", "_write_agent_environment"):
            self.assertNotIn(name, self.mod)

    def test_product_only_and_no_review_release_admin_escalation(self):
        m = self.mod
        role = "implementer-mcp-product"
        self.assertEqual(m["ROLE_REPOS"][role], (m["REPOS"][1],))
        self.assertEqual(m["ROLE_REPO_NAMES"][role], (m["REPO_NAMES"][1],))
        expected = dict(m["ROLE_PERMISSIONS"]["implementer-product"])
        expected.pop("workflows")
        self.assertEqual(m["ROLE_PERMISSIONS"][role], expected)
        self.assertNotIn("workflows", m["ROLE_PERMISSIONS"][role])
        self.assertNotIn("administration", m["ROLE_PERMISSIONS"][role])
        self.assertNotIn("deployments", m["ROLE_PERMISSIONS"][role])
        self.assertNotIn(m["REPOS"][0], m["ROLE_REPOS"][role])
        self.assertNotIn("AGENT_BINDINGS", m)

    def test_source_profile_forwarding_matches_rotator_and_denies_foreign_repo(self):
        # Source-only contract: do not inspect native agent.env, install a token,
        # or imply that production forwarding is already enabled.
        # ZARI-471 rework: mcp-engineer/ui-qa full profiles were replaced by
        # model-preserving compression overlays (a whole-file install would
        # revert the live Muse model to Luna). The forwarding contract now
        # lives in the live profiles, which the overlay route preserves
        # byte-for-byte; the source tree must carry no forwarding/model keys
        # and no full-file profile for these roles.
        profiles = Path(__file__).resolve().parents[1] / "runtime" / "hermes-profiles"
        self.assertFalse((profiles / "mcp-engineer.config.yaml").exists())
        self.assertFalse((profiles / "ui-qa.config.yaml").exists())
        mcp_text = (profiles / "mcp-engineer-compression-overlay.yaml").read_text()
        ui_text = (profiles / "ui-qa-compression-overlay.yaml").read_text()
        for text in (mcp_text, ui_text):
            self.assertNotIn("docker_forward_env", text)
            self.assertNotIn("docker_env", text)
            self.assertNotIn("GH_TOKEN", text)
            self.assertNotIn("GIT_AUTHOR_", text)
            self.assertNotIn("GIT_COMMITTER_", text)
            self.assertNotIn("openai-codex", text)
            self.assertNotIn("gpt-6-luna", text.split("container_memory")[0]
                             if "container_memory" in text else text)
        for marker in ("ghs_", "ghp_", "gho_", "ghu_", "ghr_", "github_pat_"):
            self.assertNotIn(marker, mcp_text.lower())
            self.assertNotIn(marker, ui_text.lower())
        self.assertNotIn("GH_TOKEN:", mcp_text)
        self.assertNotIn("GITHUB_TOKEN:", mcp_text)

    def test_owner_github_ops_credentials_stay_out_of_agent_surfaces(self):
        project = (Path(__file__).with_name('github-ops-token-project.py')).read_text()
        self.assertIn('/etc/github-ops-mcp/reader', project)
        self.assertIn('token.json', project)
        self.assertIn('/var/lib/docker/volumes/', project)
        for forbidden in ('/srv/multica-zar/.hermes', 'profiles/', 'MULTICA_AGENT', 'TERMINAL_DOCKER', 'custom_env'):
            self.assertNotIn(forbidden, project)
        role_env = (Path(__file__).with_name('role_env_projector.py')).read_text()
        for forbidden in ('GITHUB_TOKEN', 'GITHUB_OPS_CALLER_TOKEN', 'GH_TOKEN', 'github-ops', 'BGH'):
            self.assertNotIn(forbidden, role_env)

if __name__ == "__main__":
    unittest.main()
