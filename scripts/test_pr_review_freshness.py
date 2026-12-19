import unittest

from pr_review_freshness import (effective_reviews, evaluate, names_head,
                                 parse_timestamp, sha_tokens)

# Exact provider values from the demonstrated ZARI-382 regression (PR #389).
HEAD = "959d4e889063f1965c7c62e56bf45f29ae9cd263"
OLD = "c1786ecddc78072a57675ece7686b38eae196960"
HEAD_AT = "2026-12-16T16:58:13Z"
STALE_AT = "2026-12-16T16:53:15Z"
FRESH_AT = "2026-12-16T17:05:00Z"


def review(*, state="APPROVED", commit_id=HEAD, submitted=FRESH_AT,
           body="CHO APPROVED (exact HEAD " + HEAD + ")", login="cho-bot",
           review_id=1):
    return {"id": review_id, "user": {"login": login}, "state": state,
            "commit_id": commit_id, "submitted_at": submitted, "body": body}


def decide(reviews, head=HEAD, committed=HEAD_AT):
    return evaluate(head_sha=head, head_committed_at=committed, reviews=reviews)


class ReviewFreshnessTests(unittest.TestCase):
    def test_fresh_exact_head_approval_passes(self):
        result = decide([review()])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "fresh_exact_head_approval")

    def test_reassociated_approval_predating_head_fails(self):
        # GitHub reassociates commit_id to the new head while submitted_at and
        # the body still describe the prior head. Timestamp must win.
        result = decide([review(commit_id=HEAD, submitted=STALE_AT,
                                body="CHO APPROVED (exact HEAD " + OLD + ")")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_predates_head")

    def test_approval_on_other_commit_fails(self):
        result = decide([review(commit_id=OLD)])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_commit_mismatch")

    def test_approval_naming_other_sha_fails(self):
        result = decide([review(body="CHO APPROVED (exact HEAD " + OLD + ")")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_names_other_sha")

    def test_approval_without_sha_claim_uses_provider_freshness(self):
        self.assertTrue(decide([review(body="Approved for this slice.")])["ok"])

    def test_approval_naming_head_and_other_sha_passes(self):
        body = "exact HEAD " + HEAD + "; merge commit " + OLD
        self.assertTrue(decide([review(body=body)])["ok"])

    def test_later_changes_requested_supersedes_approval(self):
        result = decide([review(review_id=1),
                         review(state="CHANGES_REQUESTED", submitted=FRESH_AT,
                                review_id=2)])
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["reason"],
            "no_apparent_approval_native_required_review_pending")

    def test_dismissed_review_is_not_an_approval(self):
        result = decide([review(state="DISMISSED")])
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["reason"],
            "no_apparent_approval_native_required_review_pending")

    def test_missing_review_relies_on_native_required_review(self):
        result = decide([])
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["reason"],
            "no_apparent_approval_native_required_review_pending")

    def test_commented_review_does_not_erase_approval(self):
        result = decide([review(submitted=STALE_AT, body=""),
                         review(state="COMMENTED", review_id=2)])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_predates_head")

    def test_later_fresh_approval_by_same_author_wins(self):
        result = decide([review(submitted=STALE_AT, review_id=1),
                         review(submitted=FRESH_AT, review_id=2)])
        self.assertTrue(result["ok"])

    def test_one_fresh_approval_among_stale_approvals_passes(self):
        result = decide([review(submitted=STALE_AT, login="cho-a", review_id=1),
                         review(submitted=FRESH_AT, login="cho-b", review_id=2)])
        self.assertTrue(result["ok"])

    def test_pending_review_is_ignored(self):
        result = decide([review(state="PENDING", submitted=None)])
        self.assertTrue(result["ok"])

    def test_approval_missing_submitted_at_fails(self):
        result = decide([review(submitted=None)])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_submitted_at_unavailable")

    def test_head_timestamp_missing_fails(self):
        result = decide([review()], committed=None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "head_commit_timestamp_unavailable")

    def test_malformed_reviews_fail_closed(self):
        result = decide({"not": "a list"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "malformed_input")

    def test_short_head_prefix_is_accepted(self):
        self.assertTrue(names_head("exact HEAD 959d4e88", HEAD))

    def test_sha_tokens_ignores_numeric_run_ids(self):
        self.assertEqual(sha_tokens("run 49898226683 job 153777506774"), [])
        self.assertEqual(sha_tokens("HEAD a33ded0f"), ["a33ded0f"])

    def test_effective_reviews_keeps_latest_decisive_per_author(self):
        reviews = [review(submitted=STALE_AT, review_id=1),
                   review(state="COMMENTED", review_id=2),
                   review(state="DISMISSED", review_id=3)]
        effective = effective_reviews(reviews)
        self.assertEqual(len(effective), 1)
        self.assertEqual(effective[0]["state"], "DISMISSED")

    def test_push_before_review_blocks_a_previous_head_approval(self):
        # The approval still names the previous head: the new head is unreviewed.
        result = decide([review(commit_id=OLD, submitted=STALE_AT)])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_commit_mismatch")

    def test_new_head_after_a_fresh_approval_requires_a_new_review(self):
        new_head = "1" * 40
        new_head_at = "2026-12-16T18:00:00Z"
        result = decide([review(commit_id=HEAD, submitted=FRESH_AT)],
                        head=new_head, committed=new_head_at)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_commit_mismatch")
        # GitHub reassociates commit_id to the new head; the timestamp must win.
        result = decide([review(commit_id=new_head, submitted=FRESH_AT)],
                        head=new_head, committed=new_head_at)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "approval_predates_head")

    def test_timestamp_parsing_is_utc(self):
        self.assertEqual(parse_timestamp(HEAD_AT).isoformat(),
                         "2026-12-16T16:58:13+00:00")
        self.assertIsNone(parse_timestamp("not-a-time"))


class PushDeferralTests(unittest.TestCase):
    """A pull_request push defers only apparent-approval findings.

    GitHub's native rules own the pre-review state on a push; the review event
    is the strict decision. Deferral must never accept the approval or hide an
    evidence failure.
    """

    def defer(self, reviews, *, head=HEAD, committed=HEAD_AT):
        return evaluate(head_sha=head, head_committed_at=committed,
                        reviews=reviews, defer_stale=True)

    def test_reassociated_pre_head_approval_is_deferred_not_accepted(self):
        result = self.defer([review(commit_id=HEAD, submitted=STALE_AT)])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"],
                         "deferred_apparent_approval_until_review_event")
        self.assertEqual(result["approvals"],
                         [{"id": 1, "reason": "approval_predates_head"}])
        # The same evidence still fails a review event (strict default).
        self.assertFalse(decide([review(commit_id=HEAD, submitted=STALE_AT)])["ok"])

    def test_commit_mismatch_is_deferred(self):
        result = self.defer([review(commit_id=OLD)])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"],
                         "deferred_apparent_approval_until_review_event")

    def test_name_mismatch_is_deferred(self):
        result = self.defer([review(body="CHO APPROVED (exact HEAD " + OLD + ")")])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"],
                         "deferred_apparent_approval_until_review_event")

    def test_approval_without_timestamp_is_deferred(self):
        result = self.defer([review(submitted=None)])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"],
                         "deferred_apparent_approval_until_review_event")

    def test_fresh_approval_still_passes_normally(self):
        result = self.defer([review()])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "fresh_exact_head_approval")

    def test_one_fresh_approval_wins_over_a_stale_one(self):
        result = self.defer([review(login="cho-a", submitted=STALE_AT, review_id=1),
                             review(login="cho-b", submitted=FRESH_AT, review_id=2)])
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "fresh_exact_head_approval")

    def test_later_changes_requested_still_relies_on_native_rule(self):
        result = self.defer([review(review_id=1),
                             review(state="CHANGES_REQUESTED", review_id=2)])
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["reason"],
            "no_apparent_approval_native_required_review_pending")

    def test_missing_head_timestamp_is_not_deferred(self):
        result = self.defer([review()], committed=None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "head_commit_timestamp_unavailable")

    def test_malformed_reviews_are_not_deferred(self):
        result = self.defer({"not": "a list"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "malformed_input")

    def test_live_zari591_reassociated_approval_is_deferred_on_push(self):
        # PR #431: head a12c0072 was committed 16:44:23Z and the 16:31:59Z
        # approval was reassociated to it; the 16:45 push baseline failed
        # approval_predates_head while the review event passed.
        head = "a12c0072fa3b15f7fa9cdcb41776efd2881bda7e"
        stale = review(commit_id=head, submitted="2026-12-19T16:31:59Z")
        result = self.defer([stale], head=head,
                            committed="2026-12-19T16:44:23Z")
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"],
                         "deferred_apparent_approval_until_review_event")
        strict = decide([stale], head=head, committed="2026-12-19T16:44:23Z")
        self.assertFalse(strict["ok"])
        self.assertEqual(strict["reason"], "approval_predates_head")

    def test_only_literal_true_enables_deferral(self):
        for value in ("yes", 1, None):
            with self.subTest(value=value):
                result = evaluate(head_sha=HEAD, head_committed_at=HEAD_AT,
                                  reviews=[review(submitted=STALE_AT)],
                                  defer_stale=value)
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], "approval_predates_head")


if __name__ == "__main__":
    unittest.main()
