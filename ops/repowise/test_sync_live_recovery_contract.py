#!/usr/bin/env python3
"""Regression contract for the live, fail-closed RepoWise GitHub synchronizer.

These assertions capture failure modes observed and repaired on 2026-11-28.
Integration testing still requires a staged run and actual MCP readback.
"""
from pathlib import Path
import subprocess
import unittest
import tempfile
import json
import sqlite3
import importlib.util

ROOT = Path(__file__).resolve().parent
SYNC = ROOT / "repowise_github_sync.sh"
TIMER = ROOT.parent / "systemd" / "repowise-github-sync.timer"
SERVICE = ROOT.parent / "systemd" / "repowise-github-sync.service"


class RepoWiseLiveRecoveryContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = SYNC.read_text(encoding="utf-8")

    def test_shell_syntax(self):
        subprocess.run(["bash", "-n", str(SYNC)], check=True)

    def test_decision_store_has_exact_own_path_and_backup(self):
        self.assertIn("DECISIONS_REL=.repowise/decisions.yaml", self.code)
        self.assertIn("DECISIONS_SAVE=$BACKUP/preserved-harness-decisions.yaml", self.code)
        self.assertIn('[[ $repo == harness && $path == "$DECISIONS_REL" ]]', self.code)
        self.assertIn('cmp -s "$LIVE/$repo/$path" "$STAGE/$repo/$path"', self.code)
        self.assertIn('[[ -z $(git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" ls-tree', self.code)

    def test_preservation_is_verified_before_source_fast_forward(self):
        body = self.code.split("advance_live_sources() {", 1)[1].split("\n}", 1)[0]
        markers = [
            'cmp -s "$LIVE/$repo/$DECISIONS_REL" "$STAGE/$repo/$DECISIONS_REL"',
            'cp -p "$LIVE/$repo/$DECISIONS_REL" "$DECISIONS_SAVE"',
            'cmp -s "$DECISIONS_SAVE" "$STAGE/$repo/$DECISIONS_REL"',
            'git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" merge --ff-only "$expected"',
            'cp -p "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL"',
            'cmp -s "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL"',
        ]
        offsets = [body.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn("SOURCE_GENERATED_DECISIONS_PRESERVED", body)

    def test_rollback_is_git_merge_aware_and_restores_decision_store(self):
        body = self.code.split("restore_live_sources() {", 1)[1].split("\n}", 1)[0]
        self.assertIn('git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" reset --merge "$baseline"', body)
        self.assertIn('cp -p "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL"', body)
        self.assertIn('cmp -s "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL"', body)
        self.assertNotIn("git reset --hard", body)

    def test_indexer_is_local_isolated_and_bounded(self):
        body = self.code.split("run_indexer() {", 1)[1].split("\n}", 1)[0]
        for marker in ('docker run --rm --network none', '--memory=6g', '--memory-swap=7g', '--cpus=2'):
            self.assertIn(marker, body)

    def test_post_promotion_store_validation_fails_closed(self):
        self.assertIn("SYNC_STORE_OK", self.code)
        self.assertIn('fail "sync-store-reconciliation-failed repo=$repo"', self.code)
        self.assertIn("SYNC_DOCTOR_EXIT_NONZERO", self.code)
        self.assertLess(self.code.index("SYNC_STORE_OK"), self.code.index('fail "sync-store-reconciliation-failed repo=$repo"'))

    def test_direct_fetch_has_exact_two_public_repositories_without_legacy_credentials(self):
        body = self.code.split("fetch_main() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("https://github.com/jtrtdhrst/zar-i-szlif.git", body)
        self.assertIn("https://github.com/jtrtdhrst/harness-zar-i-szlif.git", body)
        self.assertIn('fail "repository-outside-canonical-allowlist"', body)
        self.assertIn('git -c credential.helper= -c core.askpass=/bin/false', body)
        self.assertIn("-c http.extraheader=", body)
        self.assertIn('GIT_TERMINAL_PROMPT=0', self.code)
        self.assertIn('git --git-dir="$mirror" rev-parse --is-bare-repository', body)
        self.assertIn('[[ -d "$mirror" && ! -L "$mirror" ]]', body)
        self.assertIn('[[ $done == 1 ]] || fail "github-fetch repo=$repo"', body)
        self.assertNotIn("git-credential-github-app", self.code)
        self.assertNotIn("docker exec \"$OPENCODE\"", self.code)
        self.assertNotIn("miloszspyrka-code", body)

    def test_sync_service_does_not_depend_on_obsolete_token_refresh(self):
        service = SERVICE.read_text(encoding="utf-8")
        self.assertIn("Wants=docker.service", service)
        self.assertIn("After=docker.service", service)
        self.assertNotIn("opencode-github-token-sync", service)
        self.assertIn("NoNewPrivileges=true", service)
        self.assertIn("ProtectSystem=strict", service)
        self.assertIn("ReadWritePaths=/opt/repowise-knowledge /home/opencode/projects/repowise-mirrors", service)

    def test_scheduled_sync_reuses_exact_native_service_and_no_custom_daemon(self):
        timer = TIMER.read_text(encoding="utf-8")
        service = SERVICE.read_text(encoding="utf-8")
        self.assertIn("OnActiveSec=15min", timer)
        self.assertIn("OnUnitInactiveSec=15min", timer)
        self.assertNotIn("OnUnitActiveSec=", timer)
        self.assertNotIn("Persistent=true", timer)
        self.assertIn("Unit=repowise-github-sync.service", timer)
        self.assertIn("ExecStart=/opt/repowise-knowledge/sync-from-github.sh", service)
        self.assertIn("TimeoutStartSec=1800", service)
        self.assertIn("ProtectSystem=strict", service)
        self.assertIn("NoNewPrivileges=true", service)


class RepoWiseIndexedBaselineRecovery(unittest.TestCase):
    """Exercise safe fast-forward recovery with isolated temporary Git repositories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="repowise-ff-regression-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "harness"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "tracked.txt").write_text("base\n")
        self.git("add", "tracked.txt")
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "base")
        self.indexed = self.git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "tracked.txt").write_text("advanced\n")
        self.git("add", "tracked.txt")
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "advance")
        self.advanced = self.git("rev-parse", "HEAD").stdout.strip()
        state = self.repo / ".repowise/state.json"
        state.parent.mkdir()
        state.write_text(json.dumps({"last_sync_commit": self.indexed}))

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True)

    def probe(self):
        code = SYNC.read_text(encoding="utf-8")
        func = code.split("read_indexed_baseline() {", 1)[1].split("\n}\n", 1)[0]
        runner = (
            'set -Eeuo pipefail\n'
            'fail() { echo "$1" >&2; exit 83; }\n'
            'LIVE="$1"\n'
            'read_indexed_baseline() {' + func + '\n}\n'
            'read_indexed_baseline harness "$2"\n'
        )
        return subprocess.run(
            ["bash", "-c", runner, "unit-test", str(self.root), self.advanced],
            capture_output=True, text=True,
        )

    def test_fast_forwarded_source_with_older_coherent_index_is_admitted(self):
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), self.indexed)

    def test_dirty_live_tracked_source_is_denied(self):
        (self.repo / "tracked.txt").write_text("unsaved edit\n")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dirty-live-source", result.stderr)

    def test_unknown_or_nonancestor_index_commit_is_denied(self):
        (self.repo / ".repowise/state.json").write_text(json.dumps({"last_sync_commit": "0" * 40}))
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("indexed-commit-not-ancestor", result.stderr)

    def test_corrupt_state_is_denied(self):
        (self.repo / ".repowise/state.json").write_text("not json")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid-indexed-commit", result.stderr)

    def test_live_sqlite_identity_gate_still_requires_indexed_sha(self):
        code = SYNC.read_text(encoding="utf-8")
        self.assertIn('check-live --product-sha "$INDEXED_PRODUCT_SHA" --harness-sha "$INDEXED_HARNESS_SHA"', code)
        self.assertIn('fail "inconsistent-live-baseline"', code)
        self.assertLess(code.index('check-live --product-sha "$INDEXED_PRODUCT_SHA"'), code.index('SYNC_STAGE_BEGIN'))


class RepoWiseTombstoneBaselineContract(unittest.TestCase):
    """Exact active-page validation; retired pages stay in SQL but not FTS."""

    @classmethod
    def setUpClass(cls):
        source = ROOT / "repowise_sync_index.py"
        spec = importlib.util.spec_from_file_location("repowise_sync_index_probe", source)
        cls.index = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.index)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="repowise-fts-regression-")
        self.addCleanup(self.tmp.cleanup)
        self.dbfile = Path(self.tmp.name) / "wiki.db"
        self.db = sqlite3.connect(self.dbfile)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE repositories (id TEXT,name TEXT,local_path TEXT,head_commit TEXT)")
        self.db.execute("CREATE TABLE wiki_pages (id TEXT,repository_id TEXT,freshness_status TEXT,title TEXT,content TEXT,summary TEXT,target_path TEXT,metadata_json TEXT,digest TEXT)")
        self.db.execute("CREATE TABLE wiki_symbols (id TEXT,repository_id TEXT)")
        self.db.execute(self.index.FTS_DDL)
        self.sha = "a" * 40
        self.db.execute("INSERT INTO repositories VALUES (?,?,?,?)", ("r1","harness","/workspace/harness",self.sha))
        for item,status in [("active","fresh"),("old","tombstone"),("review","stale")]:
            self.db.execute("INSERT INTO wiki_pages VALUES (?,?,?,?,?,?,?,?,?)",
                            (item,"r1",status,item,"content","summary","src/a.py","{}","digest"))
        self.db.commit()

    def test_tombstones_are_excluded_from_fts_rebuild(self):
        self.db.execute(self.index.FTS_INSERT, ("r1",))
        self.db.commit()
        ids = {row[0] for row in self.db.execute("SELECT page_id FROM page_fts")}
        self.assertEqual(ids, {"active", "review"})
        self.assertEqual(self.index.check_wiki(self.dbfile, "harness", self.sha, full=False)["pages"], 2)

    def test_orphan_tombstone_fts_entry_fails_closed(self):
        self.db.execute(self.index.FTS_INSERT, ("r1",))
        self.db.execute("INSERT INTO page_fts(page_id,title) VALUES (?,?)", ("old","old"))
        self.db.commit()
        with self.assertRaisesRegex(RuntimeError, "page/FTS mismatch"):
            self.index.check_wiki(self.dbfile, "harness", self.sha, full=False)

    def test_recovery_validates_sql_yaml_sha_ancestry_and_no_writes(self):
        source = (ROOT / "repowise_sync_index.py").read_text()
        region = source.split("def check_recoverable_workspace(",1)[1].split("\ndef check_live(",1)[0]
        for required in ("check_wiki(", "last_sync_commit", "by_alias[repo][2] != old",
                         "merge-base", "--is-ancestor", "WS_ARTIFACTS"):
            self.assertIn(required, region)
        self.assertNotIn(".execute('UPDATE", region)
        self.assertNotIn(".execute('DELETE", region)


class RepoWisePostPromotionStatusGate(unittest.TestCase):
    """The native status stale flag includes LLM docs, not just Git freshness."""

    @classmethod
    def setUpClass(cls):
        code = SYNC.read_text(encoding="utf-8")
        line = next(line for line in code.splitlines() if 'LIVE_STATUS_OK' in line)
        cls.snippet = line.split("python3 -c '", 1)[1].rsplit("'", 1)[0]
        cls.product = "a" * 40
        cls.harness = "b" * 40

    def probe(self, entries, optimized=False):
        import os
        data = {"repos": entries}
        env = {**os.environ, "PRODUCT_SHA": self.product, "HARNESS_SHA": self.harness}
        return subprocess.run(["python3", "-O", "-c", self.snippet] if optimized
                              else ["python3", "-c", self.snippet],
                              input=json.dumps(data), capture_output=True, text=True, env=env)

    def rows(self, **overrides):
        values = [
            dict(alias="product", indexed=True, mapping_valid=True, stale=True,
                 commits_behind=0, head=self.product),
            dict(alias="harness", indexed=True, mapping_valid=True, stale=True,
                 commits_behind=0, head=self.harness),
        ]
        values[0].update(overrides)
        return values

    def test_stale_generated_documents_do_not_trigger_valid_index_rollback(self):
        for optimized in (False, True):
            result = self.probe(self.rows(), optimized)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("LIVE_STATUS_OK", result.stdout)

    def test_wrong_commit_unindexed_or_invalid_mapping_fail_closed(self):
        for field, value in (("head", "c" * 40), ("commits_behind", 1),
                             ("indexed", False), ("mapping_valid", False)):
            for optimized in (False, True):
                result = self.probe(self.rows(**{field: value}), optimized)
                self.assertNotEqual(result.returncode, 0, (field, optimized))
                self.assertNotIn("LIVE_STATUS_OK", result.stdout)

    def test_missing_alias_and_extra_alias_fail_closed(self):
        for entries in (self.rows()[:1], self.rows() + [dict(alias="rogue")]):
            self.assertNotEqual(self.probe(entries, True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
