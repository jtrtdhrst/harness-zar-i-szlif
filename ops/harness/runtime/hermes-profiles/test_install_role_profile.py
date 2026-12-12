"""Adversarial tests for the on-demand native Hermes profile installer."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("install_role_profile.py")
SPEC = importlib.util.spec_from_file_location("install_role_profile", MODULE_PATH)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def test_role_mapping_is_fixed_and_one_profile_per_invocation(self):
        self.assertEqual(len(installer.ROLE_MAP), 4)
        self.assertEqual(
            installer.ROLE_MAP["harness-engineer"],
            ("harness-engineer.config.yaml", "harness-engineer/profiles/harness-engineer/config.yaml"),
        )
        self.assertNotIn("root", installer.ROLE_MAP)

    def test_current_active_task_blocks_installation(self):
        with patch.object(installer, "json_command", side_effect=[
            [{"id": "agent-1", "name": "Harness Engineer"}],
            [{"id": "task-1", "status": "running", "created_at": "2026-12-12T00:00:00Z"}],
        ]):
            with self.assertRaisesRegex(installer.Denied, "role_tasks_not_drained"):
                installer.verify_tasks_drained("harness-engineer")

    def test_non_active_role_task_allows_drain_check(self):
        with patch.object(installer, "json_command", side_effect=[
            [{"id": "agent-1", "name": "Harness Engineer"}],
            [{"id": "task-1", "status": "completed"}],
        ]):
            installer.verify_tasks_drained("harness-engineer")

    def test_atomic_install_keeps_private_backup_and_original_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dest = base / "role" / "profiles" / "harness-engineer" / "config.yaml"
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"old-config")
            os.chmod(dest, 0o600)
            os.chown(dest, 997, 997)
            backup_root = base / "backups"
            backup = Path(installer.atomic_replace(
                dest, b"new-config", installer.sha256(b"old-config"), backup_root
            ))
            self.assertEqual(dest.read_bytes(), b"new-config")
            self.assertEqual(dest.stat().st_uid, 997)
            self.assertEqual(dest.stat().st_gid, 997)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.read_bytes(), b"old-config")
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup_root.stat().st_mode & 0o777, 0o700)

    def test_drift_is_refused_before_backup_or_mutation(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dest = base / "role" / "profiles" / "harness-engineer" / "config.yaml"
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"unexpected")
            os.chmod(dest, 0o600)
            os.chown(dest, 997, 997)
            with self.assertRaisesRegex(installer.Denied, "installed_profile_drift"):
                installer.atomic_replace(dest, b"new", installer.sha256(b"expected"), base / "backups")
            self.assertEqual(dest.read_bytes(), b"unexpected")
            self.assertFalse((base / "backups").exists())

    def test_symlink_destination_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            actual = base / "real.yaml"
            actual.write_bytes(b"old")
            dest = base / "config.yaml"
            dest.symlink_to(actual)
            with self.assertRaisesRegex(installer.Denied, "profile_destination_symlink_refused"):
                installer.atomic_replace(dest, b"new", installer.sha256(b"old"), base / "backups")
            self.assertEqual(actual.read_bytes(), b"old")

    def test_unknown_role_cannot_be_mapped(self):
        with self.assertRaises(KeyError):
            installer.ROLE_MAP["administrator"]

    def test_protected_main_pr_requires_independent_exact_head_review_and_required_checks(self):
        source = "a" * 40
        head = "b" * 40
        evidence = [
            [{"number": 12, "merged_at": "2026-12-12T10:00:00Z", "merge_commit_sha": source,
              "base": {"ref": "main"}, "head": {"sha": head}}],
            [{"state": "APPROVED", "commit_id": head, "user": {"login": "multica-zar-i-szlif[bot]"}}],
            [{"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True,
                "required_status_checks": [{"context": "required-check", "integration_id": 15368}],
            }}],
            {"check_runs": [{"name": "required-check", "conclusion": "success", "app": {"id": 15368}}]},
        ]
        with patch.object(installer, "json_command", side_effect=evidence):
            self.assertEqual(installer.verify_pr_review_and_checks(source), (12, head))

    def test_release_gate_requires_coo_stage_before_native_gate(self):
        with patch.object(installer, "json_command", return_value={"status": "in_progress", "assignee_id": "wrong"}):
            with patch.object(installer, "run") as native_gate:
                with self.assertRaisesRegex(installer.Denied, "coo_release_stage_not_admitted"):
                    installer.verify_issue_and_release("01a2672e-4f68-7434-b230-af07ae42546b", "a" * 40, 12, "b" * 40)
                native_gate.assert_not_called()

    def test_required_check_from_wrong_integration_is_denied(self):
        source = "a" * 40
        head = "b" * 40
        evidence = [
            [{"number": 12, "merged_at": "2026-12-12T10:00:00Z", "merge_commit_sha": source,
              "base": {"ref": "main"}, "head": {"sha": head}}],
            [{"state": "APPROVED", "commit_id": head, "user": {"login": "multica-zar-i-szlif[bot]"}}],
            [{"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True,
                "required_status_checks": [{"context": "required-check", "integration_id": 15368}],
            }}],
            {"check_runs": [{"name": "required-check", "conclusion": "success", "app": {"id": 1}}]},
        ]
        with patch.object(installer, "json_command", side_effect=evidence):
            with self.assertRaisesRegex(installer.Denied, "required_exact_head_checks_not_green"):
                installer.verify_pr_review_and_checks(source)

    def test_readback_failure_restores_exact_prior_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dest = base / "role" / "profiles" / "harness-engineer" / "config.yaml"
            dest.parent.mkdir(parents=True)
            original = b"old-config"
            dest.write_bytes(original)
            os.chmod(dest, 0o600)
            os.chown(dest, 997, 997)
            old_hash = installer.sha256(original)
            with patch.object(installer, "sha256", side_effect=[old_hash, "wrong", "expected"]):
                with self.assertRaisesRegex(installer.Denied, "installed_profile_readback_mismatch"):
                    installer.atomic_replace(dest, b"new-config", old_hash, base / "backups")
            self.assertEqual(dest.read_bytes(), original)
            self.assertEqual(dest.stat().st_uid, 997)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
