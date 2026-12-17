# Native source-root delivery smoke

Component: **GitHub Ops MCP**

This file is intentionally located inside the service-owned build root. A change to this file is a safe, non-runtime Git input for testing path-scoped CI selection. It must not change application behavior, container credentials or deployment authorization.

Acceptance conditions:

1. A feature branch in `jtrtdhrst/harness-zar-i-szlif` opens a PR to `main`; required `PR baseline` and `Verify GitHub PR and main checkout` checks succeed.
2. The PR is squash-merged to `main`; record the resulting 40-character commit SHA and verify the post-merge smoke check.
3. The source-root change must trigger the GitHub Ops MCP CI (`.github/workflows/github-ops-mcp-ci.yml`). This Git-backed Coolify application is built natively by Coolify from `mcp/github-mcp/**`; the redundant OCI publication in `.github/workflows/owned-runtime-images-ghcr.yml` was retired in ZARI-557. Check actual jobs (not just workflow definitions) and record their conclusions.
4. Confirm any candidate deployed via Coolify is tied to that SHA with a healthy runtime and a rollback path. **Do not** report production completion solely because GitHub CI succeeded.
5. A separate real Multica/Hermes agent run must independently demonstrate GitHub write access; commits made through an operator connector do not establish agent authorization.

This is a source-root trigger fixture, not a new deployment controller or a change to upstream Multica.

## Repeatable smoke event: 2026-11-28

The documentation-only change in this owned source root deliberately exercises source-path filtering on a `main` merge without altering application code, privileges or the runtime. Capture independently: PR checks, merged SHA, actual `publish` job + digest, Coolify webhook deployment with the same SHA, candidate container health, and any distinct immutable production promotion evidence. No candidate result substitutes for production E2E or authenticated agent GitHub write authorization.

## Live Coolify native GitHub App source webhook test (2026-11-28)

This documentation-only change is a deterministic source-root trigger to verify actual GitHub pull-request CI, post-merge owned OCI publishing, native Coolify auto-deploy of the Git-backed GitHub Ops MCP, readiness and exact source SHA readback. Existing runtime write configuration is not modified and no writer token is provisioned; this delivery smoke does not establish any agent push or merge permission. Production E2E acceptance requires a webhook deployment record with matching merge SHA and a healthy, `ready=true` MCP container. Existing rollback image tags remain available.
