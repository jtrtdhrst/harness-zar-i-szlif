"""Tests for the harness-scoped-mcp installer and rollback (ZARI-716).

The installer's real paths are fixed; ``--root`` lets these tests exercise the
same code against a temporary directory as an unprivileged user. Ownership
changes are skipped outside the real root, so these tests assert layout,
content, modes and idempotency rather than root ownership.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import install_harness_scoped_mcp as installer  # noqa: E402


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = self.directory.name

    def tearDown(self):
        self.directory.cleanup()

    def target(self, fixed: str) -> Path:
        return Path(self.root) / fixed.lstrip("/")

    def write_secret(self, fixed: str, content: str = "operator-value") -> Path:
        path = self.target(fixed)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        os.chmod(path, 0o600)
        return path

    def test_check_on_an_empty_root_reports_everything_pending(self):
        result = installer.check(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["pending"],
            ["server", "sudoers", "config_dir", "config", "coolify_token", "supabase_qa_token"],
        )

    def test_install_is_idempotent_and_preserves_operator_secrets(self):
        first = installer.install(self.root)
        self.assertEqual(sorted(first["changed"]), ["config_dir", "server", "sudoers"])
        self.assertEqual(sorted(first["pending"]), ["config", "coolify_token", "supabase_qa_token"])

        server = self.target(installer.INSTALLED_SERVER)
        sudoers = self.target(installer.SUDOERS_PATH)
        self.assertEqual(stat.S_IMODE(server.lstat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(sudoers.lstat().st_mode), 0o440)
        self.assertEqual(server.read_bytes(), installer.SERVER_SOURCE.read_bytes())
        self.assertEqual(sudoers.read_bytes(), installer.SUDOERS_SOURCE.read_bytes())
        self.assertIn(
            b'multica-zar ALL=(root) NOPASSWD: /usr/local/libexec/harness_scoped_mcp.py ""',
            sudoers.read_bytes(),
        )

        config = self.write_secret(installer.CONFIG_PATH, '{"supabase_mcp_url":"https://mcp.example.test/mcp"}')
        token = self.write_secret(installer.COOLIFY_TOKEN_PATH)
        qa_token = self.write_secret(installer.SUPABASE_QA_TOKEN_PATH)

        second = installer.install(self.root)
        self.assertEqual(second["changed"], [])
        self.assertEqual(second["pending"], [])
        self.assertEqual(config.read_text(), '{"supabase_mcp_url":"https://mcp.example.test/mcp"}')
        self.assertEqual(token.read_text(), "operator-value")
        self.assertEqual(qa_token.read_text(), "operator-value")

        checked = installer.check(self.root)
        self.assertTrue(checked["ok"])
        self.assertEqual(checked["pending"], [])

    def test_insecure_secret_mode_is_pending(self):
        installer.install(self.root)
        config = self.write_secret(installer.CONFIG_PATH)
        os.chmod(config, 0o644)
        self.assertIn("config", installer.check(self.root)["pending"])

    def test_rollback_removes_only_what_was_installed(self):
        installer.install(self.root)
        config = self.write_secret(installer.CONFIG_PATH)

        result = installer.rollback(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(sorted(result["changed"]), ["server", "sudoers"])
        self.assertFalse(self.target(installer.INSTALLED_SERVER).exists())
        self.assertFalse(self.target(installer.SUDOERS_PATH).exists())
        self.assertTrue(config.exists())

        again = installer.rollback(self.root)
        self.assertEqual(again["changed"], [])

    def test_purge_removes_operator_configuration(self):
        installer.install(self.root)
        self.write_secret(installer.CONFIG_PATH)
        self.write_secret(installer.COOLIFY_TOKEN_PATH)
        self.write_secret(installer.SUPABASE_QA_TOKEN_PATH)

        result = installer.rollback(self.root, purge_config=True)
        self.assertTrue(result["ok"])
        self.assertFalse(self.target(installer.CONFIG_DIR).exists())

    def test_rollback_refuses_to_remove_modified_files(self):
        installer.install(self.root)
        sudoers = self.target(installer.SUDOERS_PATH)
        os.chmod(sudoers, 0o640)
        sudoers.write_text("multica-zar ALL=(root) NOPASSWD: ALL\n")

        result = installer.rollback(self.root)
        self.assertFalse(result["ok"])
        self.assertIn("sudoers rule was modified; refusing to remove it", result["errors"])
        self.assertTrue(sudoers.exists())

    def test_install_refuses_a_symlinked_target(self):
        server = self.target(installer.INSTALLED_SERVER)
        server.parent.mkdir(parents=True)
        elsewhere = Path(self.root) / "elsewhere.py"
        elsewhere.write_text("do not replace")
        server.symlink_to(elsewhere)

        with self.assertRaises(installer.InstallError):
            installer.install(self.root)
        self.assertEqual(elsewhere.read_text(), "do not replace")


if __name__ == "__main__":
    unittest.main()
