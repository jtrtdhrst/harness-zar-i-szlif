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


def step_block(text, name):
    """Return one complete step stanza inside a job."""
    marker = "      - name: " + name + "\n"
    if marker not in text:
        raise AssertionError("missing_step:" + name)
    body = text.split(marker, 1)[1]
    match = re.match(r"(?ms)(.*?)(?=^      - name: |\Z)", body)
    return marker + match.group(1)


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

    def test_push_freshness_defers_but_review_freshness_stays_strict(self):
        block = job_block(source(), "pr-baseline")
        self.assertIn("scripts/pr_review_freshness.py", block)
        push = step_block(block, "Defer pre-review approval freshness on push")
        review = step_block(
            block, "Reject stale or mismatched apparent approval on review")
        # A push never fails on an apparent approval: GitHub's dismiss-stale
        # and last-push-approval rules own the pre-review state, and an
        # obsolete failed required context can block the later review run.
        self.assertIn("if: github.event_name == 'pull_request'", push)
        self.assertIn("--defer-stale", push)
        self.assertNotIn("pull_request_review", push)
        # The review event is the authoritative decision and stays strict.
        self.assertIn("if: github.event_name == 'pull_request_review'", review)
        self.assertNotIn("--defer-stale", review)
        self.assertNotIn("github.event_name == 'pull_request'", review)

    def test_review_events_keep_the_existing_full_baseline(self):
        # Owner clarification: no second PR-baseline authorization/reuse gate.
        # Every review event runs the same required baseline, including builds.
        text = source()
        block = job_block(text, "pr-baseline")
        self.assertNotIn("pr_baseline_reuse", block)
        self.assertNotIn("id: reuse", block)
        self.assertNotRegex(text, r"(?m)^  checks: read$")
        self.assertNotRegex(text, r"(?m)^  actions: read$")
        build = block.split(
            "- name: Build changed owned Dockerfile contexts before merge", 1)[1]
        build = re.split(r"(?m)^      - name: ", build, maxsplit=1)[0]
        self.assertNotRegex(build, r"(?m)^        if:")
        self.assertIn("Validate canonical source roots and immutable publishing contracts", block)
        self.assertIn("Validate owned RepoWise staging Compose on relevant changes", block)


class ProductReleaseWorkflowTests(unittest.TestCase):
    def test_retired_product_release_workflow_is_absent(self):
        self.assertFalse((WORKFLOWS / "native-product-release-ci.yml").exists())

    def test_release_lanes_policy_uses_hosted_runner_and_exact_sha(self):
        workflow = (WORKFLOWS / "release-lanes-policy.yml").read_text(encoding="utf-8")
        self.assertNotIn("  pull_request:", workflow)
        self.assertNotIn("  pull_request_target:", workflow)
        self.assertIn("  push:\n    branches: [main]", workflow)
        self.assertIn("  workflow_dispatch:", workflow)
        self.assertIn("if: github.ref == 'refs/heads/main'", workflow)
        self.assertIn("runs-on: ubuntu-latest", workflow)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"', workflow)
        self.assertIn("  contents: read", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("python scripts/check-release-lanes.py --self-test", workflow)


if __name__ == "__main__":
    unittest.main()
