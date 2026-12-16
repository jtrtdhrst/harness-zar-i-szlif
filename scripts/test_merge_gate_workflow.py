"""Contract for the single protected PR/main delivery gate.

`Verify GitHub PR and main checkout` is a required GitHub ruleset context.
These assertions keep its exact job name, its PR and main-push coverage, the
checkout hardening and the preserved PR-baseline review freshness enforcement
from regressing when the gate workflow is edited.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
GATE = WORKFLOWS / "pr-merge-gate.yml"
RETIRED_DELIVERY_WORKFLOW = WORKFLOWS / "native-git-delivery-e2e.yml"
REQUIRED_CONTEXT = "Verify GitHub PR and main checkout"


def source():
    return GATE.read_text(encoding="utf-8")


def job_block(text, job_id):
    """Return one complete job stanza, independent of surrounding jobs."""
    if "\njobs:\n" not in text:
        raise AssertionError("missing_jobs")
    body = text.split("\njobs:\n", 1)[1]
    match = re.search(
        rf"(?ms)^  {re.escape(job_id)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", body)
    if not match:
        raise AssertionError("missing_job:" + job_id)
    return match.group(0)


class MergeGateWorkflowTests(unittest.TestCase):
    def test_required_context_is_emitted_by_exactly_one_workflow(self):
        owners = sorted(
            path.name for path in WORKFLOWS.glob("*.yml")
            if REQUIRED_CONTEXT in path.read_text(encoding="utf-8"))
        self.assertEqual(owners, ["pr-merge-gate.yml"])
        self.assertFalse(
            RETIRED_DELIVERY_WORKFLOW.exists(),
            "duplicate checkout workflow must stay retired")

    def test_required_context_keeps_its_exact_job_name(self):
        block = job_block(source(), "checkout-verification")
        self.assertRegex(block, rf"(?m)^    name: {re.escape(REQUIRED_CONTEXT)}$")

    def test_checkout_verification_runs_on_prs_and_main_pushes(self):
        text = source()
        for trigger in ("pull_request:", "pull_request_review:", "workflow_dispatch:"):
            self.assertRegex(text, rf"(?m)^  {re.escape(trigger)}")
        self.assertRegex(text, r"(?m)^  push:\n    branches: \[main\]\n")
        # No job condition: the required checkout context must run for every
        # trigger, including each main push.
        self.assertNotRegex(job_block(text, "checkout-verification"), r"(?m)^    if:")

    def test_checkout_asserts_exact_event_sha_and_persists_no_credential(self):
        block = job_block(source(), "checkout-verification")
        self.assertIn("persist-credentials: false", block)
        self.assertIn("EXPECTED_SHA: ${{ github.sha }}", block)
        self.assertIn("git rev-parse --verify HEAD", block)
        self.assertIn("git status --porcelain", block)
        self.assertIn("http.https://github.com/.extraheader", block)
        self.assertIn("refs/heads/main", block)

    def test_expensive_pr_baseline_is_not_rerun_on_every_main_push(self):
        text = source()
        block = job_block(text, "pr-baseline")
        self.assertRegex(block, r"(?m)^    name: PR baseline$")
        self.assertRegex(block, r"(?m)^    if: >-")
        self.assertIn("github.event_name != 'push'", block)
        self.assertIn("head_commit.modified", block)
        self.assertIn(".github/workflows/pr-merge-gate.yml", block)

    def test_exact_head_review_freshness_enforcement_is_preserved(self):
        block = job_block(source(), "pr-baseline")
        self.assertIn("scripts/pr_review_freshness.py", block)
        self.assertIn(
            "github.event_name == 'pull_request' || github.event_name == 'pull_request_review'",
            block)
        approval = block.split(
            "- name: Reject stale or mismatched apparent approval", 1)[1]
        # Reuse must never skip or soften the current-head approval check.
        self.assertNotIn("reuse", approval)
        self.assertIn("if: github.event_name == 'pull_request' || github.event_name == 'pull_request_review'",
                      approval)

    def test_review_event_reuses_only_proven_exact_head_source_builds(self):
        text = source()
        block = job_block(text, "pr-baseline")
        self.assertIn("id: reuse", block)
        self.assertIn("if: github.event_name == 'pull_request_review'", block)
        self.assertIn("python3 scripts/pr_baseline_reuse.py", block)
        # Read-only native provider evidence, nothing broader.
        self.assertIn("  checks: read", text)
        self.assertIn("  actions: read", text)
        self.assertNotIn("packages: write", text)
        build = block.split(
            "- name: Build changed owned Dockerfile contexts before merge", 1)[1]
        self.assertIn("if: steps.reuse.outputs.reuse != 'true'", build)
        # Evidence-producing steps keep running even when reuse applies.
        self.assertIn("Validate canonical source roots and immutable publishing contracts", block)
        self.assertIn("python3 -m unittest discover -s scripts -p test_pr_baseline_reuse.py -v", block)


if __name__ == "__main__":
    unittest.main()
