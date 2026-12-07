#!/usr/bin/env python3
"""Regression tests for the isolated AlphaVault Hermes GitHub App role."""

import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).with_name("multica-zar-github-app-refresh.py")


class AlphaVaultGrantIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = runpy.run_path(str(SRC))

    def test_scoped_to_alphavault_only(self):
        module = self.module
        role = "implementer-av"
        self.assertEqual(module["ROLE_REPOS"][role], ("jtrtdhrst/av",))
        self.assertEqual(module["ROLE_REPO_NAMES"][role], ("av",))
        self.assertEqual(
            module["ROLE_PERMISSIONS"][role],
            {"contents": "write", "pull_requests": "write", "checks": "read", "metadata": "read"},
        )
        self.assertTrue(set(module["ROLE_REPOS"][role]).isdisjoint(module["REPOS"]))
        self.assertNotIn(role, [
            binding["GH_TOKEN"]
            for binding in module["AGENT_BINDINGS"].values()
            if "GH_TOKEN" in binding
        ])
        self.assertIn(role, module["selected_roles"]())

    def test_rotated_token_is_in_dedicated_mount_directory(self):
        role = "implementer-av"
        payload = {
            "token": "test-not-a-secret",
            "repositories": ["jtrtdhrst/av"],
            "role": role,
            "expires_at": "2099-01-01T00:00:00Z",
        }
        with tempfile.TemporaryDirectory() as temp:
            grant_directory = Path(temp) / "alpha-vault"
            grant_directory.mkdir(mode=0o700)
            with patch.dict(
                self.module["write_token"].__globals__,
                {"AV_DEST": grant_directory},
            ), patch.object(os, "fchown"):
                self.module["write_token"](role, payload)
                token_file = grant_directory / "implementer-av.json"
                first_inode = token_file.stat().st_ino
                self.assertEqual(json.loads(token_file.read_text()), payload)
                self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
                self.assertEqual(list(grant_directory.iterdir()), [token_file])
                self.module["write_token"](role, dict(payload, expires_at="2099-02-01T00:00:00Z"))
                self.assertNotEqual(token_file.stat().st_ino, first_inode)
                self.assertEqual(
                    json.loads(token_file.read_text())["expires_at"],
                    "2099-02-01T00:00:00Z",
                )


if __name__ == "__main__":
    unittest.main()
