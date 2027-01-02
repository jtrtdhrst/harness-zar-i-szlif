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

The native GitHub delivery checks live in the single protected gate workflow `.github/workflows/pr-merge-gate.yml`. Its `Verify GitHub PR and main checkout` job (the required ruleset context, formerly the duplicate `native-git-delivery-e2e.yml` workflow) runs on pull requests and every push to `main`; its `PR baseline` job carries the service-local regression checks and the changed-file syntax checks and does not rerun expensive checks on ordinary `main` pushes. This document is intentionally limited to repository delivery behavior, not an application feature or automatic deployment approval.

## Duplicate check runs on one head

GitHub evaluates a required context against the latest check suite for the workflow that emits it; older check runs for the same context stay in the API history but are obsolete. Historically a push that found a pre-head approval failed `PR baseline` and the later `pull_request_review` run on the same head was the current one; GitHub's protected-merge decision could still refuse on the obsolete failed context. Do not rerun the obsolete job and do not push an empty commit to clear it: a rerun needs Actions write that implementers do not have, and a new head invalidates the independent review. Source-controlled consumers should select the latest run per context instead of requiring a single run or accepting any historical success. An obsolete run can neither block nor satisfy a source-controlled consumer.

## Pre-review push baseline and exact-head review

GitHub's protected-merge decision can keep refusing with `Required status check "PR baseline" is failing` after the review-triggered run succeeded, because the push run left a failed required context on the same head. Exact-head review freshness is owned by GitHub's native ruleset: dismiss stale reviews on push and require approval of the most recent reviewable push. The retired standalone freshness script is not part of the gate.

COO authorization stays exact-head: `ops/harness/release/multica_native_release_gate.py` denies a `RELEASE_APPROVED` comment that names a different head as `stale_release_approval`. The current ruleset requires both Actions contexts, one fresh approval, last-push approval and no bypass actors.

## Affected-service selection

`PR baseline` is a required check and must report on every pull request, while the service build jobs it depends on are reusable workflow_call workflows. GitHub Actions native event path filters cannot apply to a reusable workflow called from the required gate, and filtering the gate itself would leave the required check unreported on unrelated pull requests. Event path filters also cannot distinguish executable YAML job changes from metadata-only shared-recipe edits. The minimal `.github/workflows/pr-check-service.yml` check therefore remains: source root and explicit watch paths use standard `git diff --no-renames`, while the shared recipe keeps the existing PyYAML job-level comparison with `shared_recipe_job` so metadata-only edits skip and real job changes rebuild consumers. Push-triggered service workflows keep their native `on.push.paths` filters.
