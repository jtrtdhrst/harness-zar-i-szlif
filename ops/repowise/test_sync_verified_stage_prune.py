"""Run the actual verified RepoWise success-path stage cleanup in an isolated fixture."""
import json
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


if __name__ == "__main__":
    unittest.main()
