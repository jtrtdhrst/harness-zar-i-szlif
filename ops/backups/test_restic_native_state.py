#!/usr/bin/env python3
"""Regression for the existing R2 fleet timer's Multica/Hermes durable state."""
from pathlib import Path
import re
import unittest

SCRIPT = (Path(__file__).parent / "restic-r2-backup.sh").read_text()


class FleetBackupScope(unittest.TestCase):
    def test_existing_fleet_and_retention_preserved(self):
        for needle in (
            "/var/lib/docker/volumes",
            "/home/opencode/.local/share/docker/volumes",
            "/root/coolify-secrets/restic-r2.env",
            "restic --no-cache backup --retry-lock 20m --tag fleet-coverage",
            "restic --no-cache forget --retry-lock 20m --tag fleet-coverage",
            "--keep-daily 7 --keep-weekly 4 --keep-monthly 6",
            "/usr/local/sbin/supabase-db-backup-r2",
        ):
            self.assertIn(needle, SCRIPT)

    def test_exact_native_state_roots_without_recursive_cache(self):
        self.assertIn(
            "role_candidates=(/srv/multica-zar/hermes-native-agent-homes "
            "/srv/multica-zar/.multica/profiles/zar-prod)", SCRIPT
        )
        self.assertIn('"\u0024{extra_candidates[@]}" "\u0024{role_candidates[@]}"', SCRIPT)
        # A cache directory is skipped only after a real CACHEDIR.TAG marker
        # with the standard signature; unknown/unmarked paths remain included.
        self.assertIn('if [[ -d "$uv_dir" && ! -L "$uv_dir" && -f "$uv_dir/CACHEDIR.TAG" ]]', SCRIPT)
        self.assertIn("Signature: 8a477f597d28d172789f06886806bc55", SCRIPT)
        self.assertIn('uv_excludes+=(--exclude "$uv_dir/**")', SCRIPT)
        self.assertIn('"${uv_excludes[@]}" "${volumes[@]}" "${rootless[@]}" "${extras[@]}"', SCRIPT)
        self.assertIn('timeout --signal=TERM --kill-after=30s 20m', SCRIPT)
        self.assertNotIn("--exclude '/srv/multica-zar/hermes-native-agent-homes/**/cache/uv/**'", SCRIPT)
        for excluded in ("installs", "logs", "sessions", "tools"):
            self.assertNotIn("--exclude '/srv/multica-zar/hermes-native-agent-homes/**/" + excluded, SCRIPT)

    def test_no_new_destination_or_unscoped_exclusions(self):
        self.assertNotIn("create bucket", SCRIPT.lower())
        self.assertNotIn("aws s3", SCRIPT.lower())
        self.assertNotIn("rclone", SCRIPT.lower())
        self.assertNotIn("restic init", SCRIPT.lower())
        self.assertNotIn("--exclude '**/cache/**'", SCRIPT)
        self.assertNotRegex(SCRIPT, r"(?m)^\s*(?:rm|docker\s+(?:prune|system\s+prune))\b")


if __name__ == "__main__":
    unittest.main()
