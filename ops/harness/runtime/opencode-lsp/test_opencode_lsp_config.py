"""Regression contract for the tracked OpenCode TypeScript LSP configuration.

``package.json`` and ``package-lock.json`` are the exact inputs installed at
``/opt/multica-language-tools/lsp-v2-0.2.0-ts-5.9.3``; the lockfile SHA256 is
the identity of the installed dependency tree. ``lsp-plugin-entry.json`` is
the LSP element of each role agent's native ``OPENCODE_CONFIG_CONTENT``: only
the TypeScript server is enabled, the automatic read hook is disabled, and no
other plugin option grants anything.

The contract fails closed on range versions, a changed lockfile, an extra
language server or a secret literal. ``test_clean_install_matches_pins`` runs
only when ``OPENCODE_LSP_INSTALLED_ROOT`` points at a clean ``npm ci`` tree.
"""
import hashlib
import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "package.json"
LOCK = ROOT / "package-lock.json"
PLUGIN_ENTRY = ROOT / "lsp-plugin-entry.json"

INSTALL_ROOT = "/opt/multica-language-tools/lsp-v2-0.2.0-ts-5.9.3"
LOCK_SHA256 = ("861b17a7e7e0e0a517bbe59ec94ae7b4c4a0cf1aa5082d11fce1f2f528caf3b5")
PINS = {
    "@opencode/plugin": "2.5.1",
    "@tomdewildt/opencode-lsp": "0.2.0",
    "typescript": "5.9.3",
    "typescript-language-server": "6.1.0",
}
TAR_OVERRIDE = "8.1.10"
ENABLED_SERVER = "typescript"
DISABLED_SERVERS = {
    "ansible", "clojure-lsp", "eslint", "gopls", "oxlint", "pyright",
    "ruff", "rust", "terraform", "tflint", "ty",
}
EXTENSIONS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"]
INSTALLED_ROOT = os.environ.get("OPENCODE_LSP_INSTALLED_ROOT")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class OpenCodeLspConfigTest(unittest.TestCase):
    def package(self):
        return load(PACKAGE)

    def lock(self):
        return load(LOCK)

    def entry(self):
        return load(PLUGIN_ENTRY)

    def options(self):
        return self.entry()["options"]

    def test_direct_dependencies_are_exact_pins(self):
        self.assertEqual(PINS, self.package()["dependencies"])
        for name, version in PINS.items():
            with self.subTest(dependency=name):
                self.assertRegex(version, r"^\d+\.\d+\.\d+$")

    def test_tar_override_is_pinned(self):
        # The override keeps the transitive tar at the reviewed version.
        self.assertEqual({"tar": TAR_OVERRIDE}, self.package()["overrides"])

    def test_lockfile_sha256_is_the_installed_identity(self):
        self.assertEqual(
            LOCK_SHA256, hashlib.sha256(LOCK.read_bytes()).hexdigest())

    def test_lockfile_is_v3_and_embeds_the_same_pins(self):
        lock = self.lock()
        self.assertEqual(3, lock["lockfileVersion"])
        self.assertEqual(PINS, lock["packages"][""]["dependencies"])
        for name, version in {**PINS, "tar": TAR_OVERRIDE}.items():
            with self.subTest(dependency=name):
                self.assertEqual(
                    version, lock["packages"]["node_modules/" + name]["version"])
                self.assertRegex(
                    lock["packages"]["node_modules/" + name]["resolved"],
                    r"^https://registry\.npmjs\.org/")

    def test_plugin_entry_points_at_the_tracked_install_root(self):
        entry = self.entry()
        self.assertEqual(
            INSTALL_ROOT + "/node_modules/@tomdewildt/opencode-lsp",
            entry["package"])

    def test_only_the_typescript_server_is_enabled(self):
        servers = self.options()["servers"]
        self.assertEqual(DISABLED_SERVERS | {ENABLED_SERVER}, set(servers))
        for name in DISABLED_SERVERS:
            with self.subTest(server=name):
                self.assertEqual({"disabled": True}, servers[name])
        self.assertNotIn("disabled", servers[ENABLED_SERVER])

    def test_typescript_server_uses_the_tracked_install_root(self):
        server = self.options()["servers"][ENABLED_SERVER]
        self.assertEqual([
            INSTALL_ROOT + "/node_modules/.bin/typescript-language-server",
            "--stdio",
        ], server["command"])
        self.assertEqual(EXTENSIONS, server["extensions"])
        self.assertEqual(
            INSTALL_ROOT + "/node_modules/typescript/lib/tsserver.js",
            server["options"]["tsserver"]["path"])
        # Never download a TypeScript version at runtime.
        self.assertIs(True, server["options"]["disableAutomaticTypingAcquisition"])

    def test_read_hook_and_timeouts_are_the_reviewed_values(self):
        options = self.options()
        self.assertEqual(
            {"servers", "hooks", "diagnosticsTimeout", "idleTimeout"},
            set(options))
        self.assertEqual({"read": {"disabled": True}}, options["hooks"])
        self.assertEqual(10000, options["diagnosticsTimeout"])
        self.assertEqual(120000, options["idleTimeout"])

    def test_no_node_modules_or_secret_literal_is_tracked(self):
        self.assertFalse((ROOT / "node_modules").exists())
        self.assertFalse((ROOT / ".npmrc").exists())
        text = (PACKAGE.read_text(encoding="utf-8")
                + LOCK.read_text(encoding="utf-8")
                + PLUGIN_ENTRY.read_text(encoding="utf-8"))
        self.assertNotRegex(
            text,
            r"(?i)gh[pousr]_[a-z0-9]{15,}|github_pat_[a-z0-9_]{15,}"
            r"|mat_[a-z0-9]{10,}|sk-[a-z0-9]{10,}|Bearer\s+\S+",
        )

    @unittest.skipUnless(INSTALLED_ROOT,
                         "OPENCODE_LSP_INSTALLED_ROOT not set")
    def test_clean_install_matches_pins(self):
        root = Path(INSTALLED_ROOT)
        for name, version in {**PINS, "tar": TAR_OVERRIDE}.items():
            with self.subTest(dependency=name):
                installed = load(root / "node_modules" / name / "package.json")
                self.assertEqual(version, installed["version"])


if __name__ == "__main__":
    unittest.main()
