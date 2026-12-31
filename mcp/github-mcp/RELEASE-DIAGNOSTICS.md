# Unified GitHub MCP — release diagnostics

This document supersedes the historic BGH token-file refresh instructions below. Do not install or enable `github-ops-reader-refresh.service` or `github-ops-reader-refresh.timer`, and do not project Multica credentials into a BGH volume.

## Intended runtime

- The BGH service reads one owner-provided `GITHUB_TOKEN` Coolify secret for its direct REST calls and the pinned official GitHub MCP read-only child.
- Inbound MCP caller authentication remains separate (`GITHUB_OPS_CALLER_TOKEN` or current Cloudflare Access validation).
- The service has no reader/writer/reviewer token files, no BGH token projector, and no BGH-specific systemd refresh.
- Multica's own native GitHub agent credentials and refresh lifecycle remain owned by Multica; no BGH token is mounted or injected into agent environments.
- BGH exposes no formal review-submission, ready-for-review, merge, or workflow-dispatch operation. Those steps remain in Multica's native flow.

## Pre-release checks

1. Read the exact source commit and the current Coolify application configuration.
2. Build the pinned child image and run the Node suite plus the actual child initialize/tool-catalog smoke check.
3. Keep `GITHUB_OPS_WRITES_ENABLED=false` until the owner enters a PAT in Coolify and `github_diagnose_access` returns the intended account and expected repository read access.
4. Confirm no old BGH reader volume or `GITHUB_OPS_*_TOKEN_FILE` variable remains on the candidate service.
5. Verify the actual consumer's `tools/list`, auth denial, and safe readback through the live MCP endpoint after an authorized deployment.
6. Verify Multica's native GitHub agent flow independently; no BGH file, token, timer, reviewer identity, or merge orchestration may participate.

## Release boundary

A source change, successful unit test, image build, or healthy container alone is not production E2E. Preserve ZARI-213's release HOLD and existing protected-branch/independent-review/release-authorization gates. Do not alter main protection or deploy without the separate release authorization. Record the previous image/configuration for rollback, and do not roll back Multica's native credentials as part of a BGH service rollback.
