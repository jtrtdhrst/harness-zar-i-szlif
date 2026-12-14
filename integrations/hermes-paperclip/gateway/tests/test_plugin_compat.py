import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

COMPAT = Path(__file__).resolve().parents[1] / "plugin-compat"
sys.path.insert(0, str(COMPAT))
from prepare_home import (
    CloneHomeError,
    _require_network_disabled,
    _pm_source,
    doctor_plugin_home,
    sync_plugin_home,
)


class PluginCompatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "hermes-home"
        self.home.mkdir()
        plugins_dir = self.home / "plugins"
        plugins_dir.mkdir()
        for plugin in ("hindsight", "opik", "tokenwatch", "ponytail"):
            plugin_dir = plugins_dir / plugin
            plugin_dir.mkdir()
            versions = {"hindsight": "1.2.3", "opik": "0.1.0",
                        "tokenwatch": "0.1.0", "ponytail": "5.3.3"}
            (plugin_dir / "plugin.yaml").write_text(
                json.dumps({"name": plugin, "version": versions[plugin],
                            "python_dependencies": [f"{plugin}-dep>=1"]}), encoding="utf-8")
        (self.home / ".zari506-plugin-home-clone").write_text(
            "credential-free-clone-v1\n", encoding="utf-8")
        self.config = self.home / "config.yaml"
        self.config.write_text(
            json.dumps({"plugins": {"enabled": ["hindsight", "opik", "tokenwatch"],
                        "disabled": ["ponytail"]}}),
            encoding="utf-8")
        self.calls = []
        site_packages = self.home / "pm-environment" / "lib" / "python3.12" / "site-packages"
        site_packages.mkdir(parents=True)
        (self.home / ".zari506-plugin-compat.json").write_text(
            json.dumps({"site_packages": [str(site_packages)], "requirements": ["example>=1"]}),
            encoding="utf-8")
        hermes_yaml = types.ModuleType("hermes_yaml")
        hermes_yaml.safe_load = json.loads
        self.yaml_patch = patch.dict(sys.modules, {"hermes_yaml": hermes_yaml})
        self.yaml_patch.start()

    def tearDown(self):
        self.yaml_patch.stop()
        self.temp.cleanup()

    def runner(self, argv, *, env, check, capture_output, text, timeout, cwd):
        self.calls.append((argv, env, check, capture_output, text, timeout, cwd))
        if argv[1:3] == ["plugins", "doctor"]:
            plugin = argv[3]
            versions = {"hindsight": "1.2.3", "opik": "0.1.0",
                        "tokenwatch": "0.1.0", "ponytail": "5.3.3"}
            hooks = 12 if plugin == "opik" else 0
            warnings = "".join(
                f"  WARNING: hook hook_{index} is not declared in provides_hooks\n"
                for index in range(12)
            ) if plugin == "opik" else ""
            stdout = (f"Plugin Doctor: {plugin}\n  manifest: {plugin} {versions[plugin]} (standalone)\n"
                      "  OK: runtime discovery, manifest parsing, import, and registration passed\n"
                      f"  registrations: 1 tool(s), {hooks} hook(s)\n" + warnings)
        else:
            stdout = "PM sync complete"
        return type("Result", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    def test_native_pm_sync_uses_clone_and_preserves_plugin_selection(self):
        before = self.config.read_bytes()
        result = sync_plugin_home(self.home, runner=self.runner)
        self.assertEqual(result, "PM sync complete")
        self.assertEqual(self.calls[0][0][:2], [sys.executable, "-c"])
        self.assertIn("pm.ensure_environment('zari506-plugin-compat', requirements, root=environment_root, explicit=True, timeout=1800)",
                      self.calls[0][0][2])
        self.assertIn("parse_manifest_file", self.calls[0][0][2])
        self.assertIn("pip_dependencies", self.calls[0][0][2])
        self.assertEqual(self.calls[0][1]["HERMES_HOME"], str(self.home))
        self.assertEqual(self.calls[0][1]["PYTHONPATH"], "/opt/hermes")
        self.assertEqual(self.calls[0][5], 1800)
        self.assertEqual(self.calls[0][6], "/opt/hermes")
        self.assertEqual(self.config.read_bytes(), before)

    def test_native_pm_script_derives_requirements_and_writes_clone_receipt(self):
        requirements = {
            "hindsight": ["hindsight-client>=0.10.1,<1", "hindsight-embed>=0.10.1,<1"],
            "opik": ["opik>=2.0.0"],
            "tokenwatch": ["PyYAML>=6.0"],
        }
        parsed_manifests = types.ModuleType("hermes_cli.plugins_manifest")
        parsed_manifests.parse_manifest_file = lambda manifest, directory, **kwargs: types.SimpleNamespace(
            python_dependencies=requirements[directory.name])
        hermes_cli = types.ModuleType("hermes_cli")
        hermes_cli.__path__ = []
        utils = types.ModuleType("utils")
        utils.fast_safe_load = json.loads
        pm = types.ModuleType("pm")
        pm.operations = types.ModuleType("pm.operations")
        pm.operations.environment_python = lambda name, root: str(self.home / "pm-env" / "bin" / "python")
        pm_calls = []
        pm.ensure_environment = lambda *args, **kwargs: pm_calls.append((args, kwargs))
        site_packages = self.home / "pm-env" / "lib" / "python3.12" / "site-packages"
        site_packages.mkdir(parents=True)
        fake_subprocess = types.ModuleType("subprocess")
        fake_subprocess.run = lambda *args, **kwargs: types.SimpleNamespace(
            stdout=json.dumps([str(site_packages)]), returncode=0)
        modules = {
            "hermes_cli": hermes_cli,
            "hermes_cli.plugins_manifest": parsed_manifests,
            "utils": utils,
            "pm": pm,
            "pm.operations": pm.operations,
            "subprocess": fake_subprocess,
        }
        with patch.dict(sys.modules, modules), patch.dict(os.environ, {"HERMES_HOME": str(self.home)}):
            exec(_pm_source(), {})
        self.assertEqual(len(pm_calls), 1)
        self.assertEqual(set(pm_calls[0][0][1]), {
            "hindsight-client>=0.10.1,<1", "hindsight-embed>=0.10.1,<1",
            "opik>=2.0.0", "PyYAML>=6.0",
        })
        self.assertEqual(pm_calls[0][1]["root"], self.home / "plugin-compat" / "environment")
        receipt = json.loads((self.home / ".zari506-plugin-compat.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["site_packages"], [str(site_packages)])
        self.assertEqual(len(receipt["requirements"]), 4)

    def test_native_doctor_loads_all_four_plugins_in_isolated_phase(self):
        outputs = doctor_plugin_home(
            self.home, hermes="/usr/bin/hermes", runner=self.runner, network_check=lambda: None)
        self.assertEqual(len(outputs), 4)
        self.assertIn("Plugin Doctor: opik 0.1.0", outputs[1])
        self.assertIn("/opt/hermes", self.calls[0][1]["PYTHONPATH"])
        self.assertIn(str(self.home / "pm-environment"), self.calls[0][1]["PYTHONPATH"])
        self.assertEqual([call[0] for call in self.calls], [
            ["/usr/bin/hermes", "plugins", "doctor", "hindsight", "--ci"],
            ["/usr/bin/hermes", "plugins", "doctor", "opik", "--ci"],
            ["/usr/bin/hermes", "plugins", "doctor", "ponytail", "--ci"],
            ["/usr/bin/hermes", "plugins", "doctor", "tokenwatch", "--ci"],
        ])
        self.assertEqual(self.config.read_text(encoding="utf-8"), json.dumps(
            {"plugins": {"enabled": ["hindsight", "opik", "tokenwatch"], "disabled": ["ponytail"]}}))
        self.assertTrue(all(call[1]["HERMES_HOME"] == str(self.home) for call in self.calls))

    def test_refuses_home_without_explicit_credential_free_clone_marker(self):
        (self.home / ".zari506-plugin-home-clone").unlink()
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(self.home, runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_refuses_symlinked_home(self):
        link = Path(self.temp.name) / "linked-home"
        link.symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(CloneHomeError):
            sync_plugin_home(link, runner=self.runner)
        self.assertEqual(self.calls, [])

    def test_rejects_read_only_clone_before_running_hermes(self):
        self.home.chmod(0o500)
        try:
            with self.assertRaisesRegex(CloneHomeError, "not writable"):
                sync_plugin_home(self.home, runner=self.runner)
            self.assertEqual(self.calls, [])
        finally:
            self.home.chmod(0o700)

    def test_network_isolation_checker_accepts_only_loopback(self):
        interfaces = Path(self.temp.name) / "net"
        interfaces.mkdir()
        (interfaces / "lo").mkdir()
        _require_network_disabled(interfaces)
        (interfaces / "eth0").mkdir()
        with self.assertRaisesRegex(CloneHomeError, "network-disabled"):
            _require_network_disabled(interfaces)

    def test_requires_network_disabled_before_plugin_code_load(self):
        with self.assertRaisesRegex(CloneHomeError, "network-disabled"):
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=self.runner,
                               network_check=lambda: (_ for _ in ()).throw(
                                   CloneHomeError("plugin doctor must run in a network-disabled container")))
        self.assertEqual(self.calls, [])

    def test_stops_when_native_pm_sync_fails(self):
        def fail_sync(argv, **kwargs):
            self.calls.append(argv)
            return type("Result", (), {"returncode": 1, "stdout": "", "stderr": "install failed"})()
        with self.assertRaisesRegex(CloneHomeError, "Hermes PM dependency sync failed with exit 1"):
            sync_plugin_home(self.home, runner=fail_sync)
        self.assertEqual(self.calls[0][:2], [sys.executable, "-c"])

    def test_stops_on_any_plugin_doctor_failure(self):
        def fail_opik(argv, **kwargs):
            code = 1 if argv[3] == "opik" else 0
            result = self.runner(argv, **kwargs)
            return type("Result", (), {"returncode": code, "stdout": result.stdout,
                                        "stderr": "doctor failed"})()
        with self.assertRaisesRegex(CloneHomeError, "doctor failed for opik"):
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=fail_opik,
                               network_check=lambda: None)
        self.assertEqual(len(self.calls), 2)

    def test_fails_closed_when_manifest_version_is_absent(self):
        (self.home / "plugins" / "hindsight" / "plugin.yaml").write_text(
            json.dumps({"name": "hindsight", "python_dependencies": ["hindsight-client>=0.10.1"]}),
            encoding="utf-8")
        with self.assertRaisesRegex(CloneHomeError, "manifest has no version for hindsight"):
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=self.runner,
                               network_check=lambda: None)
        self.assertEqual(self.calls, [])

    def test_fails_closed_when_opik_hooks_do_not_register(self):
        def no_opik_hooks(argv, **kwargs):
            self.calls.append(argv)
            result = self.runner(argv, **kwargs)
            if argv[3] == "opik":
                result.stdout = "\n".join(
                    line for line in result.stdout.splitlines() if "provides_hooks" not in line
                )
            return result
        with self.assertRaisesRegex(CloneHomeError, "all 12 undeclared runtime hooks"):
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=no_opik_hooks,
                               network_check=lambda: None)

    def test_rejects_changed_plugin_selection(self):
        def mutate_config(argv, **kwargs):
            self.calls.append(argv)
            self.config.write_text(json.dumps({"plugins": {"enabled": [],
                "disabled": ["ponytail"]}}), encoding="utf-8")
            return type("Result", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()
        original = self.config.read_bytes()
        with self.assertRaisesRegex(CloneHomeError, "original config was restored"):
            sync_plugin_home(self.home, runner=mutate_config)
        self.assertEqual(self.config.read_bytes(), original)

    def test_does_not_forward_unrelated_credentials_to_pm_or_doctor(self):
        with patch.dict(os.environ, {"GH_TOKEN": "must-not-leak", "PATH": "/usr/bin"}, clear=True):
            sync_plugin_home(self.home, runner=self.runner)
            sync_env = self.calls[-1][1]
            self.calls.clear()
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=self.runner,
                               network_check=lambda: None)
            doctor_env = self.calls[0][1]
        for env in (sync_env, doctor_env):
            self.assertNotIn("GH_TOKEN", env)
            self.assertEqual(env["PATH"], "/usr/bin")

    def test_doctor_requires_native_pm_environment_receipt(self):
        (self.home / ".zari506-plugin-compat.json").unlink()
        with self.assertRaisesRegex(CloneHomeError, "PM dependency environment is missing"):
            doctor_plugin_home(self.home, hermes="/usr/bin/hermes", runner=self.runner,
                               network_check=lambda: None)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
