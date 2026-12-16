# Native Coolify MCP OCI source-root verification

Build source: `mcp/coolify-mcp/Dockerfile` in `jtrtdhrst/harness-zar-i-szlif`.

The trusted-main OCI publisher for this service is `.github/workflows/coolify-mcp-ci.yml`, which keeps the unique PR Docker/OAuth/E2E tests and publishes `ghcr.io/jtrtdhrst/coolify-mcp` tagged with the exact merged `main` SHA and a verified registry digest. That namespace is the live Coolify service and rollback reference. `.github/workflows/mcp-images-ghcr.yml` must not select `mcp/coolify-mcp/**`, because its differently named `harness-coolify-mcp` image would be a second publisher; `scripts/select_mcp_builds.py` therefore excludes this service.

This is a non-runtime test fixture. It does not grant Coolify API credentials, activate MCP writes, modify upstream Multica, deploy a production instance, or bypass any release hold. A successful OCI build is independent of HTTP authentication and production Coolify health verification.

The selector regression in `scripts/test_select_mcp_builds.py` enforces the repository-specific build mapping and the exact allowlist.
