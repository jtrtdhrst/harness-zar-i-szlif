# Unified GitHub MCP build and delivery gate

This file defines acceptance evidence; it does not authorize production release.

## Input

- Source root is `mcp/github-mcp/` on the single approved feature branch.
- `GITHUB_TOKEN` is a Coolify secret supplied by the owner, never an input to Git, CI logs, a build arg, or chat.
- `GITHUB_OPS_CALLER_TOKEN` protects inbound MCP access and is separate from the GitHub PAT.
- Multica role credentials and BGH credentials are not shared.

## Processing

- Unit suite covers the HTTP MCP boundary, token-free error behavior, repo scoping, read diagnostics, atomic writes, protected refs, and absence of BGH review/merge/workflow-dispatch tools.
- Docker build pins `ghcr.io/github/github-mcp-server` by immutable OCI digest.
- Build stage launches the exact native child and verifies `initialize` plus its read-only `tools/list` catalog.
- Child is started with only `GITHUB_PERSONAL_ACCESS_TOKEN` from `GITHUB_TOKEN`; its server environment is sanitized.

## Durable save

- Code must be committed on one canonical feature branch and linked to one successor PR.
- No token files, tokens, copied secrets, or generated runtime volumes are committed.
- Preserve the existing release HOLD and production's source/branch settings.

## Delivery

- No push to a production-tracked branch, merge, or Coolify deploy without the separate authorized release gate.
- Production deployment is not complete merely because image build or app health succeeds.

## Consumer readback

After an authorized deployment and owner-entered token, verify through the actual Coolify MCP endpoint:

1. Inbound MCP authentication is accepted and unauthenticated calls are denied.
2. `tools/list` contains scoped native read tools plus custom tools, and no BGH review/merge/ready/dispatch tools.
3. `github_diagnose_access` identifies the intended GitHub account and reports read access for the configured repositories without exposing credentials.
4. A safe authorized write/readback succeeds only when writes have explicitly been enabled; otherwise it is denied before provider mutation.
5. Multica's native GitHub path works independently and has no BGH token-file mount or injected token.

## Rollback

Keep the previous Coolify image digest and configuration revision. Roll back only the BGH MCP service; do not roll back or overwrite Multica's native credential configuration. Production cutover remains blocked until all consumer checks and the release owner’s approval are recorded.
