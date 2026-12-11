"""Offline regression tests for existing native Multica release admission gate."""
from contextlib import redirect_stderr
import importlib.util
from io import StringIO
from itertools import combinations
from pathlib import Path
import unittest
from unittest.mock import patch

P = Path(__file__).with_name("multica_native_release_gate.py")
spec = importlib.util.spec_from_file_location("zari213_release_gate", P)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

HEAD = "a" * 40
MERGE = "b" * 40
HE = "c1c8b457-e602-4eda-8ac7-67b994348878"
ENGINEER = "3ae3fe95-5120-4053-8ab5-345f94b3a6e1"
MCP_ENGINEER = "25699638-4a0f-4a0d-acdb-01aad0a27ba6"
CHO = "19eb944f-ff52-4fbd-ba67-56924764591b"
CTO = "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4"
COO = "774ab8a9-4e60-42a1-af03-c1c09860c15f"
REVIEW_TASK = "3d21fdf1-44bc-4515-a111-3d5be75e00a9"
RELEASE_TASK = "4d21fdf1-44bc-4515-a111-3d5be75e00a9"
PRODUCER_TASK = "5d21fdf1-44bc-4515-a111-3d5be75e00a9"
HARNESS = "jtrtdhrst/harness-zar-i-szlif"
PRODUCT = "jtrtdhrst/zar-i-szlif"
TARGET_UUIDS = [
    "2omzqpy8dxgmhuwfbzo7bvvv",
    "2sganhxhhnioiqh4an9g2f4k",
    "gevr1m6rdj4t4fbhcjvqv8gg",
    "kkhfw0napmeaqewgdirwhc1h",
]
PRODUCT_TARGET_UUIDS = ["k0vwdsjazxguvgmh4qixjgxn"]


