"""Review-event source-build reuse must be exact, native and fail closed."""
import unittest

from pr_baseline_reuse import (ACTIONS_APP_ID, candidate_runs, decide,
                               evaluate_source_run, load_decision,
                               parse_details_run_id)

REPO = "jtrtdhrst/harness-zar-i-szlif"
HEAD = "d" * 40
BASE = "e" * 40
PR = 42
RUN = 1001
CURRENT = 2002
COMPLETED = "2026-12-16T20:00:00Z"
BASE_AT = "2026-12-16T19:00:00Z"


def check(*, name="PR baseline", head=HEAD, status="completed",
          conclusion="success", app=ACTIONS_APP_ID, run_id=RUN,
          completed=COMPLETED, repository=REPO):
    return {"name": name, "head_sha": head, "status": status,
            "conclusion": conclusion, "app": {"id": app},
            "completed_at": completed,
            "details_url": (f"https://github.com/{repository}/actions/runs/"
                            f"{run_id}/job/77")}


def source_run(*, run_id=RUN, event="pull_request", head=HEAD,
               status="completed", conclusion="success", number=PR,
               path=".github/workflows/pr-merge-gate.yml@refs/pull/42/merge",
               repository=REPO, head_repository=REPO):
    return {"id": run_id, "path": path, "event": event, "status": status,
            "conclusion": conclusion, "head_sha": head,
            "repository": {"full_name": repository},
            "head_repository": {"full_name": head_repository},
            "pull_requests": [{
                "number": number,
                "base": {"ref": "main", "repo": {"full_name": REPO}},
                "head": {"sha": head, "repo": {"full_name": REPO}},
            }]}


class CandidateTests(unittest.TestCase):
    def test_exact_head_success_from_another_run_is_a_candidate(self):
        self.assertEqual(
            candidate_runs([check()], head_sha=HEAD, current_run_id=CURRENT),
            [{"run_id": RUN, "completed_at": COMPLETED}])

    def test_current_run_is_never_reused(self):
        self.assertEqual(
            candidate_runs([check(run_id=CURRENT)], head_sha=HEAD,
                           current_run_id=CURRENT), [])

    def test_stale_head_failed_or_pending_checks_are_not_candidates(self):
        for run in (check(head="a" * 40), check(conclusion="failure"),
                    check(status="in_progress", conclusion=None),
                    check(conclusion="neutral")):
            with self.subTest(run=run):
                self.assertEqual(candidate_runs(
                    [run], head_sha=HEAD, current_run_id=CURRENT), [])

    def test_foreign_app_or_repository_is_not_a_candidate(self):
        self.assertEqual(candidate_runs(
            [check(app=5398752)], head_sha=HEAD, current_run_id=CURRENT), [])
        self.assertEqual(candidate_runs(
            [check(repository="attacker/fork")], head_sha=HEAD,
            current_run_id=CURRENT), [])

    def test_details_url_parsing_is_exact(self):
        self.assertEqual(parse_details_run_id(
            f"https://github.com/{REPO}/actions/runs/123/job/9"), 123)
        for value in (None, "", "https://github.com/other/repo/actions/runs/1/job/2",
                      f"https://github.com/{REPO}/actions/runs/abc/job/2",
                      f"http://github.com/{REPO}/actions/runs/1/job/2",
                      f"https://evil.example/{REPO}/actions/runs/1/job/2"):
            with self.subTest(value=value):
                self.assertIsNone(parse_details_run_id(value))

    def test_newest_candidate_comes_first(self):
        rows = candidate_runs([check(run_id=7), check(run_id=9)],
                              head_sha=HEAD, current_run_id=CURRENT)
        self.assertEqual([row["run_id"] for row in rows], [9, 7])


