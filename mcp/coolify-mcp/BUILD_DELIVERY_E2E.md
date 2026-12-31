# Native Coolify MCP OCI source-root verification

Build source: `mcp/coolify-mcp/Dockerfile` in `jtrtdhrst/harness-zar-i-szlif`.

The OCI publisher for this service is `.github/workflows/coolify-mcp-ci.yml`, which keeps the unique PR Docker/OAuth/E2E tests. After the 2026-12-17 native Git cutover the Coolify Git-backed application builds and deploys `main`, so the publisher runs only on explicit `workflow_dispatch` for rollback recovery and still verifies the exact source SHA and registry digest. The `ghcr.io/jtrtdhrst/coolify-mcp` namespace remains the rollback reference. `.github/workflows/mcp-images-ghcr.yml` must not select `mcp/coolify-mcp/**`, because its differently named `harness-coolify-mcp` image would be a second publisher; the native main publication path filter is scoped only to `mcp/hindsight-mcp/**`.

This is a non-runtime test fixture. It does not grant Coolify API credentials, activate MCP writes, modify upstream Multica, deploy a production instance, or bypass any release hold. A successful OCI build is independent of HTTP authentication and production Coolify health verification.

The native workflow path regression in `ops/harness/release/test_zari213_image_workflows.py` enforces the repository-specific publication mapping and the exact allowlist.
