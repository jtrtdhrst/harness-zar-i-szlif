#!/usr/bin/env python3
"""Regression contract for the live, fail-closed RepoWise GitHub synchronizer.

These assertions capture failure modes observed and repaired on 2026-11-28.
Integration testing still requires a staged run and actual MCP readback.
"""
from pathlib import Path
import subprocess
import unittest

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


if __name__ == "__main__":
    unittest.main()
