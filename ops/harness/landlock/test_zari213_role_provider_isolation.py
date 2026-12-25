"""Security contract for task-role provider admission (ZARI-213).

Runs offline: fake profiles, no OAuth, no provider requests, no service writes.
"""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent
LAUNCHER = ROOT / "zari213-hermes-task-landlock.py"
spec = importlib.util.spec_from_file_location("zari213_landlock_policy_tested", LAUNCHER)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

ROLES = ("cho", "cmo", "coo", "cto", "designer", "email-creative",
         "engineer", "harness-engineer", "lifecycle-ops", "mascot-designer",
         "mcp-engineer", "ui-qa")
OPENCODE_FALLBACK_ROLES = frozenset({"cto"})
ROLE_AGENT_IDS = {
    "engineer": "3ae3fe95-5120-4053-8ab5-345f94b3a6e1",
    "cho": "19eb944f-ff52-4fbd-ba67-56924764591b",
    "cmo": "9317c1ca-827a-432c-9aa3-f9af08ae1e06",
    "coo": "774ab8a9-4e60-42a1-af03-c1c09860c15f",
    "cto": "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4",
    "designer": "90ffbaaa-1a73-47ef-9955-ecc62f139205",
    "email-creative": "3baae56b-3a39-4dc1-8f2b-9cd36209f0a0",
    "harness-engineer": "c1c8b457-e602-4eda-8ac7-67b994348878",
    "lifecycle-ops": "7b96cbd5-f7a9-4d53-8ad2-dd77410801f7",
    "mascot-designer": "64e83444-0f11-4b7a-adb5-4d682fbdc75e",
    "mcp-engineer": "25699638-4a0f-4a0d-acdb-01aad0a27ba6",
    "ui-qa": "fd8b1d38-13bc-469e-93b2-37140994f5ce",
}


class RoleProviderIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "profiles").mkdir()

    def add_profile(self, role, provider="openai-codex"):
        directory = self.home / "profiles" / role
        directory.mkdir(mode=0o700)
        config = directory / "config.yaml"
        config.write_text("model:\n  provider: " + provider + "\n", encoding="utf-8")
        config.chmod(0o600)
        env = directory / ".env"
        env.write_text("DUMMY_NONSECRET=1\n", encoding="utf-8")
        env.chmod(0o600)
        auth = directory / "auth.json"
        auth.write_text('{"fixture":"not-a-secret"}\n', encoding="utf-8")
        auth.chmod(0o600)
        return directory

    def test_current_roles_select_private_codex_auth(self):
        self.assertEqual(policy.CODEX_ROLES, frozenset(ROLES))
        self.assertEqual(policy.OPENCODE_ROLES, OPENCODE_FALLBACK_ROLES)
        for role in ROLES:
            with self.subTest(role=role):
                self.add_profile(role)
                self.assertEqual(policy.role_model_provider(self.home, role, os.getuid()),
                                 "openai-codex")
                self.assertEqual(policy.private_role_auth_file(self.home, role, os.getuid()),
                                 self.home / "profiles" / role / "auth.json")

    def test_open_code_provider_is_denied_outside_explicit_cto_fallback(self):
        for role in set(ROLES) - OPENCODE_FALLBACK_ROLES:
            with self.subTest(role=role):
                self.add_profile(role, "opencode-go")
                with self.assertRaisesRegex(ValueError, "not approved"):
                    policy.role_model_provider(self.home, role, os.getuid())

    def test_cto_explicit_opencode_fallback_uses_private_env(self):
        self.add_profile("cto", "opencode-go")
        self.assertEqual(policy.role_model_provider(self.home, "cto", os.getuid()),
                         "opencode-go")
        self.assertEqual(policy.private_role_env_file(self.home, "cto", os.getuid()),
                         self.home / "profiles" / "cto" / ".env")

    def test_unknown_role_cannot_select_provider(self):
        self.add_profile("unknown-role")
        with self.assertRaisesRegex(ValueError, "no model credential policy"):
            policy.role_model_provider(self.home, "unknown-role", os.getuid())

    def test_task_role_must_match_static_agent_identity(self):
        self.assertEqual(policy.ROLE_AGENT_IDS, ROLE_AGENT_IDS)
        task = self.home / "task"
        task.mkdir()
        home = task / "hermes-home"
        home.mkdir(mode=0o700)
        self.assertEqual(policy.verified_hermes_home_profile(
            task, home, self.home / "sessions", ROLE_AGENT_IDS["harness-engineer"],
            "harness-engineer", os.getuid()), "harness-engineer")
        with self.assertRaisesRegex(ValueError, "agent identity and role mismatch"):
            policy.verified_hermes_home_profile(
                task, home, self.home / "sessions", ROLE_AGENT_IDS["harness-engineer"],
                "cho", os.getuid())

    def test_symlink_and_permissive_provider_files_are_denied(self):
        profile = self.add_profile("cto", "opencode-go")
        config = profile / "config.yaml"
        config.unlink()
        config.symlink_to(profile / ".env")
        with self.assertRaises(OSError):
            policy.role_model_provider(self.home, "cto", os.getuid())
        config.unlink()
        config.write_text("model:\n  provider: opencode-go\n")
        config.chmod(0o600)
        (profile / ".env").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "not private"):
            policy.private_role_env_file(self.home, "cto", os.getuid())

    def test_projector_canary_and_launcher_role_contract_match(self):
        credentials = ROOT.parent / "credentials"
        source = (credentials / "role_env_projector.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        mapping_node = next(
            node.value for node in module.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "ROLE_PROVIDER"
                    for target in node.targets)
        )
        role_map = ast.literal_eval(mapping_node)
        self.assertEqual(set(role_map), set(ROLES))
        self.assertEqual(set(role_map.values()), {"openai-codex"})
        canary_spec = importlib.util.spec_from_file_location(
            "provider_acl_canary", credentials / "test_provider_acl_canary.py")
        canary = importlib.util.module_from_spec(canary_spec)
        canary_spec.loader.exec_module(canary)
        self.assertEqual(canary.CODEX, set(ROLES))
        self.assertEqual(canary.OPENCODE, OPENCODE_FALLBACK_ROLES)
        canary_source = (credentials / "test_provider_acl_canary.py").read_text(
            encoding="utf-8")
        self.assertIn('"global_codex_auth_denied": denied', canary_source)
        self.assertIn('"own_codex_auth_allowed"', canary_source)
        self.assertIn("role-local Codex", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_no_shared_oauth_grant_in_launch_path(self):
        source = LAUNCHER.read_text(encoding="utf-8")
        self.assertNotIn('grant(ruleset, shared_home / "auth.json", READ_FILE)', source)
        self.assertIn("private_role_auth_file(shared_home, role, os.getuid())", source)
        self.assertIn("private_role_env_file(shared_home, role, os.getuid())", source)


class RuntimeAssetIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.launcher = root / "launcher"
        self.manifest = root / "manifest.json"
        self.target = root / "hermes"
        self.launcher.write_bytes(b"trusted launcher fixture\n")
        self.launcher.chmod(0o755)
        self.target.write_text("#!/bin/sh\nprintf 'fixture-target-ok\\n'\n")
        self.target.chmod(0o755)

    @staticmethod
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def write_manifest(self, target=None, **overrides):
        target = target or self.target
        info = target.stat()
        document = {
            "schema_version": 1,
            "source_sha": "a" * 40,
            "source_blob_sha": "b" * 40,
            "launcher_sha256": self.digest(self.launcher),
            "target_path": str(target),
            "target_resolved_path": str(target.resolve(strict=True)),
            "target_sha256": self.digest(target),
            "target_uid": info.st_uid,
            "target_gid": info.st_gid,
            "target_mode": stat.S_IMODE(info.st_mode),
        }
        document.update(overrides)
        self.manifest.write_text(json.dumps(document), encoding="utf-8")
        self.manifest.chmod(0o644)

    def test_missing_manifest_fails_closed(self):
        with mock.patch.object(policy, "TARGET", str(self.target)), \
             mock.patch.object(policy, "LAUNCHER_PATH", str(self.launcher)), \
             mock.patch.object(policy, "MANIFEST_PATH", str(self.manifest)), \
             mock.patch.object(policy, "INSTALL_UID", os.getuid()), \
             mock.patch.object(policy, "INSTALL_GID", os.getgid()):
            with self.assertRaisesRegex(ValueError, "installed_manifest_unavailable"):
                policy.verified_target_fd()

    def test_target_hash_or_resolution_drift_fails_closed(self):
        self.write_manifest(target_sha256="0" * 64)
        with mock.patch.object(policy, "TARGET", str(self.target)), \
             mock.patch.object(policy, "LAUNCHER_PATH", str(self.launcher)), \
             mock.patch.object(policy, "MANIFEST_PATH", str(self.manifest)), \
             mock.patch.object(policy, "INSTALL_UID", os.getuid()), \
             mock.patch.object(policy, "INSTALL_GID", os.getgid()):
            with self.assertRaisesRegex(ValueError, "installed_hermes_hash_mismatch"):
                policy.verified_target_fd()

    def test_installed_launcher_hash_mismatch_fails_closed(self):
        self.write_manifest()
        self.launcher.write_bytes(b"changed launcher fixture\n")
        with mock.patch.object(policy, "TARGET", str(self.target)), \
             mock.patch.object(policy, "LAUNCHER_PATH", str(self.launcher)), \
             mock.patch.object(policy, "MANIFEST_PATH", str(self.manifest)), \
             mock.patch.object(policy, "INSTALL_UID", os.getuid()), \
             mock.patch.object(policy, "INSTALL_GID", os.getgid()):
            with self.assertRaisesRegex(ValueError, "installed_launcher_hash_mismatch"):
                policy.verified_target_fd()

    def test_exec_uses_verified_open_target_descriptor(self):
        exec_dir = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(exec_dir.cleanup)
        target = Path(exec_dir.name) / "hermes"
        target.write_text("#!/bin/sh\nprintf 'fixture-target-ok\\n'\n", encoding="utf-8")
        target.chmod(0o755)
        self.write_manifest(target=target)
        code = (
            "import importlib.util,os,sys; "
            "s=importlib.util.spec_from_file_location('launcher',sys.argv[1]); "
            "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
            "m.TARGET=sys.argv[2]; m.LAUNCHER_PATH=sys.argv[3]; "
            "m.MANIFEST_PATH=sys.argv[4]; m.INSTALL_UID=os.getuid(); "
            "m.INSTALL_GID=os.getgid(); "
            "fd=m.verified_target_fd(); "
            "ruleset=m.checked_syscall(444,m.ctypes.byref(m.Ruleset(m.ALL)), "
            "m.ctypes.sizeof(m.Ruleset),0); "
            "m.grant(ruleset,'/usr',m.READ); "
            "m.grant(ruleset,'/proc',m.READ_FILE|m.READ_DIR); "
            "m.grant_verified_target(ruleset,fd); "
            "m.LIBC.prctl(38,1,0,0,0); "
            "m.checked_syscall(446,ruleset,0)\n"
            "def check_target_write_denied():\n"
            "    try:\n"
            "        os.open(m.TARGET,os.O_WRONLY)\n"
            "    except PermissionError:\n"
            "        return\n"
            "    raise SystemExit('target_write_allowed')\n"
            "check_target_write_denied()\n"
            "m.exec_verified_target(['fixture-argument'],fd=fd)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(LAUNCHER), str(target),
             str(self.launcher), str(self.manifest)], capture_output=True, text=True,
            check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "fixture-target-ok\n")


if __name__ == "__main__":
    unittest.main()
