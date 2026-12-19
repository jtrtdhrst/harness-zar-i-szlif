import unittest

from required_check_policy import required_check_policy


SHA = "a" * 40
REQUIRED = ["PR baseline", "Verify GitHub PR and main checkout"]
RULESETS = {"rulesets": [{"enforcement": "active", "rules": [{
    "type": "required_status_checks",
    "parameters": {"required_status_checks": [{"context": name} for name in REQUIRED]},
}]}]}


def run(name, sha=SHA, status="completed", conclusion="success", *,
        run_id=None, suite_id=None, started_at=None, suite_created_at=None):
    item = {"name": name, "head_sha": sha, "status": status,
            "conclusion": conclusion}
    if run_id is not None:
        item["id"] = run_id
    if started_at is not None:
        item["started_at"] = started_at
    if suite_id is not None or suite_created_at is not None:
        item["check_suite"] = {}
        if suite_id is not None:
            item["check_suite"]["id"] = suite_id
        if suite_created_at is not None:
            item["check_suite"]["created_at"] = suite_created_at
    return item


class RequiredCheckPolicyTests(unittest.TestCase):
    def test_all_required_success_at_exact_sha_passes(self):
        checks = {"check_runs": [run(name) for name in REQUIRED]}
        self.assertTrue(required_check_policy(RULESETS, checks, SHA))

    def test_missing_required_fails(self):
        self.assertFalse(required_check_policy(RULESETS, {"check_runs": [run(REQUIRED[0])]}, SHA))

    def test_failed_required_fails(self):
        checks = {"check_runs": [run(REQUIRED[0], conclusion="failure"), run(REQUIRED[1])]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))

    def test_pending_required_fails(self):
        checks = {"check_runs": [run(REQUIRED[0], status="in_progress"), run(REQUIRED[1])]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))

    def test_stale_required_fails(self):
        checks = {"check_runs": [run(name, sha="b" * 40) for name in REQUIRED]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))

    def test_optional_action_required_does_not_fail(self):
        checks = {"check_runs": [*(run(name) for name in REQUIRED),
                                 run("Paperclip Review", status="completed", conclusion="action_required")]}
        self.assertTrue(required_check_policy(RULESETS, checks, SHA))

    def test_obsolete_failed_duplicate_is_superseded_by_latest_success(self):
        # Reproduced on PR #357: the push run failed PR baseline before the
        # independent review, then the review run succeeded on the same head.
        checks = {"check_runs": [
            run(REQUIRED[0], conclusion="failure", run_id=10, suite_id=100,
                started_at="2026-12-19T15:31:52Z"),
            run(REQUIRED[0], run_id=11, suite_id=101,
                started_at="2026-12-19T15:35:17Z"),
            run(REQUIRED[1], run_id=12, suite_id=101,
                started_at="2026-12-19T15:35:18Z"),
        ]}
        self.assertTrue(required_check_policy(RULESETS, checks, SHA))

    def test_latest_failed_duplicate_is_not_masked_by_an_older_success(self):
        # A rerun that fails must never be admitted because an older run passed.
        checks = {"check_runs": [
            run(REQUIRED[0], run_id=11, suite_id=101,
                started_at="2026-12-19T15:35:17Z"),
            run(REQUIRED[0], conclusion="failure", run_id=13, suite_id=102,
                started_at="2026-12-19T15:52:14Z"),
            run(REQUIRED[1], run_id=14, suite_id=102,
                started_at="2026-12-19T15:52:15Z"),
        ]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))

    def test_latest_pending_duplicate_blocks_merge(self):
        checks = {"check_runs": [
            run(REQUIRED[0], run_id=11, suite_id=101),
            run(REQUIRED[0], status="in_progress", conclusion=None,
                run_id=13, suite_id=102),
            run(REQUIRED[1], run_id=14, suite_id=102),
        ]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))

    def test_check_suite_id_orders_duplicates_without_timestamps(self):
        checks = {"check_runs": [
            run(REQUIRED[0], conclusion="failure", run_id=11, suite_id=101),
            run(REQUIRED[0], run_id=10, suite_id=100),
            run(REQUIRED[1], run_id=12, suite_id=101),
        ]}
        self.assertFalse(required_check_policy(RULESETS, checks, SHA))
        checks["check_runs"][0]["conclusion"] = "success"
        self.assertTrue(required_check_policy(RULESETS, checks, SHA))


if __name__ == "__main__":
    unittest.main()
