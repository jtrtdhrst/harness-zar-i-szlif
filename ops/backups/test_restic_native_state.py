#!/usr/bin/env python3
"""Regression tests for existing fleet R2 timer and native role-state admission."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = (Path(__file__).parent / "restic-r2-backup.sh").read_text()


class FleetBackupScope(unittest.TestCase):
    def test_existing_fleet_destinations_and_retention_preserved(self):
        for needle in (
            "/var/lib/docker/volumes",
            "/home/opencode/.local/share/docker/volumes",
            "/root/coolify-secrets/restic-r2.env",
            "/data/coolify",
            "/opt/repowise-knowledge",
            "restic --no-cache backup --retry-lock 20m --tag fleet-coverage",
            "restic --no-cache forget --retry-lock 20m --tag fleet-coverage",
            "--keep-daily 7 --keep-weekly 4 --keep-monthly 6",
            "/usr/local/sbin/supabase-db-backup-r2",
        ):
            self.assertIn(needle, SCRIPT)

    def test_durable_scope_is_explicit_and_bounded(self):
        for name in ("config.json", "hermes-state", "hermes-session"):
            self.assertIn('"$multica_root/' + name + '"', SCRIPT)
        for part in ('"$role_home"/auth.json', '"$role_home"/.env',
                     '"$role_home"/SOUL.md', '"$role_home"/memories',
                     '"$role_home"/profiles/*/config.yaml',
                     '"$role_home"/profiles/*/state.db',
                     '"$role_home"/profiles/*/sessions'):
            self.assertIn(part, SCRIPT)
        self.assertIn("NATIVE_MULTICA_LINK_ESCAPE", SCRIPT)
        self.assertIn("NATIVE_ROLE_LINK_ESCAPE", SCRIPT)
        self.assertIn("NATIVE_ROLE_ROOT_UNTRUSTED", SCRIPT)
        self.assertIn("native_role_count < 6", SCRIPT)
        self.assertIn('"${native_candidates[@]}"', SCRIPT)
        self.assertIn("timeout --signal=TERM --kill-after=30s 20m", SCRIPT)
        self.assertNotIn("--exclude", SCRIPT)

    def test_full_collection_denies_required_and_role_symlink_escape(self):
        start = SCRIPT.index("native_path_within_root() {")
        end = SCRIPT.index("collect_native_candidates /srv/", start)
        functions = SCRIPT[start:end]
        with tempfile.TemporaryDirectory() as temp:
            top = Path(temp)
            role_root = top / "roles"
            role_root.mkdir()
            multica = top / "multica"
            multica.mkdir()
            (multica / "config.json").write_text("{}")
            (multica / "hermes-state").mkdir()
            (multica / "hermes-session").mkdir()
            foreign = top / "foreign"
            foreign.mkdir()
            (foreign / "secret").write_text("outside")
            (foreign / "config.yaml").write_text("outside")
            for number in range(6):
                role = role_root / ("role-" + str(number))
                profile = role / "profiles" / "agent"
                profile.mkdir(parents=True)
                (role / "auth.json").write_text("inside")
                (role / "memories").mkdir()
                (profile / "config.yaml").write_text("inside")
                (profile / "auth.json").symlink_to("../../auth.json")

            def collect(root=role_root, state=multica):
                command = functions + chr(10) + 'collect_native_candidates "$1" "$2"'
                return subprocess.run(
                    ["bash", "-c", command, "bash", str(root), str(state)],
                    capture_output=True, text=True, check=False,
                )

            self.assertEqual(collect().returncode, 0)
            for name in ("config.json", "hermes-state", "hermes-session"):
                original = multica / name
                moved = multica / (name + ".original")
                original.rename(moved)
                original.symlink_to(foreign / ("secret" if name == "config.json" else "config.yaml"))
                self.assertNotEqual(collect().returncode, 0, name)
                original.unlink()
                moved.rename(original)

            (role_root / "role-0" / "profiles" / "escape").symlink_to(
                foreign, target_is_directory=True
            )
            self.assertNotEqual(collect().returncode, 0)
            self.assertNotEqual(collect(root=top / "foreign").returncode, 0)
            self.assertNotEqual(collect(root=top / "missing").returncode, 0)

    def test_no_new_backup_system_or_destructive_cleanup(self):
        for forbidden in ("restic init", "create bucket", "rclone", "aws s3",
                          "docker system prune", "rm -rf"):
            self.assertNotIn(forbidden, SCRIPT.lower())


if __name__ == "__main__":
    unittest.main()
