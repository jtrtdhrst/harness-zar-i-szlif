#!/usr/bin/env python3
"""Real disposable Git regression: transient index.lock retry, unexpected denial."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("repowise_github_sync.sh")
REAL_GIT = "/usr/bin/git"


class GitIndexLockRetry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="repowise-lock-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.live = self.root / "live"
        self.live.mkdir()
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.backup = self.root / "backup"
        self.backup.mkdir()
        self.shas = {}
        for repo in ("product", "harness"):
            path = self.live / repo
            path.mkdir()
            self.git("-C", str(path), "init", "-q", "-b", "main")
            (path / "tracked.txt").write_text("baseline\n")
            self.git("-C", str(path), "add", "tracked.txt")
            self.commit(path, "baseline")
            baseline = self.git("-C", str(path), "rev-parse", "HEAD").stdout.strip()
            expected = baseline
            if repo == "harness":
                self.git("-C", str(path), "switch", "-q", "-c", "candidate")
                (path / "tracked.txt").write_text("reviewed successor\n")
                self.git("-C", str(path), "add", "tracked.txt")
                self.commit(path, "successor")
                expected = self.git("-C", str(path), "rev-parse", "HEAD").stdout.strip()
                self.git("-C", str(path), "switch", "-q", "main")
            self.shas[repo] = baseline, expected
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "git").write_text("""#!/usr/bin/env python3
import os, pathlib, sys
args = sys.argv[1:]
if "merge" in args and "--ff-only" in args:
    count = pathlib.Path(os.environ["TEST_COUNTER"])
    n = int(count.read_text()) + 1 if count.exists() else 1
    count.write_text(str(n))
    mode = os.environ["TEST_MODE"]
    if mode == "persistent" or (mode == "transient" and n == 1):
        sys.stderr.write("error: Unable to create '" + os.environ["TEST_HARNESS"] + "/.git/index.lock': File exists.\\n")
        sys.exit(128)
    if mode == "nonlock":
        sys.stderr.write("fatal: unexpected Git ref error\\n")
        sys.exit(128)
os.execv("/usr/bin/git", ["git"] + args)
""")
        (self.bin / "git").chmod(0o755)
        self.counter = self.root / "attempts"

    def git(self, *args):
        return subprocess.run([REAL_GIT, *args], check=True, capture_output=True, text=True)

    def commit(self, path, message):
        self.git("-C", str(path), "-c", "user.email=fixture@example.invalid",
                 "-c", "user.name=Fixture", "commit", "-q", "-m", message)

    def execute(self, mode):
        source = SCRIPT.read_text()
        body = source.split("advance_live_sources() {", 1)[1].split("\n}", 1)[0]
        p0, p1 = self.shas["product"]
        h0, h1 = self.shas["harness"]
        runner = ("set -Eeuo pipefail\n"
                  'fail() { echo "SYNC_ERROR $*" >&2; exit 72; }\n'
                  'LIVE="$1"; STAGE="$2"; BACKUP="$3"\n'
                  'DECISIONS_REL=.repowise/decisions.yaml\n'
                  'DECISIONS_SAVE="$BACKUP/preserved-harness-decisions.yaml"\n'
                  f"BASELINE_PRODUCT_SHA={p0}\nPRODUCT_SHA={p1}\n"
                  f"BASELINE_HARNESS_SHA={h0}\nHARNESS_SHA={h1}\n"
                  "advance_live_sources() {" + body + "\n}\nadvance_live_sources\n")
        env = dict(os.environ, PATH=str(self.bin) + ":" + os.environ["PATH"],
                   TEST_MODE=mode, TEST_COUNTER=str(self.counter),
                   TEST_HARNESS=str(self.live / "harness"))
        return subprocess.run(["bash", "-c", runner, "bash", str(self.live),
                               str(self.stage), str(self.backup)], env=env,
                              capture_output=True, text=True, timeout=16)

    def current_harness(self):
        return self.git("-C", str(self.live / "harness"), "rev-parse", "HEAD").stdout.strip()

    def test_transient_live_repo_index_lock_then_exact_ff_passes(self):
        result = self.execute("transient")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.counter.read_text(), "2")
        self.assertIn("SOURCE_INDEX_LOCK_RETRY repo=harness attempt=1", result.stderr)
        self.assertEqual(self.current_harness(), self.shas["harness"][1])

    def test_persistent_live_repo_lock_exhausts_and_does_not_move_head(self):
        result = self.execute("persistent")
        self.assertEqual(result.returncode, 72)
        self.assertIn("source-index-lock-retries-exhausted repo=harness", result.stderr)
        self.assertEqual(self.counter.read_text(), "3")
        self.assertEqual(self.current_harness(), self.shas["harness"][0])

    def test_unrelated_git_error_fails_without_retry(self):
        result = self.execute("nonlock")
        self.assertEqual(result.returncode, 72)
        self.assertIn("source-fast-forward-failed repo=harness", result.stderr)
        self.assertNotIn("SOURCE_INDEX_LOCK_RETRY", result.stderr)
        self.assertEqual(self.counter.read_text(), "1")
        self.assertEqual(self.current_harness(), self.shas["harness"][0])

    def test_source_has_bounded_lock_only_retry_with_no_lock_deletion(self):
        source = SCRIPT.read_text()
        block = source.split("advance_live_sources() {", 1)[1].split("\n}", 1)[0]
        self.assertIn('for attempt in 1 2 3; do', block)
        self.assertIn('$LIVE/$repo/.git/index.lock', block)
        self.assertNotIn('rm -f', block)
        self.assertIn('source-head-drift-after-lock', block)


if __name__ == "__main__":
    unittest.main()
