"""Run the actual verified RepoWise success-path stage cleanup in an isolated fixture."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

SOURCE = pathlib.Path(__file__).with_name("repowise_github_sync.sh")


class VerifiedStagePruneTests(unittest.TestCase):
    def run_fixture(self, bad_manifest=False, no_backup=False):
        with tempfile.TemporaryDirectory(prefix="repowise-stage-prune-") as temp:
            root = pathlib.Path(temp)
            live = root / "live"
            live.mkdir()
            script = SOURCE.read_text()
            marker = "\nVERIFIED=1\nPROMOTED=0\nunset REPOWISE_API_KEY REPOWISE_EMBEDDER\n"
            self.assertEqual(script.count(marker), 1)
            tail = script[script.index(marker) + 1:]
            prefix = """
set -Eeuo pipefail
BASE="$1"
LIVE="$BASE/live"
STAMP=20261128T000000Z
STAGE="$BASE/staging-sync-$STAMP-$$"
BACKUP="$BASE/rollback/sync-$STAMP-$$"
PRODUCT_SHA=pinned-product
HARNESS_SHA=pinned-harness
mkdir -p "$STAGE/harness" "$BACKUP/harness/.repowise" "$BACKUP/product/.repowise"
mkdir -p "$BASE/staging-sync-other"
printf retained > "$BASE/staging-sync-other/data"
printf snapshot > "$BACKUP/harness/.repowise/wiki.db"
printf snapshot > "$BACKUP/product/.repowise/wiki.db"
python3 - "$STAGE" "$BACKUP" "$LIVE" "$2" <<'PYTHON_TEST'
import json, pathlib, sys
stage, backup, live = map(pathlib.Path, sys.argv[1:4])
bad = sys.argv[4] == 'yes'
(backup / 'manifest.json').write_text(json.dumps({
 'version': 1, 'stage_root': str(stage if not bad else live), 'live_root': str(live)}))