class SourceRunTests(unittest.TestCase):
    def evaluate(self, run, *, base_at=BASE_AT, completed=COMPLETED):
        return evaluate_source_run(
            run, head_sha=HEAD, pr_number=PR, completed_at=completed,
            base_committed_at=base_at)

    def test_trusted_exact_head_pull_request_run_passes(self):
        self.assertEqual(self.evaluate(source_run()),
                         (True, "exact_head_source_build_success"))

    def test_untrusted_event_workflow_head_or_conclusion_fails(self):
        cases = {
            "source_run_event_untrusted": source_run(event="pull_request_review"),
            "source_run_workflow_mismatch": source_run(
                path=".github/workflows/other.yml@refs/heads/main"),
            "source_run_head_mismatch": source_run(head="a" * 40),
            "source_run_not_successful": source_run(conclusion="failure"),
        }
        for reason, run in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.evaluate(run), (False, reason))
        self.assertEqual(self.evaluate(source_run(event="push"))[0], False)
        self.assertEqual(self.evaluate(source_run(status="in_progress"))[0], False)

    def test_repository_and_pr_association_must_match(self):
        for run in (source_run(repository="attacker/fork"),
                    source_run(head_repository="attacker/fork"),
                    source_run(number=43),
                    {**source_run(), "pull_requests": []},
                    {**source_run(), "pull_requests": [{"number": PR},
                                                       {"number": PR}]}):
            with self.subTest(run=run):
                self.assertFalse(self.evaluate(run)[0])

    def test_base_advanced_after_the_build_is_stale(self):
        self.assertEqual(
            self.evaluate(source_run(), base_at="2026-12-16T21:00:00Z"),
            (False, "base_advanced_after_source_build"))
        self.assertTrue(self.evaluate(
            source_run(), base_at="2026-12-16T18:00:00Z")[0])

    def test_missing_timestamps_fail_closed(self):
        self.assertEqual(self.evaluate(source_run(), completed=None),
                         (False, "staleness_evidence_unavailable"))
        self.assertEqual(self.evaluate(source_run(), base_at="not-a-time"),
                         (False, "staleness_evidence_unavailable"))

    def test_malformed_run_fails_closed(self):
        self.assertEqual(self.evaluate(None), (False, "source_run_unavailable"))
        self.assertEqual(self.evaluate({"id": True}),
                         (False, "source_run_id_invalid"))


class DecideTests(unittest.TestCase):
    def test_valid_candidate_wins_after_invalid_newer_one(self):
        candidates = [{"run_id": 9, "completed_at": COMPLETED},
                      {"run_id": 7, "completed_at": COMPLETED}]
        runs = {9: source_run(run_id=9, conclusion="failure"),
                7: source_run(run_id=7)}
        self.assertEqual(
            decide(candidates, runs, head_sha=HEAD, pr_number=PR,
                   base_committed_at=BASE_AT),
            {"reuse": True, "source_run_id": 7,
             "reason": "exact_head_source_build_success"})

    def test_no_candidate_or_unavailable_run_never_reuses(self):
        self.assertEqual(decide([], {}, head_sha=HEAD, pr_number=PR,
                                base_committed_at=BASE_AT),
                         {"reuse": False, "reason": "no_exact_head_success"})
        self.assertEqual(
            decide([{"run_id": 5, "completed_at": COMPLETED}], {},
                   head_sha=HEAD, pr_number=PR, base_committed_at=BASE_AT),
            {"reuse": False, "reason": "source_run_unavailable"})


class LoadDecisionTests(unittest.TestCase):
    EVENT = {"pull_request": {"number": PR, "head": {"sha": HEAD},
                              "base": {"sha": BASE}}}

    def client(self, responses):
        calls = []

        def request(path):
            calls.append(path)
            for prefix, value in responses:
                if path.startswith(prefix):
                    if isinstance(value, Exception):
                        raise value
                    return value
            raise AssertionError("unexpected request: " + path)
        return request, calls

    def test_full_read_only_evidence_reuses(self):
        request, calls = self.client([
            ("/repos/" + REPO + "/commits/" + HEAD + "/check-runs", {
                "total_count": 1, "check_runs": [check()]}),
            ("/repos/" + REPO + "/commits/" + BASE, {
                "commit": {"committer": {"date": BASE_AT}}}),
            ("/repos/" + REPO + "/actions/runs/" + str(RUN), source_run()),
        ])
        decision = load_decision(repository=REPO, event=self.EVENT,
                                 run_id=CURRENT, token="t", request=request)
        self.assertEqual(decision, {"reuse": True, "source_run_id": RUN,
                                    "reason": "exact_head_source_build_success"})
        self.assertIn("filter=all", calls[0])

    def test_missing_or_failed_evidence_never_reuses(self):
        request, _ = self.client([
            ("/repos/" + REPO + "/commits/" + HEAD + "/check-runs", {
                "total_count": 1, "check_runs": [check(conclusion="failure")]}),
        ])
        self.assertEqual(
            load_decision(repository=REPO, event=self.EVENT, run_id=CURRENT,
                          token="t", request=request)["reuse"], False)

    def test_api_error_fails_closed_without_raising(self):
        request, _ = self.client([
            ("/repos/" + REPO + "/commits/" + HEAD + "/check-runs",
             RuntimeError("check_runs_unavailable")),
        ])
        decision = load_decision(repository=REPO, event=self.EVENT,
                                 run_id=CURRENT, token="t", request=request)
        self.assertFalse(decision["reuse"])
        self.assertTrue(decision["reason"].startswith("evidence_error:"))

    def test_malformed_event_never_reuses(self):
        for event in (None, {}, {"pull_request": {"head": {}}},
                      {"pull_request": {"number": True, "head": {"sha": HEAD},
                                        "base": {"sha": BASE}}}):
            with self.subTest(event=event):
                decision = load_decision(repository=REPO, event=event,
                                         run_id=CURRENT, token="t",
                                         request=lambda path: {})
                self.assertFalse(decision["reuse"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
