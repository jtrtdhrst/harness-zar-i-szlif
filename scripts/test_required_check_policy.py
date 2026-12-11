import unittest

from required_check_policy import required_check_policy


SHA = "a" * 40
REQUIRED = ["PR baseline", "Verify GitHub PR and main checkout"]
RULESETS = {"rulesets": [{"enforcement": "active", "rules": [{
    "type": "required_status_checks",
    "parameters": {"required_status_checks": [{"context": name} for name in REQUIRED]},
}]}]}


def run(name, sha=SHA, status="completed", conclusion="success"):
    return {"name": name, "head_sha": sha, "status": status, "conclusion": conclusion}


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


if __name__ == "__main__":
    unittest.main()