PYTHON_TEST
if [ "$3" = yes ]; then rm "$BACKUP/manifest.json"; fi
fail() { echo "FAIL_CLOSED $*" >&2; exit 2; }
archive_verified_rollback() { test -f "$1/.verified-archive-ready" || return 1; echo "ARCHIVE_CALLED"; }
"""
            result = subprocess.run(
                ["bash", "-c", prefix + "\n" + tail, "bash", str(root),
                 "yes" if bad_manifest else "no", "yes" if no_backup else "no"],
                text=True, capture_output=True, timeout=15
            )
            backups = list((root / "rollback").glob("sync-*"))
            stages = list(root.glob("staging-sync-*"))
            self.assertEqual(len(backups), 1)
            self.assertTrue((backups[0] / "harness/.repowise/wiki.db").is_file())
            self.assertTrue((backups[0] / "product/.repowise/wiki.db").is_file())
            self.assertTrue((root / "staging-sync-other/data").is_file())
            return result, stages

    def test_positive_prunes_own_stage_and_preserves_rollback(self):
        p, stages = self.run_fixture()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("SYNC_STAGE_PRUNED verified=1", p.stdout)
        self.assertIn("SYNC_SUCCESS", p.stdout)
        self.assertIn("ARCHIVE_CALLED", p.stdout)
        self.assertEqual([x.name for x in stages], ["staging-sync-other"])

    def test_wrong_rollback_manifest_fails_closed_without_pruning(self):
        p, stages = self.run_fixture(bad_manifest=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("stage-cleanup-rollback-contract-failed", p.stderr)
        self.assertEqual(len(stages), 2)

    def test_missing_rollback_manifest_fails_closed_without_pruning(self):
        p, stages = self.run_fixture(no_backup=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("stage-cleanup-no-rollback-manifest", p.stderr)
        self.assertEqual(len(stages), 2)

    def test_cleanup_only_after_all_live_verification_gates(self):
        s = SOURCE.read_text()
        self.assertLess(s.index('check-live --product-sha'), s.index('SYNC_STAGE_PRUNED'))
        self.assertLess(s.index('SYNC_STORE_OK'), s.index('SYNC_STAGE_PRUNED'))
        self.assertLess(s.index('VERIFIED=1'), s.index('SYNC_STAGE_PRUNED'))
        self.assertLess(s.index('PROMOTED=0\nunset REPOWISE_API_KEY'), s.index('SYNC_STAGE_PRUNED'))
        self.assertIn('rm -rf --one-file-system -- "$STAGE"', s)
        self.assertNotIn('rm -rf --one-file-system -- "$BACKUP"', s)



class R2RollbackArchiveTests(unittest.TestCase):
    def run_archive(self, mode="ok", marked=True, correct_bucket=True, symlink=False):
        script = SOURCE.read_text()
        function = script.split("# BEGIN VERIFIED_R2_ROLLBACK_ARCHIVE\n", 1)[1].split(
            "# END VERIFIED_R2_ROLLBACK_ARCHIVE", 1)[0]
        with tempfile.TemporaryDirectory(prefix="repowise-archive-test-") as temp:
            root = pathlib.Path(temp)
            backup = root / "rollback" / "sync-20261130T000000Z-123"
            backup.mkdir(parents=True)
            (backup / "manifest.json").write_text('{"version":1}')
            (backup / "wiki.db").write_bytes(b"fixture database")
            if marked:
                (backup / ".verified-archive-ready").write_text("verified\n")
            if symlink:
                (backup / "foreign").symlink_to(root / "foreign")
            (root / "foreign").write_text("preserve")
            bindir = root / "bin"
            bindir.mkdir()
            restic = bindir / "restic"
            restic.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
mode = os.environ.get("TEST_RESTIC_MODE")
if "backup" in args:
    if mode == "upload-failure": sys.exit(7)
    print(json.dumps({"message_type": "summary", "snapshot_id": "a" * 64}))
elif "dump" in args:
    if mode == "corrupt": sys.stdout.buffer.write(b"corrupt")
    else: sys.stdout.buffer.write(pathlib.Path(args[-1]).read_bytes())
else:
    sys.exit(4)
""")
            restic.chmod(0o700)
            config = root / "restic.env"
            bucket = "bacupcoolify" if correct_bucket else "other"
            config.write_text(f"RESTIC_REPOSITORY=s3:https://test.r2.cloudflarestorage.com/{bucket}/restic\n")
            env = dict(os.environ, PATH=str(bindir) + ":" + os.environ["PATH"], TEST_RESTIC_MODE=mode)
            result = subprocess.run(
                ["bash", "-c", function + '\nBASE="$1"; archive_verified_rollback "$2" "$3"',
                 "bash", str(root), str(backup), str(config)],
                env=env, text=True, capture_output=True, timeout=20)
            self.assertEqual((root / "foreign").read_text(), "preserve")
            if backup.exists():
                self.assertEqual((backup / "wiki.db").read_bytes(), b"fixture database")
            return result, backup.exists()

    def test_verified_archive_readback_removes_only_own_backup(self):
        result, exists = self.run_archive()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(exists)
        self.assertIn("ROLLBACK_R2_VERIFIED", result.stdout)

    def test_failed_or_unverified_archive_preserves_local_recovery(self):
        for kwargs in ({"mode": "upload-failure"}, {"mode": "corrupt"},
                       {"marked": False}, {"correct_bucket": False}, {"symlink": True}):
            with self.subTest(**kwargs):
                result, exists = self.run_archive(**kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(exists)
                self.assertNotIn("ROLLBACK_R2_VERIFIED", result.stdout)

    def test_retry_uses_verified_marker_and_does_not_run_in_stage_only_mode(self):
        script = SOURCE.read_text()
        self.assertIn('if [[ $STAGE_ONLY != 1 ]]; then', script)
        self.assertIn('[[ -f "$archived/.verified-archive-ready" ]] || continue', script)
        self.assertLess(script.index('SYNC_STAGE_PRUNED verified=1'),
                        script.index('printf \'verified\\n\' > "$BACKUP/.verified-archive-ready"'))


if __name__ == "__main__":
    unittest.main()
