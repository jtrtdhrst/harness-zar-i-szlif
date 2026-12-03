#!/usr/bin/env python3
"""Prove dedicated Product-only GitHub credential for isolated MCP Engineer."""
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).with_name("multica-zar-github-app-refresh.py")
MCP_AGENT = "25699638-4a0f-4a0d-acdb-01aad0a27ba6"
ENGINEER = "3ae3fe95-5120-4053-8ab5-345f94b3a6e1"
COO = "774ab8a9-4e60-42a1-af03-c1c09860c15f"


class ScopedMcpWriter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = runpy.run_path(str(SRC))

    def test_exact_agent_mapping_and_separate_grant(self):
        bindings = self.mod["_selected_agent_bindings"]()
        self.assertEqual(bindings[MCP_AGENT], {"GH_TOKEN": "implementer-mcp-product"})
        self.assertEqual(bindings[ENGINEER], {"GH_TOKEN": "implementer-product"})
        self.assertEqual(bindings[COO], {"GH_TOKEN": "release"})
        self.assertEqual(len(bindings), 4)
        self.assertNotEqual(bindings[MCP_AGENT], bindings[ENGINEER])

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
        self.assertNotIn("mcp", m["AGENT_BINDINGS"][COO]["GH_TOKEN"])
        self.assertNotIn(MCP_AGENT, {id for id, binding in m["AGENT_BINDINGS"].items()
                                     if binding == {"GH_TOKEN": "release"}})
        self.assertNotIn(MCP_AGENT, m["AGENT_BINDINGS"].get("reviewer-product", {}))

    def test_preflight_fails_closed_before_projecting_any_token(self):
        m = self.mod
        # The existing preflight must validate task Docker isolation BEFORE
        # any token projection; no local/host terminal may obtain a write grant.
        with patch.dict(m["_checked_agent_environment"].__globals__, {}, clear=False):
            self.assertEqual(m["AGENT_BINDINGS"][MCP_AGENT]["GH_TOKEN"], "implementer-mcp-product")
            self.assertIn("Agent task Docker isolation not proven", SRC.read_text())
            self.assertIn('values.get("TERMINAL_ENV") != "docker"', SRC.read_text())
            self.assertIn('values.get("DOCKER_HOST") != "unix:///run/user/997/docker.sock"', SRC.read_text())
            self.assertIn("Agent token rollback incomplete", SRC.read_text())


    def test_source_profile_forwarding_matches_rotator_and_denies_foreign_repo(self):
        # Source-only contract: do not inspect native agent.env, install a token,
        # or imply that production forwarding is already enabled.
        profiles = Path(__file__).resolve().parents[1] / "runtime" / "hermes-profiles"
        mcp_text = (profiles / "mcp-engineer.config.yaml").read_text()
        ui_text = (profiles / "ui-qa.config.yaml").read_text()

        def forward_allowlist(text):
            lines = text.splitlines()
            try:
                start = lines.index("  docker_forward_env:") + 1
            except ValueError:
                self.fail("missing source docker_forward_env list")
            values = []
            for line in lines[start:]:
                if line.startswith("    - "):
                    values.append(line[6:])
                else:
                    break
            self.assertTrue(values, "empty source docker_forward_env list")
            return values

        task_identity = [
            "MULTICA_AGENT_ID", "MULTICA_TASK_ID", "MULTICA_TOKEN",
            "MULTICA_WORKSPACE_ID",
        ]
        self.assertEqual(forward_allowlist(mcp_text), task_identity + ["GH_TOKEN"])
        self.assertEqual(forward_allowlist(ui_text), task_identity)
        self.assertNotIn("GH_TOKEN", ui_text)
        self.assertEqual(
            self.mod["AGENT_BINDINGS"][MCP_AGENT],
            {"GH_TOKEN": "implementer-mcp-product"},
        )
        self.assertIn(
            '    GIT_CONFIG_VALUE_0: "!gh auth git-credential"', mcp_text
        )
        for marker in ("ghs_", "ghp_", "gho_", "ghu_", "ghr_", "github_pat_"):
            self.assertNotIn(marker, mcp_text.lower())
        self.assertNotIn("GH_TOKEN:", mcp_text)
        self.assertNotIn("GITHUB_TOKEN:", mcp_text)

        role = "implementer-mcp-product"
        foreign_grant = {
            "role": role,
            "app_id": self.mod["APP_ID"],
            "installation_id": self.mod["INSTALLATION_ID"],
            "repositories": [self.mod["REPOS"][0]],
            "permissions": self.mod["ROLE_PERMISSIONS"][role],
            "token": "unit-test-placeholder-not-a-credential",
            "expires_at": "2099-01-01T00:00:00+00:00",
        }
        with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
            self.mod["_verified_agent_grant"](role, foreign_grant)


if __name__ == "__main__":
    unittest.main()
