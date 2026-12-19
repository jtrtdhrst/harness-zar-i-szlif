# Native GitHub delivery verification

Repository: `jtrtdhrst/harness-zar-i-szlif`.

This is the lightweight native GitHub delivery contract. It does not replace Multica, add an agent permission broker, or implement a deployment controller.

1. An assigned Multica agent checks out this repository through the native Multica workspace/worktree mechanism.
2. The actual Hermes task process uses standard `git` and GitHub CLI. `gh auth status` **must succeed in that process** before claiming agent write access. Successful GitHub operations by a separate operator do not establish agent permission.
3. Commit to an unprotected feature branch and push with an authenticated GitHub identity; open a pull request targeting `main`.
4. Read GitHub's effective `main` rules before each release; this snapshot can change. On 2026-12-14, `main-protection` required one approving review, dismissed stale approvals on push, required approval of the latest push and resolution of review threads, required both `PR baseline` and `Verify GitHub PR and main checkout`, and allowed squash merges only. Any applicable issue-specific COO premerge authorization and release HOLD are additional gates; this repository snapshot does not authorize a release.
5. After merge, read the exact `main` SHA and verify the `Verify GitHub PR and main checkout` job of the `PR Merge Gate` workflow passed at **that SHA**.
6. Image publishing, Coolify source selection, production health and release SHA readback are **separate** deployment checks. Do not claim a full production release based on GitHub CI alone.

For a non-mutating agent authentication probe, target a task-owned non-main branch that does not already exist: `GIT_TERMINAL_PROMPT=0 git push --dry-run origin HEAD:refs/heads/<task-owned-test-branch>`. A repository object's `permissions.push` value alone is not conclusive evidence of an installation token's Git write access; test the actual task-local Git transport instead. A successful dry-run is not proof of a real push and must be reported as such; preserve the sanitized provider error if it is denied.

The native GitHub delivery checks live in the single protected gate workflow `.github/workflows/pr-merge-gate.yml`. Its `Verify GitHub PR and main checkout` job (the required ruleset context, formerly the duplicate `native-git-delivery-e2e.yml` workflow) runs on pull requests and every push to `main`; its `PR baseline` job carries the review-freshness enforcement and the changed-root Docker builds, and does not rerun those PR-only builds on ordinary `main` pushes. This document is intentionally limited to repository delivery behavior, not an application feature or automatic deployment approval.

## Duplicate check runs on one head

GitHub evaluates a required context against the latest check suite for the workflow that emits it; older check runs for the same context stay in the API history but are obsolete. Historically a push that found a pre-head approval failed `PR baseline` and the later `pull_request_review` run on the same head was the current one; GitHub's protected-merge decision could still refuse on the obsolete failed context (see the next section). Do not rerun the obsolete job and do not push an empty commit to clear it: a rerun needs Actions write that implementers do not have, and a new head invalidates the independent review. Source-controlled consumers therefore select the latest run per context (`scripts/required_check_policy.py`, `verify_required_check_runs` in `scripts/coo_premerge_publisher.py`) instead of requiring a single run or accepting any historical success. An obsolete run can neither block nor satisfy a source-controlled consumer.

## Pre-review push baseline and the strict review event

GitHub's protected-merge decision can keep refusing with `Required status check "PR baseline" is failing` after the review-triggered run succeeded, because the push run left a failed required context on the same head. The push event is therefore not a review-freshness decision:

- On `pull_request` (push), `PR baseline` runs the complete source and CI baseline, but `scripts/pr_review_freshness.py --defer-stale` only reports an apparent approval that is stale or names another SHA. The ruleset already dismisses stale approvals and requires approval of the most recent reviewable push, so the pre-review state is owned by GitHub's native review rule. Deferral never accepts the approval, and it does not hide missing evidence: malformed input or an unavailable head timestamp still fails.
- On `pull_request_review`, the same script runs strictly and fails closed on a reassociated pre-head approval, a mismatched commit, an approval naming another SHA or a missing submission timestamp. This is the authoritative freshness decision for the exact head.

COO authorization stays exact-head: `ops/harness/release/multica_native_release_gate.py` denies a `RELEASE_APPROVED` comment that names a different head as `stale_release_approval`, and the ruleset requires the COO-pinned `COO release approval` context in addition to both Actions contexts, one fresh approval, last-push approval and no bypass actors.
