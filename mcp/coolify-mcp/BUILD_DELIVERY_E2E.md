# Native Coolify MCP OCI source-root verification

Build source: `mcp/coolify-mcp/Dockerfile` in `jtrtdhrst/harness-zar-i-szlif`.

The existing trusted-main GitHub Actions workflow `.github/workflows/mcp-images-ghcr.yml` must select only `coolify-mcp` when this source root changes, and publish an OCI image tagged with the exact merged `main` SHA and verified registry digest.

This is a non-runtime test fixture. It does not grant Coolify API credentials, activate MCP writes, modify upstream Multica, deploy a production instance, or bypass any release hold. A successful OCI build is independent of HTTP authentication and production Coolify health verification.

The selector regression in `scripts/test_select_mcp_builds.py` enforces the repository-specific build mapping and the exact allowlist.
