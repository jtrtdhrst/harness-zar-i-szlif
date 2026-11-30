#!/usr/bin/env python3
"""Regression for source-managed R2 fleet timer's explicit agent state scope."""
from pathlib import Path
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

    def test_durable_agent_role_scope_is_explicit_and_fail_closed(self):
        self.assertIn("/srv/multica-zar/.multica/profiles/zar-prod/config.json", SCRIPT)
        self.assertIn("/srv/multica-zar/.multica/profiles/zar-prod/hermes-state", SCRIPT)
        self.assertIn("/srv/multica-zar/.multica/profiles/zar-prod/hermes-session", SCRIPT)
        self.assertIn("role_root=/srv/multica-zar/hermes-native-agent-homes", SCRIPT)
        for part in (
            '"$role_home"/auth.json',
            '"$role_home"/.env',
            '"$role_home"/SOUL.md',
            '"$role_home"/memories',
            '"$role_home"/profiles/*/config.yaml',
            '"$role_home"/profiles/*/auth.json',
            '"$role_home"/profiles/*/state.db',
            '"$role_home"/profiles/*/state.db-wal',
            '"$role_home"/profiles/*/sessions',
        ):
            self.assertIn(part, SCRIPT)
        self.assertIn('[[ -d "$role_home" && ! -L "$role_home" ]]', SCRIPT)
        self.assertIn('if (( role_count < 6 ))', SCRIPT)
        self.assertIn("NATIVE_MULTICA_STATE_MISSING", SCRIPT)
        self.assertIn('"${native_candidates[@]}"', SCRIPT)

    def test_bounded_execution_no_unreviewed_exclusion(self):
        self.assertIn("timeout --signal=TERM --kill-after=30s 20m", SCRIPT)
        self.assertNotIn("--exclude", SCRIPT)
        for forbidden in ("restic init", "create bucket", "rclone", "aws s3", "docker system prune"):
            self.assertNotIn(forbidden, SCRIPT.lower())


if __name__ == "__main__":
    unittest.main()
