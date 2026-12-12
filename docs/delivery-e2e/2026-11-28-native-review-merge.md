# Native protected-branch review and merge validation — Harness

This file is an intentionally documentation-only acceptance fixture for the 2026-11-28 protected-branch E2E exercise. It adds no runtime or deploy orchestration.

## Required GitHub-native evidence

1. Commit on a task-scoped feature branch; do not write directly to protected `main`.
2. Open a non-draft PR targeting `main` with an immutable head commit SHA.
3. Submit a formal GitHub PR review with a distinct review ID, inspect its recorded state and any unresolved threads. A `COMMENT` review is an auditable review event, **not** an approval.
4. Wait for the exact-head `PR baseline` and `Verify GitHub PR and main checkout` checks and any additional mandatory branch rules. Do not fabricate or bypass successful checks.
5. Squash-merge only if native GitHub rules allow it; confirm PR `merged=true`, final `main` SHA and that new main CI ran.
6. Documentation-only changes should not cause application/MCP production deployments. For any actual service change, delivery is complete only after matching source SHA, image digest, running Coolify revision, functional E2E and rollback target.

## Security boundary

This fixture does not authorize changing runtime/application source, lifting Multica isolation/security HOLDs, granting a GitHub Ops writer credential, or substituting the operator's OAuth token for an agent's distinct identity. Record whether the PR/review/merge was performed by an agent session or by the separately connected operator API.
