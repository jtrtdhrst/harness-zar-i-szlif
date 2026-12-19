"""Offline transactional install/verify/rollback tests for the task launcher."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "zari213_launcher_install", HERE / "install_zari213_hermes_task_launcher.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class LauncherInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.libexec = self.root / "usr/local/libexec"
        self.dropin = self.root / "home/.config/systemd/user/multica-daemon-zar-prod.service.d"
        self.libexec.mkdir(parents=True)
        self.dropin.mkdir(parents=True)
        self.target = self.root / "hermes"
        self.target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.target.chmod(0o755)
        self.launcher = b"#!/usr/bin/python3\n# reviewed launcher fixture\n"
        self.dropin_bytes = (b"[Service]\nEnvironment=\"MULTICA_HERMES_PATH="
                             b"/usr/local/libexec/zari213-hermes-task-landlock\"\n")
        self.target_receipt = {
            "sha256": hashlib.sha256(self.target.read_bytes()).hexdigest(),
            "uid": self.target.stat().st_uid,
            "gid": self.target.stat().st_gid,
            "mode": stat.S_IMODE(self.target.stat().st_mode),
        }
        self.kwargs = dict(
            source_sha="a" * 40, source_blob_sha="b" * 40,
            target_path=str(self.target), target_receipt=self.target_receipt,
            launcher=self.launcher, dropin=self.dropin_bytes,
            libexec_dir=self.libexec, dropin_dir=self.dropin,
            install_uid=os.getuid(), install_gid=os.getgid(),
            service_uid=os.getuid(), service_gid=os.getgid(),
        )
        patcher = mock.patch.object(installer, "TARGET", str(self.target))
        patcher.start()
        self.addCleanup(patcher.stop)

    def source_fixture(self):
        repo = self.root / "source"
        (repo / "ops/harness/landlock").mkdir(parents=True)
        (repo / "ops/systemd/multica-daemon-zar-prod.service.d").mkdir(parents=True)
        (repo / installer.LAUNCHER_SOURCE).write_bytes(self.launcher)
        (repo / installer.DROPIN_SOURCE).write_bytes(self.dropin_bytes)
        subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                        "https://github.com/jtrtdhrst/harness-zar-i-szlif.git"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "-m",
                        "fixture"], check=True, capture_output=True)
        return repo, subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                    check=True, capture_output=True, text=True).stdout.strip()

    def test_reviewed_source_requires_clean_exact_canonical_main(self):
        repo, head = self.source_fixture()
        actual = installer.reviewed_source(repo, head)
        self.assertEqual(actual[0], head)
        self.assertEqual(actual[2], self.launcher)
        self.assertEqual(actual[3], self.dropin_bytes)

    def test_reviewed_source_rejects_dirty_checkout_and_non_main(self):
        repo, head = self.source_fixture()
        (repo / installer.LAUNCHER_SOURCE).write_bytes(b"uncommitted change")
        with self.assertRaisesRegex(ValueError, "source_checkout_dirty"):
            installer.reviewed_source(repo, head)
        subprocess.run(["git", "-C", str(repo), "checkout", "--", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "checkout", "-b", "task/other"],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, "source_checkout_not_main"):
            installer.reviewed_source(repo, head)

    def test_install_verify_and_idempotent_reinstall(self):
        installer.install_bundle(**self.kwargs)
        self.assertEqual(installer.verify_bundle(**self.kwargs), True)
        installed = self.libexec / installer.LAUNCHER_NAME
        self.assertEqual(installed.read_bytes(), self.launcher)
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o755)
        self.assertEqual(installer.install_bundle(**self.kwargs), "already-installed")

    def test_symlink_install_destination_is_preserved_and_install_refused(self):
        existing = self.libexec / installer.LAUNCHER_NAME
        existing.symlink_to(self.target)
        with self.assertRaisesRegex(ValueError, "existing_install_unmanaged"):
            installer.install_bundle(**self.kwargs)
        self.assertTrue(existing.is_symlink())

    def test_rollback_restores_previous_bundle(self):
        old_launcher = self.libexec / installer.LAUNCHER_NAME
        old_manifest = self.libexec / installer.MANIFEST_NAME
        old_dropin = self.dropin / installer.DROPIN_NAME
        old_launcher.write_bytes(b"old launcher")
        old_manifest.write_bytes(b"old manifest")
        old_dropin.write_bytes(b"old drop-in")
        installer.install_bundle(**self.kwargs)
        installer.rollback_bundle(self.libexec, self.dropin)
        self.assertEqual(old_launcher.read_bytes(), b"old launcher")
        self.assertEqual(old_manifest.read_bytes(), b"old manifest")
        self.assertEqual(old_dropin.read_bytes(), b"old drop-in")

    def test_rollback_removes_first_install_without_touching_target(self):
        target_before = self.target.read_bytes()
        installer.install_bundle(**self.kwargs)
        installer.rollback_bundle(self.libexec, self.dropin)
        self.assertFalse((self.libexec / installer.LAUNCHER_NAME).exists())
        self.assertFalse((self.libexec / installer.MANIFEST_NAME).exists())
        self.assertFalse((self.dropin / installer.DROPIN_NAME).exists())
        self.assertEqual(self.target.read_bytes(), target_before)

    def test_rollback_refuses_to_overwrite_operator_modified_asset(self):
        installer.install_bundle(**self.kwargs)
        installed = self.libexec / installer.LAUNCHER_NAME
        installed.write_bytes(b"unexpected replacement")
        with self.assertRaisesRegex(ValueError, "rollback_target_unmanaged"):
            installer.rollback_bundle(self.libexec, self.dropin)
        self.assertEqual(installed.read_bytes(), b"unexpected replacement")
        self.assertTrue((self.libexec / installer.BACKUP_NAME).is_dir())

    def test_verify_fails_closed_on_changed_dropin_or_target(self):
        installer.install_bundle(**self.kwargs)
        path = self.dropin / installer.DROPIN_NAME
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "installed_dropin_mismatch"):
            installer.verify_bundle(**self.kwargs)
        path.write_bytes(self.dropin_bytes)
        self.target.write_text("changed target\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "target_receipt_mismatch"):
            installer.verify_bundle(**self.kwargs)

    def test_invalid_or_incomplete_target_receipt_fails_before_writes(self):
        self.kwargs["target_receipt"] = {"sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "target_receipt_invalid"):
            installer.install_bundle(**self.kwargs)
        self.assertEqual(list(self.libexec.iterdir()), [])
        self.assertEqual(list(self.dropin.iterdir()), [])

    def test_ci_selectors_and_job_cover_new_install_contract(self):
        workflow = (HERE.parents[2] / ".github/workflows/github-ops-mcp-ci.yml").read_text(
            encoding="utf-8")
        for path in ("ops/harness/landlock/install_zari213_hermes_task_launcher.py",
                     "ops/harness/landlock/test_zari213_launcher_install.py",
                     "ops/systemd/multica-daemon-zar-prod.service.d/"
                     "70-zari213-hermes-task-landlock.conf"):
            with self.subTest(path=path):
                self.assertEqual(workflow.count("'" + path + "'"), 2)
        self.assertIn("python3 -m unittest discover -s ops/harness/landlock "
                      "-p 'test_zari213_*.py' -v", workflow)

    def test_manifest_cannot_point_at_another_launcher_target(self):
        self.kwargs["target_path"] = str(self.root / "other-hermes")
        with self.assertRaisesRegex(ValueError, "target_path_not_approved"):
            installer.install_bundle(**self.kwargs)
        self.assertEqual(list(self.libexec.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
