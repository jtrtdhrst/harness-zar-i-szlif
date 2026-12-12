"""Focused safety tests for the one-shot Hermes profile installer."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

MODULE = Path(__file__).with_name("install_role_profile.py")
SPEC = importlib.util.spec_from_file_location("install_role_profile", MODULE)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class ProfileInstallTests(unittest.TestCase):
    def setUp(self):
        owners = patch.multiple(installer, PROFILE_UID=os.getuid(), ROOT_UID=os.getuid())
        owners.start()
        self.addCleanup(owners.stop)

    def test_allowlist_contains_only_four_documented_roles(self):
        self.assertEqual(set(installer.ROLE_MAP), {"harness-engineer", "engineer", "mcp-engineer", "ui-qa"})
        self.assertEqual(installer.ROLE_MAP["harness-engineer"][1],
                         "harness-engineer/profiles/harness-engineer/config.yaml")

    def test_active_native_role_task_blocks_preflight(self):
        with patch.object(installer, "json_command", side_effect=[
            [{"id": "agent-1", "name": "Harness Engineer"}],
            [{"id": "task-1", "status": "running", "created_at": "2026-12-12T00:00:00Z"}],
        ]):
            with self.assertRaisesRegex(installer.InstallDenied, "role_tasks_not_drained"):
                installer.ensure_drained("harness-engineer")

    def test_drained_role_passes_native_run_check(self):
        with patch.object(installer, "json_command", side_effect=[
            [{"id": "agent-1", "name": "Harness Engineer"}],
            [{"id": "task-1", "status": "completed"}],
        ]):
            installer.ensure_drained("harness-engineer")

    def test_installer_refuses_when_profile_directory_lock_is_held(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            lock_fd = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            installer.fcntl.flock(lock_fd, installer.fcntl.LOCK_EX | installer.fcntl.LOCK_NB)
            try:
                with patch.object(installer, "BACKUP_HOME", base / "backups"):
                    with self.assertRaisesRegex(installer.InstallDenied, "profile_install_in_progress"):
                        installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            finally:
                installer.fcntl.flock(lock_fd, installer.fcntl.LOCK_UN)
                os.close(lock_fd)
            self.assertEqual(destination.read_bytes(), b"old-profile")
            self.assertFalse((base / "backups").exists())

    def test_exact_byte_install_backup_atomic_replace_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            backups = base / "backups"
            with patch.object(installer, "BACKUP_HOME", backups):
                backup = Path(installer.install(destination, b"reviewed-profile", installer.sha256(b"old-profile")))
            self.assertEqual(destination.read_bytes(), b"reviewed-profile")
            self.assertEqual(destination.stat().st_uid, os.getuid())
            self.assertEqual(destination.stat().st_gid, os.getgid())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.read_bytes(), b"old-profile")
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backups.stat().st_mode & 0o777, 0o700)

    def test_changed_installed_baseline_is_refused_without_backup(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"drift")
            os.chmod(destination, 0o600)
            with patch.object(installer, "BACKUP_HOME", base / "backups"):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new", installer.sha256(b"expected"))
            self.assertEqual(destination.read_bytes(), b"drift")
            self.assertFalse((base / "backups").exists())

    def test_same_inode_concurrent_change_before_replace_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            original_inode = destination.stat().st_ino
            backups = base / "backups"
            real_write = installer._write_atomic

            def concurrent_edit_then_write(*args, **kwargs):
                fd = os.open(destination, os.O_WRONLY)
                try:
                    os.ftruncate(fd, 0)
                    os.write(fd, b"concurrent-change")
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return real_write(*args, **kwargs)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer, "_write_atomic", side_effect=concurrent_edit_then_write
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            self.assertEqual(destination.read_bytes(), b"concurrent-change")
            self.assertEqual(destination.stat().st_ino, original_inode)
            self.assertEqual(list(backups.iterdir()), [])

    def test_same_inode_change_after_pre_replace_check_is_restored_and_backed_up(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            backups = base / "backups"
            real_replace = os.replace
            calls = []

            def edit_at_replace(src, dst, *args, **kwargs):
                if not calls:
                    calls.append(1)
                    fd = os.open(destination, os.O_WRONLY)
                    try:
                        os.ftruncate(fd, 0)
                        os.write(fd, b"concurrent-change")
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                return real_replace(src, dst, *args, **kwargs)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer.os, "replace", side_effect=edit_at_replace
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            self.assertEqual(destination.read_bytes(), b"concurrent-change")
            rollback_files = list(backups.glob("*.rollback"))
            self.assertEqual(len(rollback_files), 1)
            self.assertEqual(rollback_files[0].read_bytes(), b"concurrent-change")

    def test_symlink_destination_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            target = base / "real.yaml"
            target.write_bytes(b"old")
            (base / "config.yaml").symlink_to(target)
            with self.assertRaisesRegex(installer.InstallDenied, "symlink_refused"):
                installer._check_no_symlink(base / "config.yaml")
            self.assertEqual(target.read_bytes(), b"old")

    def test_post_replace_failure_restores_exact_original_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            original = b"old-profile"
            destination.write_bytes(original)
            os.chmod(destination, 0o600)
            backups = base / "backups"
            real_write = installer._write_atomic
            calls = []

            def corrupt_after_first_write(*args, **kwargs):
                calls.append(1)
                real_write(*args, **kwargs)
                if len(calls) == 1:
                    fd = os.open(args[1], os.O_WRONLY, dir_fd=args[0])
                    os.write(fd, b"bad")
                    os.close(fd)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer, "_write_atomic", side_effect=corrupt_after_first_write
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_readback_mismatch"):
                    installer.install(destination, b"new-profile", installer.sha256(original))
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(destination.stat().st_uid, os.getuid())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_wrong_blob_provenance_is_denied(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            with patch.object(installer, "git", side_effect=[
                str(repo), installer.REPO_URL, "", "a" * 40 + " refs/heads/main",
                "a" * 40, "c" * 40,
            ]):
                with self.assertRaisesRegex(installer.InstallDenied, "source_blob_sha_mismatch"):
                    installer.load_reviewed_source(repo, "harness-engineer", "a" * 40, "b" * 40)

    def test_source_provenance_passes_only_for_current_main_blob_and_readme_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            source_sha = "a" * 40
            blob_sha = "b" * 40
            source_path = "ops/harness/runtime/hermes-profiles/harness-engineer.config.yaml"
            target = str(installer.PROFILE_HOME / installer.ROLE_MAP["harness-engineer"][1])
            mapping = f"`{source_path}` -> `{target}`".encode()
            with patch.object(installer, "git", side_effect=[
                str(repo), installer.REPO_URL, "", source_sha + " refs/heads/main",
                source_sha, blob_sha, b"reviewed-yaml", mapping,
            ]):
                self.assertEqual(installer.load_reviewed_source(repo, "harness-engineer", source_sha, blob_sha),
                                 b"reviewed-yaml")

    def test_agent_container_is_not_host_root_even_when_uid_zero(self):
        with patch.object(installer.os, "geteuid", return_value=0), patch.object(
            Path, "exists", return_value=True
        ):
            self.assertFalse(installer.is_host_root())

    def test_unmapped_rootless_user_namespace_is_not_host_root(self):
        with patch.object(installer.os, "geteuid", return_value=0), patch.object(
            Path, "exists", return_value=False
        ), patch.object(Path, "read_text", return_value="0 997 1\n"):
            self.assertFalse(installer.is_host_root())

    def test_private_backup_can_be_read_for_operator_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            backup_root = Path(td) / "backups"
            backup_root.mkdir(mode=0o700)
            backup = backup_root / "before.rollback"
            backup.write_bytes(b"previous-profile")
            os.chmod(backup, 0o600)
            with patch.object(installer, "BACKUP_HOME", backup_root):
                self.assertEqual(installer.read_rollback_backup(backup), b"previous-profile")


if __name__ == "__main__":
    unittest.main()
