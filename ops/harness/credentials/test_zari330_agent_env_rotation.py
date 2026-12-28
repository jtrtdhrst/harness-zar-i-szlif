#!/usr/bin/env python3
"""Regression coverage for removing Multica agent GitHub-token projection."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "harness" / "credentials" / "multica-zar-github-app-refresh.py"
SERVICE = ROOT.parent / "systemd" / "github-ops-reader-refresh.service"


class AgentProjectionRemovalTests(unittest.TestCase):
    def test_refresh_has_no_native_agent_token_projection(self):
        source = SOURCE.read_text(encoding="utf-8")
        for forbidden in (
            "MULTICA_AGENT_GH_ROTATION_ENABLED",
            "AGENT_BINDINGS =",
            "REVIEWER_AGENT_BINDINGS =",
            "project_scoped_agent_grants",
            "_load_scoped_agent_grants",
            '"agents_projected"',
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_owner_reader_refresh_and_writer_gate_remain(self):
        service = SERVICE.read_text(encoding="utf-8")
        self.assertNotIn("MULTICA_AGENT_GH_ROTATION_ENABLED", service)
        self.assertIn("Environment=GITHUB_OPS_WRITER_MINT_ENABLED=false", service)
        self.assertEqual(service.count("ExecStart="), 1)
        self.assertEqual(service.count("ExecStartPost="), 1)
        self.assertIn("--github-ops-reader-only", service)


if __name__ == "__main__":
    unittest.main()
