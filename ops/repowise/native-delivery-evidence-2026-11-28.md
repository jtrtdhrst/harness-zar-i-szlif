# Native GitHub → Coolify delivery: observed failures and evidence (2026-11-28)

Status: **investigated; partially mitigated; not production E2E complete for all MCPs**. This is an observation record, **not release authorization**. The persisted release HOLD remains in force.

## Goal and acceptance contract

For every affected, release-authorized service, the native delivery path must show:

1. Multica issue and merged PR identify the exact reviewed source SHA on the appropriate branch.
2. Native GitHub Actions builds the impacted source root only, tests it and publishes an attested, immutable OCI digest (if image-based).
3. Coolify webhook / Git-backed deployment or an authorized digest promotion targets the correct service UUID without bypassing a HOLD.
4. The deployment queue returns a successful terminal deployment identifier.
5. The *running container* reports the intended source revision/image digest, not merely a healthy status or a successful CI job.
6. An authenticated functional production E2E succeeds, and rollback identity is retained.
7. Only then may the issue be marked Done. A documentation-only change is accepted as source-only and must not trigger a needless production image rollout.

## Direct observations

- GitHub Actions `native-git-delivery-e2e.yml` in both repos validates checkout/commit and source shape, **not a deployed runtime**. Do not use its success alone as production evidence.
- `mcp-images-ghcr.yml` and `owned-runtime-images-ghcr.yml` publish trusted-main OCI digests and intentionally emit `release_authorized: false` and `production_verified: false`. There is an explicit promotion/admission boundary.
- Product Web: GitHub Actions workflow run [46149508674](https://github.com/jtrtdhrst/zar-i-szlif/actions/runs/46149508674) completed successfully on 2026-11-28 for source commit `1072c128bed610816ca4c32296002b4a2425d759`. The production `/__release.json` endpoint returned that exact SHA during readback. **This proves the Product Web exact-SHA check passed; it does not prove all Product MCP/Harness components.**
- Coolify deployment queue shows webhook-triggered attempts (`is_webhook=true`) on Git-backed candidate apps. Webhook ingestion is operating; it is not the common root cause of those specific failures.
- `emailens-mcp-coolify-git-candidate` (`b9kopl6rohgzvt4xe2n1nb2g`): 2026-11-28 failed; logs state `EMAILENS_BRIDGE_TOKEN is required`. No application-level environment keys configured. **Mitigation applied and verified:** `is_auto_deploy_enabled=false` for this non-production candidate. Do not re-enable before isolated credentials and startup/E2E pass.
- `ubuntu-mcp-coolify-git-candidate` (`mq7dlbs5kdrytj81tmqth984`): failed with missing `/bridge-config/bridge-bearer-token` (ENOENT). No app-level environment keys. Requires a secure, candidate-scoped file/mount and an authenticated E2E, not copied production secrets.
- `coolify-mcp-coolify-git-candidate` (`gmhjl0et6iq9jqcwyatpmbbb`): failed because `COOLIFY_BASE_URL`, `COOLIFY_ACCESS_TOKEN` and `MCP_PUBLIC_URL` were absent. No app-level environment keys. The existing production Coolify MCP is a separate digest-pinned container; its health cannot validate the candidate.
- `supabase-mcp-coolify-git-candidate` (`j2cgtpvno54pjdchn9jvmte0`): failed with missing URL; no app-level environment keys.
- Other candidate apps and active production apps must be evaluated separately. **Do not disable production auto-deploy to suppress candidate failures**, nor provision a candidate with production-scope secrets merely to obtain a green healthcheck.
- Direct Coolify API readback using a server-local root-owned token worked, while the ChatGPT Coolify MCP calls failed internally. This isolates a connector/MCP path problem from the underlying Coolify API. The production Coolify MCP image was running with a mounted `/data` volume, but OAuth end-to-end was not proven.

## Repair and independent verification backlog

| Priority | Native repair | Verification |
| --- | --- | --- |
| P0 | Provision isolated candidate-scoped credentials, bearer-file mounts and required URLs through Coolify's supported configuration for Emailens, Ubuntu, Coolify and Supabase MCP | Candidate starts healthy and authenticated positive/negative MCP calls pass; then opt in to auto-deploy |
| P0 | Repair the actual Coolify MCP connector authentication/session rather than treating a healthy container as proof | Connected MCP can read the selected app, perform a permitted write in a safe scope and read back its result |
| P0 | For every production MCP, map release lane → source root → image publisher → immutable digest → Coolify UUID → exact running revision | A merged, authorized change yields the same source SHA and digest in production; otherwise fail the release |
| P0 | Preserve `ops/release-lanes.json` / ZARI-213 security HOLD, exact-SHA and per-UUID admission | Negative test denies unapproved promotion; approved lane has a complete promotion trace |
| P1 | Check per-service GitHub path filters and Coolify watch paths; prevent unrelated changes from triggering builds/deploys | Positive changed-path and negative unrelated-path regression tests |
| P1 | Connect verified deployment outcome to Multica completion, never automatically Done just on PR merge | Done only with deployment ID, digest/revision, production E2E and rollback evidence |

## Documentation/knowledge provenance

Native RepoWise decision candidate `30f63a49fe8c9719f9d492e1e509f101` records this diagnosis as **proposed**, not accepted owner policy. The accepted release contract, if present, remains authoritative; do not auto-confirm inferred decisions. Source SHA indexes were checked in RepoWise on 2026-11-28 (Harness `ffa4e1cdbc71a3dce5205993ebb14ec466dbd0ec`, Product `1072c128bed610816ca4c32296002b4a2425d759`). Reindex after the documentation merges.

This file contains no credentials and does not authorize deploying, bypassing review or modifying application source.

## OCI documentation-only regression

GitHub Actions run [46165184103](https://github.com/jtrtdhrst/harness-zar-i-szlif/actions/runs/46165184103) incorrectly published a new RepoWise publisher OCI image for the documentation-only merge of PR #284. PR #285 changed the native source-root selector to exclude Markdown files and added mixed-source regression tests. This paragraph is a **real post-fix Markdown-only canary**: a successful workflow must skip the image publication job while still running GitHub PR and checkout gates. Verify the actual post-merge job conclusions before accepting the fix.
