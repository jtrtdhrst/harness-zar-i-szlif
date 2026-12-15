"""Fail-closed contract tests for native PM on an isolated Hermes home clone."""
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

# Source checkout and CI image use different mounted test locations. In CI
# tests are mounted read-only as /tests; the helper is baked into the image.
COMPAT = Path(__file__).resolve().parents[1] / "plugin-compat"
if not (COMPAT / "prepare_home.py").is_file():
    COMPAT = Path("/opt/hermes/gateway/plugin-compat")
if not (COMPAT / "prepare_home.py").is_file():
    raise RuntimeError("Hermes plugin compatibility helper unavailable")
sys.path.insert(0, str(COMPAT))
from prepare_home import (
    CloneHomeError, _home_path, _plugin_selection, _require_network_disabled,
    doctor_plugin_home, sync_plugin_home,
)


class PluginCompatTests(unittest.TestCase):
    VERSIONS = {"hindsight": "1.2.3", "opik": "0.1.0", "tokenwatch": "0.1.0",
                "ponytail": "5.3.3"}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary.name) / "clone"
        self.home.mkdir()
        (self.home / "plugins").mkdir()
        for name, version in self.VERSIONS.items():
            directory = self.home / "plugins" / name
            directory.mkdir()
            (directory / "plugin.yaml").write_text(json.dumps({"name": name, "version": version}))
        (self.home / ".zari506-plugin-home-clone").write_text("credential-free-clone-v1\n")
        self.config = self.home / "config.yaml"
        self.write_selection(["hindsight", "opik", "tokenwatch"], ["ponytail"])
        hermes_yaml = types.ModuleType("hermes_yaml")
        hermes_yaml.safe_load = json.loads
        self.yaml_patch = patch.dict(sys.modules, {"hermes_yaml": hermes_yaml})
        self.yaml_patch.start()
        self.calls = []
        self.failure = None
        self.mutate = False
        self.opik_hooks = 12

    def write_selection(self, enabled, disabled):
        self.config.write_text(json.dumps({"plugins": {"enabled": enabled, "disabled": disabled}}))

    def tearDown(self):
        self.yaml_patch.stop()
        self.temporary.cleanup()

    def runner(self, command, *, env, check, capture_output, text, timeout, cwd):
        self.calls.append((command, env, check, capture_output, text, timeout, cwd))
        if self.mutate:
            self.config.write_text("{}")
        if command[1:3] == ["plugins", "doctor"]:
            name = command[3]
            output = (f"Plugin Doctor: {name}\n"
                      f"  manifest: {name} {self.VERSIONS[name]} (standalone)\n"
                      "  OK: runtime discovery, manifest parsing, import, and registration passed\n"
                      f"  registrations: 0 tool(s), {self.opik_hooks if name == 'opik' else 2} hook(s)\n")
        else:
            output = "Native PM installed enabled plugin dependencies\n"
        return types.SimpleNamespace(returncode=1 if self.failure else 0,
                                     stdout=output, stderr="")

    def test_native_pm_sync_uses_hermes_own_dependency_resolver(self):
        before = self.config.read_bytes()
        self.assertIn("Native PM", sync_plugin_home(self.home, runner=self.runner))
        argv, env, _, _, _, timeout, cwd = self.calls[0]
        self.assertEqual(argv[:2], [sys.executable, "-c"])
        self.assertIn("pm.sync_venv(explicit=True)", argv[2])
        self.assertNotIn("pip install", argv[2])
        self.assertEqual(env["HERMES_HOME"], str(self.home))
        self.assertEqual(timeout, 1800)
        self.assertEqual(cwd, "/opt/hermes")
        self.assertEqual(self.config.read_bytes(), before)

    def test_non_owned_credentials_not_forwarded(self):
        with patch.dict(os.environ, {"API_SERVER_KEY": "DO_NOT_FORWARD", "GH_TOKEN": "DO_NOT_FORWARD"}):
            sync_plugin_home(self.home, runner=self.runner)
        env = self.calls[0][1]
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("API_SERVER_KEY", env)

    def test_absent_or_invalid_marker_rejected(self):
        marker = self.home / ".zari506-plugin-home-clone"
        marker.unlink()
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)
        marker.write_text("untrusted")
        with self.assertRaises(CloneHomeError):
            _home_path(self.home)
        self.assertFalse(self.calls)

    def test_symlink_home_rejected(self):
        link = self.home.parent / "link"
        link.symlink_to(self.home)
        with self.assertRaises(CloneHomeError):
            _home_path(link)

    def test_symlinked_custom_manifest_rejected(self):
        manifest = self.home / "plugins" / "opik" / "plugin.yaml"
        target = manifest.parent / "renamed.yaml"
        manifest.rename(target)
        manifest.symlink_to(target)
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)

    def test_wrong_version_rejected(self):
        (self.home / "plugins" / "tokenwatch" / "plugin.yaml").write_text(json.dumps({"version": "99.0.0"}))
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)

    def test_missing_required_enabled_plugin_rejected(self):
        self.write_selection(["hindsight", "opik"], ["ponytail"])
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)

    def test_native_bundled_default_google_allowed(self):
        self.write_selection(["google", "hindsight", "opik", "tokenwatch"], ["ponytail"])
        self.assertIn("google", _plugin_selection(self.home)[0])
        sync_plugin_home(self.home, runner=self.runner)

    def test_unreviewed_custom_plugin_rejected(self):
        (self.home / "plugins" / "unknown-custom").mkdir()
        self.write_selection(["hindsight", "opik", "tokenwatch", "unknown-custom"], ["ponytail"])
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)

    def test_sync_failure_or_mutation_rejected(self):
        self.failure = "installation"
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)
        self.failure = None
        self.mutate = True
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)

    def test_doctor_requires_network_none(self):
        with tempfile.TemporaryDirectory() as path:
            interfaces = Path(path)
            (interfaces / "lo").mkdir()
            _require_network_disabled(interfaces)
            (interfaces / "eth0").mkdir()
            with self.assertRaises(CloneHomeError):
                _require_network_disabled(interfaces)

    def test_doctor_all_four_imports_and_opik_hooks(self):
        result = doctor_plugin_home(self.home, hermes="hermes", runner=self.runner,
                                    network_check=lambda: None)
        self.assertEqual(len(result), 4)
        self.assertEqual({call[0][3] for call in self.calls}, set(self.VERSIONS))
        self.assertTrue(all("PASS" in entry for entry in result))

    def test_doctor_failure_rejected(self):
        self.failure = "doctor"
        with self.assertRaises(CloneHomeError):
            doctor_plugin_home(self.home, hermes="hermes", runner=self.runner,
                               network_check=lambda: None)
        self.failure = None
        self.opik_hooks = 0
        with self.assertRaises(CloneHomeError):
            doctor_plugin_home(self.home, hermes="hermes", runner=self.runner,
                               network_check=lambda: None)

    def test_disabled_ponytail_cannot_be_enabled(self):
        self.write_selection(["hindsight", "opik", "tokenwatch", "ponytail"], [])
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)


if __name__ == "__main__":
    unittest.main()
