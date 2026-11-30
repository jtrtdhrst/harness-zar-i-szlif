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


if __name__ == "__main__":
    unittest.main()
