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
NATIVE_RUNTIME_ID = "runtime-current-fixture"


class ScopedMcpWriter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = runpy.run_path(str(SRC))

    def test_exact_agent_mapping_and_separate_grant(self):
        bindings = self.mod["_selected_agent_bindings"]()
        self.assertEqual(bindings[MCP_AGENT], {"GH_TOKEN": "implementer-mcp-product", "GH_TOKEN_HARNESS": "implementer-mcp-harness"})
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
        self.assertEqual(m["AGENT_BINDINGS"][MCP_AGENT]["GH_TOKEN"], "implementer-mcp-product")
        agent = dict(id=MCP_AGENT, workspace_id=m["AGENT_WORKSPACE_ID"],
                     owner_id=m["AGENT_OWNER_ID"], runtime_id=NATIVE_RUNTIME_ID,
                     permission_mode="private", runtime_mode="local", runtime_config={},
                     runtime_bound=False)
        check = m["_checked_agent_environment"]
        def native(*args):
            if args[:2] == ("runtime", "list"):
                return [{"id": NATIVE_RUNTIME_ID,
                         "workspace_id": m["AGENT_WORKSPACE_ID"],
                         "owner_id": m["AGENT_OWNER_ID"], "provider": "codex",
                         "runtime_mode": "local", "status": "online",
                         "created_at": "2026-12-15T16:57:05Z"}]
            return agent
        with patch.dict(check.__globals__, {
                "_native_agent_cli": native,
                "_expected_agent_runtime_id": lambda: NATIVE_RUNTIME_ID}):
            with self.assertRaisesRegex(RuntimeError, "identity/workspace/runtime"):
                check(MCP_AGENT)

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
        self.assertEqual(
            self.mod["AGENT_BINDINGS"][MCP_AGENT],
            {"GH_TOKEN": "implementer-mcp-product",
             "GH_TOKEN_HARNESS": "implementer-mcp-harness"},
        )
        for marker in ("ghs_", "ghp_", "gho_", "ghu_", "ghr_", "github_pat_"):
            self.assertNotIn(marker, mcp_text.lower())
            self.assertNotIn(marker, ui_text.lower())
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