class RepoAdmissionTests(unittest.TestCase):
    def setUp(self):
        # Unit tests below cover the independent identity/review predicates.
        # Simulate a separately authorized HOLD clearance here; the real
        # fail-closed HOLD path is tested in test_zari213_security_hold_gate.
        patcher = patch.object(gate, "enforce_persistent_security_hold", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_current_owner_repos_admitted(self):
        for repo in (HARNESS, PRODUCT):
            gate.validate_input(repo, 215, HEAD, MERGE, "ZARI-213")

    def test_old_owner_not_implicitly_authorized(self):
        for repo in ("miloszspyrka-code/harness-zar-i-szlif",
                     "miloszspyrka-code/zar-i-szlif",
                     "attacker/harness-zar-i-szlif"):
            with self.subTest(repo=repo), self.assertRaisesRegex(gate.Denied, "invalid_repository_or_pr"):
                gate.validate_input(repo, 215, HEAD, MERGE, "ZARI-213")

    def test_only_approval_and_revocation_evidence_comments_are_loaded(self):
        sql = gate.query(HARNESS, 215, "ZARI-213")
        self.assertIn("c.content ILIKE '%CODE_ONLY_APPROVED%'", sql)
        self.assertIn("c.content ILIKE '%RELEASE_APPROVED%'", sql)
        self.assertIn("c.content ILIKE '%CHANGES_REQUESTED%'", sql)
        self.assertIn("c.deleted_at IS NULL", sql)
        self.assertNotIn("i.assignee_id producer_id", sql)

    def test_stale_or_malformed_sha_denied(self):
        with self.assertRaisesRegex(gate.Denied, "invalid_sha"):
            gate.validate_input(HARNESS, 215, "abc", MERGE, "ZARI-213")

    def test_wrong_issue_ref_denied(self):
        with self.assertRaisesRegex(gate.Denied, "invalid_issue_ref"):
            gate.validate_input(HARNESS, 215, HEAD, MERGE, "213")

    def approval_row(self, *, repo=HARNESS, pr=215, status="in_review", reviewer=None, producer=None,
                     target_uuids=None):
        reviewer = reviewer or (CHO if repo == HARNESS else CTO)
        producer = producer or (HE if repo == HARNESS else ENGINEER)
        if target_uuids is None:
            target_uuids = TARGET_UUIDS if repo == HARNESS else PRODUCT_TARGET_UUIDS
        target_claim = "NONE" if not target_uuids else ",".join(target_uuids)
        return {
            "issue_id": "01a1e0ac-5d9e-7c46-8add-67be5ff69dcc",
            "issue_number": 316,
            "issue_description": f"Canonical https://github.com/{repo}/pull/{pr}",
            "issue_status": status,
            "comments": [{
                "author_type": "agent",
                "author_id": reviewer,
                "content": "CODE_ONLY_APPROVED " + HEAD,
                "source_task_id": REVIEW_TASK,
                "created_at": "2026-11-22T15:00:00Z",
            }, {
                "author_type": "agent",
                "author_id": COO,
                "content": (f"RELEASE_APPROVED {HEAD}\nREPOSITORY {repo}\nPR {pr}\nPRODUCER {producer}\n"
                            f"TARGET_UUIDS {target_claim}"),
                "source_task_id": RELEASE_TASK,
                "created_at": "2026-11-22T16:00:00Z",
            }],
        }

    def verify_row(self, row, repo=HARNESS, pr=215, task_records=None, producer_task=True):
        code_comment = next((c for c in row["comments"] if "CODE_ONLY_APPROVED" in c.get("content", "")), {})
        reviewer = code_comment.get("author_id")
        issue_id = row["issue_id"]
        release_comment = next((c for c in row["comments"] if "RELEASE_APPROVED" in c.get("content", "")), {})
        producer = next((line.split(maxsplit=1)[1] for line in release_comment.get("content", "").splitlines()
                         if line.startswith("PRODUCER ")), None)
        task_records = task_records or {}

        def task_lookup(task_id, _db, role="reviewer"):
            if task_id in task_records:
                return task_records[task_id]
            agent_id = reviewer if task_id == REVIEW_TASK else COO if task_id == RELEASE_TASK else None
            return {"id": task_id, "agent_id": agent_id, "issue_id": issue_id, "status": "completed"}

        producer_record = ({"id": PRODUCER_TASK, "agent_id": producer, "issue_id": issue_id, "status": "completed"}
                           if producer_task else None)
        with patch.object(gate, "task_record", side_effect=task_lookup), \
                patch.object(gate, "completed_producer_task", return_value=producer_record):
            return gate.verify(row, repo, pr, HEAD, MERGE, "ZARI-316", "fake")

    def test_unreviewed_issue_statuses_denied_even_after_hold_clear(self):
        for status in ("todo", "in_progress", "blocked"):
            with self.subTest(status=status), self.assertRaisesRegex(gate.Denied, "issue_not_reviewable"):
                self.verify_row(self.approval_row(status=status))

    def test_awaiting_deployment_issue_status_admitted_after_hold_clear(self):
        outcome = self.verify_row(self.approval_row(status="awaiting_deployment"))
        self.assertTrue(outcome["verified"])
        self.assertEqual(outcome["issue_status"], "awaiting_deployment")

    def test_harness_cho_review_and_he_producer_can_pass(self):
        outcome = self.verify_row(self.approval_row())
        self.assertTrue(outcome["verified"])
        self.assertEqual(outcome["head_sha"], HEAD)
        self.assertEqual(outcome["authorized_target_uuids"], TARGET_UUIDS)
        self.assertEqual(outcome["reviewer_agent_id"], CHO)
        self.assertEqual(outcome["producer_agent_id"], HE)

    def test_release_authorization_requires_exact_complete_target_set(self):
        for size in range(len(TARGET_UUIDS)):
            for subset in combinations(TARGET_UUIDS, size):
                with self.subTest(subset=subset), self.assertRaisesRegex(
                    gate.Denied, "release_target_set_mismatch"
                ):
                    self.verify_row(self.approval_row(target_uuids=list(subset)))

        expanded = sorted(TARGET_UUIDS + ["hut52do8jdwumzdnaphtnmfp"])
        with self.assertRaisesRegex(gate.Denied, "release_target_set_mismatch"):
            self.verify_row(self.approval_row(target_uuids=expanded))

        row = self.approval_row()
        row["comments"][1]["content"] = row["comments"][1]["content"].replace(
            "TARGET_UUIDS " + ",".join(TARGET_UUIDS), "")
        with self.assertRaisesRegex(gate.Denied, "release_target_set_missing_or_ambiguous"):
            self.verify_row(row)

    def test_release_target_set_must_be_explicit_canonical_and_unambiguous(self):
        row = self.approval_row(target_uuids=TARGET_UUIDS[:1])
        row["comments"][1]["content"] += "\nTARGET_UUIDS " + TARGET_UUIDS[1]
        with self.assertRaisesRegex(gate.Denied, "release_target_set_missing_or_ambiguous"):
            self.verify_row(row)

        row = self.approval_row(target_uuids=[TARGET_UUIDS[0], TARGET_UUIDS[0]])
        with self.assertRaisesRegex(gate.Denied, "release_target_set_malformed"):
            self.verify_row(row)

        row = self.approval_row(target_uuids=["not-a-uuid"])
        with self.assertRaisesRegex(gate.Denied, "release_target_set_malformed"):
            self.verify_row(row)

    def test_source_only_none_is_denied_when_production_targets_exist(self):
        row = self.approval_row(target_uuids=[])
        with self.assertRaisesRegex(gate.Denied, "release_target_set_mismatch"):
            self.verify_row(row)

    def test_expected_targets_are_derived_from_complete_production_lane_manifest(self):
        self.assertEqual(
            gate._expected_target_uuids(PRODUCT),
            PRODUCT_TARGET_UUIDS,
        )
        self.assertEqual(gate._expected_target_uuids(HARNESS), TARGET_UUIDS)

    def test_cli_rejects_caller_supplied_target_set(self):
        common = ["--repo", HARNESS, "--pr", "215", "--head-sha", HEAD, "--merge-sha", MERGE]
        for supplied in ("NONE", ",".join(TARGET_UUIDS[:1])):
            with self.subTest(supplied=supplied), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                gate.main(common + ["--target-uuids", supplied])

    def test_product_cto_review_and_engineer_producer_can_pass(self):
        outcome = self.verify_row(self.approval_row(repo=PRODUCT, pr=202), PRODUCT, 202)
        self.assertEqual(outcome["reviewer_agent_id"], CTO)
        self.assertEqual(outcome["producer_agent_id"], ENGINEER)

    def test_product_mcp_engineer_producer_requires_same_issue_task(self):
        row = self.approval_row(repo=PRODUCT, pr=203, producer=MCP_ENGINEER)
        outcome = self.verify_row(row, PRODUCT, 203)
        self.assertEqual(outcome["producer_agent_id"], MCP_ENGINEER)
        with self.assertRaisesRegex(gate.Denied, "producer_run_missing"):
            self.verify_row(row, PRODUCT, 203, producer_task=False)

    def test_cross_repo_reviewer_roles_are_denied(self):
        cases = ((self.approval_row(reviewer=CTO), HARNESS, 215),
                 (self.approval_row(repo=PRODUCT, pr=202, reviewer=CHO), PRODUCT, 202))
        for row, repo, pr in cases:
            with self.subTest(repo=repo), self.assertRaisesRegex(gate.Denied, "reviewer_not_authorized"):
                self.verify_row(row, repo, pr)

    def test_producer_must_be_allowlisted_for_repo(self):
        for agent in (CTO, COO, CHO):
            row = self.approval_row(repo=PRODUCT, pr=202, producer=agent)
            with self.subTest(agent=agent), self.assertRaisesRegex(gate.Denied, "producer_not_authorized"):
                self.verify_row(row, PRODUCT, 202)

    def test_producer_must_have_completed_task_on_same_issue(self):
        with self.assertRaisesRegex(gate.Denied, "producer_run_missing"):
            self.verify_row(self.approval_row(), producer_task=False)

    def test_producer_task_query_is_issue_and_agent_scoped(self):
        foreign_issue = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        task = {"id": PRODUCER_TASK, "agent_id": HE, "issue_id": foreign_issue, "status": "completed"}
        with patch.object(gate, "read_rows", return_value=[task]) as read:
            self.assertIsNone(gate.completed_producer_task(
                "01a1e0ac-5d9e-7c46-8add-67be5ff69dcc", HE, "fake"))
        sql = read.call_args.args[0]
        self.assertIn("issue_id='01a1e0ac-5d9e-7c46-8add-67be5ff69dcc'", sql)
        self.assertIn("agent_id='" + HE + "'", sql)
        self.assertIn("status='completed'", sql)

    def test_code_review_and_release_authorization_are_separate(self):
        row = self.approval_row()
        row["comments"] = row["comments"][:1]
        with self.assertRaisesRegex(gate.Denied, "missing_release_approval"):
            self.verify_row(row)
        row = self.approval_row()
        row["comments"] = row["comments"][1:]
        with self.assertRaisesRegex(gate.Denied, "missing_code_approval"):
            self.verify_row(row)

    def test_release_authorization_must_be_from_coo(self):
        row = self.approval_row()
        row["comments"][1]["author_id"] = CTO
        with self.assertRaisesRegex(gate.Denied, "release_author_not_authorized"):
            self.verify_row(row)

    def test_stale_code_and_release_approvals_are_rejected(self):
        row = self.approval_row()
        row["comments"][0]["content"] = "CODE_ONLY_APPROVED " + MERGE
        with self.assertRaisesRegex(gate.Denied, "stale_code_approval"):
            self.verify_row(row)
        row = self.approval_row()
        row["comments"][1]["content"] = row["comments"][1]["content"].replace(HEAD, MERGE)
        with self.assertRaisesRegex(gate.Denied, "stale_release_approval"):
            self.verify_row(row)

    def test_release_approval_must_follow_review_and_have_valid_timestamps(self):
        row = self.approval_row()
        row["comments"][0]["created_at"] = "2026-11-28T23:00:00Z"
        row["comments"][1]["created_at"] = "2026-11-28T15:00:00Z"
        with self.assertRaisesRegex(gate.Denied, "release_before_code_approval"):
            self.verify_row(row)

        row = self.approval_row()
        row["comments"][0]["created_at"] = "not-a-timestamp"
        with self.assertRaisesRegex(gate.Denied, "code_approval_timestamp_invalid"):
            self.verify_row(row)
        row = self.approval_row()
        row["comments"][1]["created_at"] = "not-a-timestamp"
        with self.assertRaisesRegex(gate.Denied, "release_approval_timestamp_invalid"):
            self.verify_row(row)

    def test_foreign_reviewer_task_issue_denied(self):
        bad_task = {"agent_id": CHO, "issue_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "status": "completed"}
        with self.assertRaisesRegex(gate.Denied, "reviewer_task_issue_mismatch"):
            self.verify_row(self.approval_row(), task_records={REVIEW_TASK: bad_task})

    def test_wrong_pr_in_issue_denied(self):
        row = self.approval_row()
        row["issue_description"] = "https://github.com/" + HARNESS + "/pull/2150"
        with self.assertRaisesRegex(gate.Denied, "issue_pr_link_missing"):
            self.verify_row(row)

    def test_wrong_pr_in_approval_denied(self):
        row = self.approval_row()
        row["comments"][1]["content"] = row["comments"][1]["content"].replace("PR 215", "PR 216")
        with self.assertRaisesRegex(gate.Denied, "missing_release_approval"):
            self.verify_row(row)

    def test_wrong_repo_in_approval_denied(self):
        row = self.approval_row()
        row["comments"][1]["content"] = row["comments"][1]["content"].replace("REPOSITORY " + HARNESS, "REPOSITORY " + PRODUCT)
        with self.assertRaisesRegex(gate.Denied, "missing_release_approval"):
            self.verify_row(row)

    def test_wrong_issue_number_denied(self):
        row = self.approval_row()
        row["issue_number"] = 999
        with self.assertRaisesRegex(gate.Denied, "issue_reference_mismatch"):
            self.verify_row(row)

    def test_uncompleted_reviewer_task_rejected(self):
        bad_task = {"agent_id": CHO, "issue_id": "01a1e0ac-5d9e-7c46-8add-67be5ff69dcc", "status": "running"}
        with self.assertRaisesRegex(gate.Denied, "reviewer_task_not_completed"):
            self.verify_row(self.approval_row(), task_records={REVIEW_TASK: bad_task})


if __name__ == "__main__":
    unittest.main()
