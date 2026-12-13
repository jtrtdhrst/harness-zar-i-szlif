#!/usr/bin/env python3
"""Regression for native RepoWise sync under systemd stop and moving main."""
from pathlib import Path
import os
import shlex
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).with_name("repowise_github_sync.sh")


def git(*args):
    return subprocess.check_output(["git", *map(str, args)], text=True).strip()


class NativeRepoWiseSyncLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")

    def test_shell_syntax(self):
        subprocess.run(["bash", "-n", str(SOURCE)], check=True)

    def test_indexer_is_scoped_named_and_reaped_on_term(self):
        src = self.source
        self.assertIn('INDEX_RUNNER=repowise-indexer-$STAMP-$$', src)
        run = src.split("run_indexer() {", 1)[1].split("\n}", 1)[0]
        cleanup = src.split("cleanup() {", 1)[1].split("\n}", 1)[0]
        self.assertIn('docker run --rm --network none --name "$INDEX_RUNNER"', run)
        self.assertIn('--label "zari.stage.path=$STAGE"', run)
        self.assertIn('--mount "type=bind,source=$STAGE,target=/workspace"', run)
        self.assertIn('--memory=6g --memory-swap=7g --cpus=2', run)
        self.assertIn('docker inspect "$INDEX_RUNNER"', cleanup)
        self.assertIn('runner_stage', cleanup)
        self.assertIn('[[ "$runner_stage" == "$STAGE" ]]', cleanup)
        self.assertIn('docker rm -f "$INDEX_RUNNER"', cleanup)
        self.assertLess(cleanup.index('[[ "$runner_stage" == "$STAGE" ]]'),
                        cleanup.index('docker rm -f "$INDEX_RUNNER"'))
        self.assertIn("trap 'exit 143' TERM", src)
        self.assertIn("trap 'exit 130' INT", src)
        self.assertIn("trap - EXIT TERM INT", cleanup)
        self.assertIn('SYNC_INDEX_RUNNER_CLEANED', cleanup)

    def test_snapshot_order_preserves_actual_stage_and_original_gates(self):
        src = self.source
        checks = [
            'python3 "$INDEX_TOOL" validate --root "$STAGE"',
            'fetch_main\nSYNC_LATEST_PRODUCT_SHA=$PRODUCT_SHA',
            'git --git-dir="$MIRRORS/$repo.git" merge-base --is-ancestor "$initial" "$latest"',
            'PRODUCT_SHA=$INITIAL_PRODUCT_SHA\nHARNESS_SHA=$INITIAL_HARNESS_SHA',
            'check_live_worktrees',
            'python3 "$INDEX_TOOL" check-live --product-sha "$PRODUCT_SHA" --harness-sha "$HARNESS_SHA"',
        ]
        locations = [src.index(marker, src.index('run_indexer repowise update')) for marker in checks]
        self.assertEqual(locations, sorted(locations))
        self.assertIn('fail "main-non-fast-forward-during-stage repo=$repo"', src)
        self.assertIn("SYNC_SNAPSHOT_LAGGED", src)
        self.assertIn("SYNC_MAIN_ADVANCED_STAGE_VALIDATED", src)
        self.assertNotIn("git reset --hard", src)
        self.assertNotIn("git push --force", src)

    def bare_pair(self, root):
        result = {}
        for name in ("product", "harness"):
            work = root / (name + "-work")
            work.mkdir()
            git("init", "-q", "-b", "main", work)
            def commit(msg):
                subprocess.run(["git", "-C", str(work),
                                "-c", "user.name=canary",
                                "-c", "user.email=canary@example.invalid",
                                "commit", "-q", "--allow-empty", "-m", msg], check=True)
                return git("-C", work, "rev-parse", "HEAD")
            initial = commit("base")
            latest = commit("monotonic successor")
            subprocess.run(["git", "clone", "-q", "--bare", str(work),
                            str(root / (name + ".git"))], check=True)
            result[name] = (initial, latest)
        return result

    def exercise(self, root, initial_product, latest_product, initial_harness, latest_harness):
        source = self.source
        start = source.index("SYNC_LATEST_PRODUCT_SHA=$PRODUCT_SHA", source.index('run_indexer repowise update'))
        end = source.index("\ncheck_live_worktrees\n", start) + len("\ncheck_live_worktrees\n")
        block = source[start:end]
        shell = (
            "set -Eeuo pipefail\n"
            "fail() { echo FAIL:$* >&2; exit 42; }\n"
            "check_live_worktrees() { :; }\n"
            f"MIRRORS={shlex.quote(str(root))}\n"
            f"INITIAL_PRODUCT_SHA={shlex.quote(initial_product)}\n"
            f"INITIAL_HARNESS_SHA={shlex.quote(initial_harness)}\n"
            f"PRODUCT_SHA={shlex.quote(latest_product)}\n"
            f"HARNESS_SHA={shlex.quote(latest_harness)}\n"
            "SYNC_SNAPSHOT_LAGGED=0\n"
            + block
            + 'printf "SNAPSHOT_RESULT|%s|%s|%s\\n" "$PRODUCT_SHA" "$HARNESS_SHA" "$SYNC_SNAPSHOT_LAGGED"\n'
        )
        return subprocess.run(["bash", "-c", shell], text=True, capture_output=True)

    def test_no_main_change_is_not_lagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pairs = self.bare_pair(root)
            p, h = pairs["product"][0], pairs["harness"][0]
            result = self.exercise(root, p, p, h, h)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"SNAPSHOT_RESULT|{p}|{h}|0", result.stdout)

    def test_both_main_branches_advance_fast_forward_and_staged_sha_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pairs = self.bare_pair(root)
            p0, p1 = pairs["product"]
            h0, h1 = pairs["harness"]
            result = self.exercise(root, p0, p1, h0, h1)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"SNAPSHOT_RESULT|{p0}|{h0}|1", result.stdout)
            self.assertIn("SYNC_MAIN_ADVANCED_STAGE_VALIDATED", result.stdout)
            self.assertIn(f"newest_harness={h1}", result.stdout)

    def test_missing_remote_history_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pairs = self.bare_pair(root)
            p0, p1 = pairs["product"]
            h0, _ = pairs["harness"]
            result = self.exercise(root, p0, p1, h0, "f" * 40)
            self.assertEqual(result.returncode, 42)
            self.assertIn("main-non-fast-forward-during-stage", result.stderr)

    def test_non_fast_forward_main_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pairs = self.bare_pair(root)
            work = root / "harness-work"
            subprocess.run(["git", "-C", str(work), "checkout", "-q", "--orphan", "unrelated"], check=True)
            subprocess.run(["git", "-C", str(work),
                            "-c", "user.name=canary",
                            "-c", "user.email=canary@example.invalid",
                            "commit", "-q", "--allow-empty", "-m", "unrelated"], check=True)
            foreign = git("-C", work, "rev-parse", "HEAD")
            subprocess.run(["git", "-C", str(work), "push", "-q",
                            str(root / "harness.git"), "HEAD:refs/heads/unrelated"], check=True)
            p0, p1 = pairs["product"]
            h0, _ = pairs["harness"]
            result = self.exercise(root, p0, p1, h0, foreign)
            self.assertEqual(result.returncode, 42)
            self.assertIn("main-non-fast-forward-during-stage", result.stderr)


if __name__ == "__main__":
    unittest.main()
