#!/usr/bin/env python3
"""Regression tests for existing fleet R2 timer and native role-state admission."""
from pathlib import Path
import re
import sqlite3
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

    def test_alpha_moves_durable_paths_are_explicit_and_narrow(self):
        expected = (
            "/home/n8n-dl/bin/owner_video_job.py",
            "/home/n8n-dl/bin/youtube_r2_ingest.py",
            "/home/n8n-dl/bin/r2_to_openshorts.py",
            "/home/n8n-dl/.alpha-moves-r2/media-receipts",
            "/home/n8n-dl/state/shorts_delivery_v61.sqlite",
            "/srv/alpha-moves-render/v1/releases/20261210-source-intake-v73/source_preflight_v73.py",
        )
        for path in expected:
            self.assertIn(path, SCRIPT)
        candidates = SCRIPT.split("extra_candidates=(", 1)[1].split(")", 1)[0].split()
        self.assertNotIn("/home/n8n-dl", candidates)
        self.assertNotIn("/srv/alpha-moves-render", candidates)
        self.assertNotIn("/home/n8n-dl/state/shorts_delivery_v61.sqlite", candidates)
        self.assertNotIn("/home/n8n-dl/state/shorts_delivery_v61.sqlite-wal", candidates)
        self.assertIn('alpha_moves_sqlite_wal="${alpha_moves_sqlite_database}-wal"', SCRIPT)
        self.assertIn("--stdin-from-command", SCRIPT)
        self.assertIn("RESTIC_STDIN_FROM_COMMAND_UNSUPPORTED", SCRIPT)
        self.assertIn("RESTIC_NESTED_STDIN_FILENAME_UNSUPPORTED", SCRIPT)
        self.assertIn('--stdin-filename "$alpha_moves_sqlite_database"', SCRIPT)
        self.assertIn("--tag fleet-coverage --tag alpha-moves-sqlite", SCRIPT)

    def test_extra_candidate_selector_keeps_existing_only_positive_and_negative(self):
        start = SCRIPT.index("collect_existing_candidates() {")
        end = SCRIPT.index("\n}\n", start) + 3
        selector = SCRIPT[start:end]
        with tempfile.TemporaryDirectory() as temp:
            existing = Path(temp) / "durable-receipt"
            existing.write_text("receipt")
            absent = Path(temp) / "not-created"
            command = ("extras=(); " + selector + "\n" +
                       'collect_existing_candidates "$1" "$2"; '
                       'printf "%s\\n" "${extras[@]}"')
            result = subprocess.run(
                ["bash", "-c", command, "bash", str(existing), str(absent)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [str(existing)])

    def test_sqlite_online_snapshot_preserves_committed_wal_rows_after_checkpoint(self):
        marker = "sqlite_backup_command=\"$(cat <<'SQLITE_COMMAND'\n"
        start = SCRIPT.index(marker) + len(marker)
        end = SCRIPT.index("\nSQLITE_COMMAND\n)", start)
        command = SCRIPT[start:end]
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "shorts_delivery_v61.sqlite"
            connection = sqlite3.connect(source)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA wal_autocheckpoint=0")
            connection.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, value TEXT)")
            connection.execute("INSERT INTO jobs (value) VALUES (?)", ("committed-before-snapshot",))
            connection.commit()
            wal = Path(str(source) + "-wal")
            self.assertTrue(wal.exists())
            self.assertGreater(wal.stat().st_size, 0)

            result = subprocess.run(
                ["bash", "-c", command, "bash", str(source)],
                capture_output=True, timeout=20, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            restored_path = Path(temp) / "restored.sqlite"
            restored_path.write_bytes(result.stdout)

            # Advance/checkpoint the live database after the snapshot artifact
            # was made; the committed WAL row must still be in the R2 input.
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            connection.execute("INSERT INTO jobs (value) VALUES (?)", ("after-snapshot",))
            connection.commit()
            connection.close()

            restored = sqlite3.connect(restored_path)
            rows = restored.execute("SELECT value FROM jobs ORDER BY id").fetchall()
            integrity = restored.execute("PRAGMA integrity_check").fetchone()
            restored.close()
            self.assertEqual(rows, [("committed-before-snapshot",)])
            self.assertEqual(integrity, ("ok",))

            missing = subprocess.run(
                ["bash", "-c", command, "bash", str(Path(temp) / "missing.sqlite")],
                capture_output=True, timeout=20, check=False,
            )
            self.assertNotEqual(missing.returncode, 0)

    def test_main_sqlite_gate_fails_closed_for_missing_database_before_success(self):
        start = SCRIPT.index(
            "alpha_moves_sqlite_database=/home/n8n-dl/state/shorts_delivery_v61.sqlite"
        )
        end = SCRIPT.index("sqlite_backup_command=", start)
        admission = SCRIPT[start:end].replace(
            "alpha_moves_sqlite_database=/home/n8n-dl/state/shorts_delivery_v61.sqlite",
            'alpha_moves_sqlite_database="$TEST_SQLITE_DATABASE"',
            1,
        ).replace(
            "! -d /home/n8n-dl/state",
            '! -d "$TEST_SQLITE_STATE_DIR"',
            1,
        )
        command = (
            "set -euo pipefail\n"
            'TEST_SQLITE_DATABASE="$1"\n'
            'TEST_SQLITE_STATE_DIR="${TEST_SQLITE_DATABASE%/*}"\n'
            + admission
            + 'echo "SQLITE_PRESENT=$alpha_moves_sqlite_present"\n'
            + 'echo "FLEET_BACKUP_SUCCESS=YES"\n'
        )
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "shorts_delivery_v61.sqlite"
            wal = Path(str(database) + "-wal")
            for fixture in ("both_missing", "wal_only"):
                wal.unlink(missing_ok=True)
                if fixture == "wal_only":
                    wal.write_bytes(b"orphaned WAL")
                result = subprocess.run(
                    ["bash", "-c", command, "bash", str(database)],
                    capture_output=True, text=True, timeout=20, check=False,
                )
                self.assertNotEqual(result.returncode, 0, fixture)
                self.assertNotIn("FLEET_BACKUP_SUCCESS=YES", result.stdout, fixture)
                self.assertIn("ALPHA_MOVES_SQLITE_DATABASE_MISSING", result.stderr)

            wal.unlink(missing_ok=True)
            connection = sqlite3.connect(database)
            connection.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY)")
            connection.commit()
            connection.close()
            accepted = subprocess.run(
                ["bash", "-c", command, "bash", str(database)],
                capture_output=True, text=True, timeout=20, check=False,
            )
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertIn("SQLITE_PRESENT=1", accepted.stdout)
            self.assertIn("FLEET_BACKUP_SUCCESS=YES", accepted.stdout)

    def test_sqlite_restic_failure_does_not_emit_fleet_success(self):
        start = SCRIPT.index("if (( alpha_moves_sqlite_present )); then\n  restic_version=")
        end = SCRIPT.index('\necho "FLEET_BACKUP_SUCCESS=YES"', start)
        backup_sequence = SCRIPT[start:end]
        command = (
            "set -euo pipefail\n"
            "restic_calls=0\n"
            "timeout() { shift 3; \"$@\"; }\n"
            "restic() { if [[ \"$1\" == version ]]; then "
            "printf 'restic %s\\n' \"$TEST_RESTIC_VERSION\"; return 0; fi; "
            "if [[ \"$1\" == backup && \"$2\" == --help ]]; then "
            "printf '%s\\n' --stdin-from-command; return 0; fi; "
            "restic_calls=$((restic_calls + 1)); return 42; }\n"
            "uv_cache_excludes=(); volumes=(); rootless=(); extras=(); native_candidates=()\n"
            "alpha_moves_sqlite_present=1\n"
            "alpha_moves_sqlite_database=/not-opened-by-stub.sqlite\n"
            "sqlite_backup_command=true\n"
            "TEST_RESTIC_VERSION=0.19.1\n"
            'echo "FLEET_BACKUP_COMPLETE=test"\n'
            + backup_sequence
            + '\necho "FLEET_BACKUP_SUCCESS=YES"\n'
        )
        result = subprocess.run(
            ["bash", "-c", command],
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FLEET_BACKUP_COMPLETE=", result.stdout, result.stderr)
        self.assertNotIn("FLEET_BACKUP_SUCCESS=YES", result.stdout)

        unsupported = subprocess.run(
            ["bash", "-c", command.replace("TEST_RESTIC_VERSION=0.19.1", "TEST_RESTIC_VERSION=0.18.0")],
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertNotEqual(unsupported.returncode, 0)
        self.assertIn("RESTIC_NESTED_STDIN_FILENAME_UNSUPPORTED", unsupported.stderr)
        self.assertNotIn("FLEET_BACKUP_SUCCESS=YES", unsupported.stdout)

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
        self.assertIn("native_backed_legacy_link", SCRIPT)
        self.assertIn("/srv/multica-zar/hermes-clean-20261127/data", SCRIPT)
        self.assertIn("NATIVE_ROLE_ROOT_UNTRUSTED", SCRIPT)
        self.assertIn("native_role_count < 6", SCRIPT)
        self.assertIn('"${native_candidates[@]}"', SCRIPT)
        self.assertIn("timeout --signal=TERM --kill-after=30s 5h \\\n  restic --no-cache backup", SCRIPT)
        self.assertIn('for uv_cache in "$volume/cache/uv" "$volume/root/.cache/uv"; do', SCRIPT)
        self.assertIn('[[ -d "$uv_cache" && ! -L "$uv_cache" ]]', SCRIPT)
        self.assertIn('uv_cache_excludes+=(--exclude "$uv_cache")', SCRIPT)
        self.assertIn('"${uv_cache_excludes[@]}" "${volumes[@]}"', SCRIPT)
        limits = re.findall(r"timeout --signal=TERM --kill-after=30s (\d+)([hm])", SCRIPT)
        self.assertEqual(limits, [("5", "h"), ("10", "m"), ("20", "m"), ("10", "m")])
        budget_seconds = sum(int(value) * (3600 if unit == "h" else 60) for value, unit in limits)
        self.assertLess(budget_seconds + len(limits) * 30, 6 * 3600)
        self.assertIn("timeout --signal=TERM --kill-after=30s 20m \\\n  restic --no-cache forget", SCRIPT)
        self.assertIn("timeout --signal=TERM --kill-after=30s 10m /usr/local/sbin/supabase-db-backup-r2", SCRIPT)
        self.assertLess(SCRIPT.index("restic --no-cache backup"), SCRIPT.index("FLEET_BACKUP_SUCCESS=YES"))
        self.assertLess(SCRIPT.index("--stdin-from-command"), SCRIPT.index("FLEET_BACKUP_SUCCESS=YES"))
        self.assertLess(SCRIPT.index("/usr/local/sbin/supabase-db-backup-r2"), SCRIPT.index("FLEET_BACKUP_SUCCESS=YES"))
        self.assertLess(SCRIPT.index("restic --no-cache forget"), SCRIPT.index("FLEET_BACKUP_SUCCESS=YES"))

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
            legacy = top / "trusted-legacy"
            legacy.mkdir()
            (legacy / "auth.json").write_text("trusted")
            (legacy / "SOUL.md").write_text("trusted")
            for number in range(6):
                role = role_root / ("role-" + str(number))
                profile = role / "profiles" / ("role-" + str(number))
                profile.mkdir(parents=True)
                (role / "auth.json").write_text("inside")
                (role / "memories").mkdir()
                (profile / "config.yaml").write_text("inside")
                (profile / "auth.json").symlink_to("../../auth.json")

            def collect(root=role_root, state=multica, trusted=legacy):
                command = (functions + chr(10) +
                           'collect_native_candidates "$1" "$2" "$3" && '
                           'printf "%s\n" "${native_candidates[@]}"')
                return subprocess.run(
                    ["bash", "-c", command, "bash", str(root), str(state), str(trusted)],
                    capture_output=True, text=True, check=False,
                )

            self.assertEqual(collect().returncode, 0)
            # The live Hermes bootstrap links a role's auth/SOUL files to a
            # fixed, approved state root. Save the link AND exact referent.
            root_auth = role_root / "role-0" / "auth.json"
            root_auth.unlink()
            root_auth.symlink_to(legacy / "auth.json")
            accepted = collect()
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertIn(str(legacy / "auth.json"), accepted.stdout)
            # Role-scoped legacy targets are allowed only for the SAME role.
            # The old basename+trusted-root guard wrongly accepted role-1.
            root_env = role_root / "role-0" / ".env"
            own_env = legacy / "profiles" / "role-0" / ".env"
            other_env = legacy / "profiles" / "role-1" / ".env"
            own_env.parent.mkdir(parents=True)
            other_env.parent.mkdir(parents=True)
            own_env.write_text("same-role")
            other_env.write_text("other-role")
            root_env.symlink_to(own_env)
            allowed = collect()
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            root_env.unlink()
            root_env.symlink_to(other_env)
            denied = collect()
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("NATIVE_ROLE_LINK_ESCAPE", denied.stderr)
            root_env.unlink()

            root_auth.unlink()
            root_auth.symlink_to(foreign / "secret")
            self.assertNotEqual(collect().returncode, 0)
            root_auth.unlink()
            root_auth.symlink_to(legacy / "SOUL.md")  # Name mismatch denied.
            self.assertNotEqual(collect().returncode, 0)
            root_auth.unlink()
            root_auth.write_text("inside")
            root_auth.unlink()
            root_auth.symlink_to(legacy / "auth.json")
            self.assertNotEqual(collect(trusted=foreign).returncode, 0)
            root_auth.unlink()
            root_auth.write_text("inside")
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

    def test_uv_cache_exclusion_matches_active_volume_layout_and_rejects_symlinks(self):
        start = SCRIPT.index("uv_cache_excludes=()")
        end = SCRIPT.index("rootless=()", start)
        collector = SCRIPT[start:end]
        with tempfile.TemporaryDirectory() as temp:
            volume = Path(temp) / "_data"
            active_cache = volume / "cache" / "uv"
            active_cache.mkdir(parents=True)
            (volume / "persistent.db").write_text("must remain included")
            (volume / "root" / ".cache" / "uv").mkdir(parents=True)

            def collect():
                command = ('volume="$1"; volumes=("$volume"); ' + collector +
                           'printf "%s\\n" "${uv_cache_excludes[@]}"')
                return subprocess.run(
                    ["bash", "-c", command, "bash", str(volume)],
                    capture_output=True, text=True, check=False,
                )

            result = collect()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [
                "--exclude", str(active_cache),
                "--exclude", str(volume / "root" / ".cache" / "uv"),
            ])
            self.assertTrue((volume / "persistent.db").is_file())

            active_cache.rmdir()
            outside = Path(temp) / "outside-cache"
            outside.mkdir()
            (volume / "cache" / "uv").symlink_to(outside, target_is_directory=True)
            linked = collect()
            self.assertEqual(linked.returncode, 0, linked.stderr)
            self.assertEqual(linked.stdout.splitlines(), [
                "--exclude", str(volume / "root" / ".cache" / "uv"),
            ])


if __name__ == "__main__":
    unittest.main()
