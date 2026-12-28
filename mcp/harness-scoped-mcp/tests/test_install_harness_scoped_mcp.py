"""Tests for the harness-scoped-mcp installer and rollback (ZARI-716/819).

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

    def write_token(self, content: str = "operator-value") -> Path:
        path = self.target(installer.COOLIFY_MCP_TOKEN_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        os.chmod(path, 0o600)
        return path

    def test_check_on_an_empty_root_reports_everything_pending(self):
        result = installer.check(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["pending"],
            [
                "server", "exporter_readback_server", "opik_trace_readback_server",
                "playwright_readback_server",
                "sudoers", "config_dir", "config", "coolify_mcp_token",
            ],
        )

    def test_install_is_idempotent_and_preserves_operator_secrets(self):
        first = installer.install(self.root)
        self.assertEqual(
            sorted(first["changed"]),
            [
                "config_dir", "exporter_readback_server", "opik_trace_readback_server",
                "playwright_readback_server", "server", "sudoers",
            ],
        )
        self.assertEqual(first["pending"], ["config", "coolify_mcp_token"])

        servers = (
            installer.INSTALLED_SERVER,
            installer.INSTALLED_EXPORTER_SERVER,
            installer.INSTALLED_OPIK_TRACE_SERVER,
            installer.INSTALLED_PLAYWRIGHT_SERVER,
        )
        sudoers = self.target(installer.SUDOERS_PATH)
        for fixed in servers:
            server = self.target(fixed)
            self.assertEqual(stat.S_IMODE(server.lstat().st_mode), 0o755)
            self.assertEqual(server.read_bytes(), installer.SERVER_SOURCE.read_bytes())
        self.assertEqual(stat.S_IMODE(sudoers.lstat().st_mode), 0o440)
        self.assertEqual(sudoers.read_bytes(), installer.SUDOERS_SOURCE.read_bytes())
        self.assertIn(
            b'multica-zar ALL=(root) NOPASSWD: /usr/local/libexec/harness_scoped_mcp.py ""',
            sudoers.read_bytes(),
        )
        self.assertIn(
            b'multica-zar ALL=(root) NOPASSWD: /usr/local/libexec/harness_exporter_readback.py ""',
            sudoers.read_bytes(),
        )
        self.assertIn(
            b'multica-zar ALL=(root) NOPASSWD: /usr/local/libexec/harness_opik_trace_readback.py ""',
            sudoers.read_bytes(),
        )
        self.assertIn(
            b'multica-zar ALL=(root) NOPASSWD: /usr/local/libexec/harness_playwright_readback.py ""',
            sudoers.read_bytes(),
        )

        token = self.write_token()
        config = self.target(installer.CONFIG_PATH)
        config.write_text("{}")
        os.chmod(config, 0o600)

        second = installer.install(self.root)
        self.assertEqual(second["changed"], [])
        self.assertEqual(second["pending"], [])
        self.assertEqual(token.read_text(), "operator-value")

        checked = installer.check(self.root)
        self.assertTrue(checked["ok"])
        self.assertEqual(checked["pending"], [])

    def test_insecure_token_mode_is_pending(self):
        installer.install(self.root)
        token = self.write_token()
        config = self.target(installer.CONFIG_PATH)
        config.write_text("{}")
        os.chmod(config, 0o600)
        os.chmod(token, 0o644)
        self.assertIn("coolify_mcp_token", installer.check(self.root)["pending"])

    def test_rollback_removes_only_what_was_installed(self):
        installer.install(self.root)
        token = self.write_token()
        config = self.target(installer.CONFIG_PATH)
        config.write_text("{}")
        os.chmod(config, 0o600)

        result = installer.rollback(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(
            sorted(result["changed"]),
            [
                "exporter_readback_server", "opik_trace_readback_server",
                "playwright_readback_server", "server", "sudoers",
            ],
        )
        for fixed in (
            installer.INSTALLED_SERVER,
            installer.INSTALLED_EXPORTER_SERVER,
            installer.INSTALLED_OPIK_TRACE_SERVER,
            installer.INSTALLED_PLAYWRIGHT_SERVER,
        ):
            self.assertFalse(self.target(fixed).exists())
        self.assertFalse(self.target(installer.SUDOERS_PATH).exists())
        self.assertTrue(token.exists())

        again = installer.rollback(self.root)
        self.assertEqual(again["changed"], [])

    def test_purge_removes_operator_credentials(self):
        installer.install(self.root)
        self.write_token()

        result = installer.rollback(self.root, purge_credentials=True)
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
