# Native source-root delivery smoke

Component: **GitHub Ops MCP**

This file is intentionally located inside the service-owned build root. A change to this file is a safe, non-runtime Git input for testing path-scoped CI selection. It must not change application behavior, container credentials or deployment authorization.

Acceptance conditions:

1. A feature branch in `jtrtdhrst/harness-zar-i-szlif` opens a PR to `main`; required `PR baseline` and `Verify GitHub PR and main checkout` checks succeed.
2. The PR is squash-merged to `main`; record the resulting 40-character commit SHA and verify the post-merge smoke check.
3. The source-root change must trigger `.github/workflows/owned-runtime-images-ghcr.yml` as applicable. Check actual jobs (not just workflow definitions) and record their conclusions and artifact digests if published.
4. Confirm any candidate deployed via Coolify is tied to that SHA with a healthy runtime and a rollback path. **Do not** report production completion solely because GitHub CI succeeded.
5. A separate real Multica/Hermes agent run must independently demonstrate GitHub write access; commits made through an operator connector do not establish agent authorization.

This is a source-root trigger fixture, not a new deployment controller or a change to upstream Multica.

## Live Coolify native GitHub App source webhook test (2026-11-28)

This documentation-only change is a deterministic source-root trigger to verify actual GitHub pull-request CI, post-merge owned OCI publishing, native Coolify auto-deploy of the Git-backed GitHub Ops MCP, readiness and exact source SHA readback. The runtime's existing `GITHUB_OPS_WRITES_ENABLED=false` must remain unchanged; no new write permission is granted. Production E2E acceptance requires a webhook deployment record with matching merge SHA and a healthy, `ready=true` MCP container. Existing rollback image tags remain available.
