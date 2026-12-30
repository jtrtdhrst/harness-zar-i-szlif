# GitHub Ops MCP — scoped augmentation (not a deployment controller)

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `t09dqe2eppn2eiqmhzlf8xzp`; katalog `mcp/github-mcp/`; Dockerfile `mcp/github-mcp/Dockerfile`; implementacja: `server.mjs`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


Canonical source and Docker build context: `mcp/github-mcp/` in `jtrtdhrst/harness-zar-i-szlif`. Coolify BGH application must use `base_directory=/mcp/github-mcp`, `dockerfile_location=/Dockerfile` and reviewed `main`; do not build from `github-ops-mcp/` or `coolify-mcp/`. The Docker verify stage runs both HTTP regression suites.


An owner-authenticated GitHub operator MCP for the two current repositories. The 39-tool catalog covers source files and atomic batch updates/deletions, tree/ref/commit/search reads, paginated branch/PR/diff evidence, CI jobs/logs/reruns, deployment statuses and provenance, PR lifecycle actions, formal independent reviews, native merge and CAS branch deletion. It does not bypass GitHub rulesets, release HOLD or independent reviews. Workflow dispatch stays disabled because GitHub workflow_dispatch cannot atomically bind a mutable ref to a reviewed SHA.

## Fail-closed defaults

- Hard-coded repository ceiling: `jtrtdhrst/harness-zar-i-szlif`, `jtrtdhrst/zar-i-szlif`.
- `POST /mcp` requires either a constant-time checked `GITHUB_OPS_CALLER_TOKEN` or a cryptographically verified Cloudflare Access JWT restricted to the configured issuer, application AUD and owner email. The Cloudflare path requires `CF_ACCESS_ISSUER`, `CF_ACCESS_AUD`, `CF_ACCESS_OWNER_EMAIL` and Cloudflare Managed OAuth on the Access application. For GitHub API calls use the existing Coolify GitHub App: the independent host refresher mints a read-only installation token, and the `GITHUB_OPS_TOKEN_FILE` runtime path points to a private **read-only directory-mounted** `token.json`. A legacy `GITHUB_TOKEN` is accepted only when no token file is configured; a bad token file always fails closed. No PAT or private GitHub App key is injected into the container.
- `GITHUB_OPS_WRITES_ENABLED` defaults to false. `GITHUB_OPS_WORKFLOWS` defaults to `release-lanes-policy.yml` only. `GITHUB_OPS_WRITER_TOKEN_FILE=/run/secrets/github-ops/writer.json` is a separate, rotating GitHub App grant for explicit owner-authorized writes (including branch creation, feature-branch file commits, pull requests, exact-SHA merges, SHA-verified cancellation and safe branch-delete git leases). The old environment-provided `GITHUB_OPS_PUSH_TOKEN` is no longer accepted by production code; absent writer file denies mutations. Tests may inject credentials through explicit in-process configuration. `GITHUB_OPS_PINNED_BRANCHES` lists branches a live Coolify application tracks (default `feat/github-ops-mcp-20261120`); those are refused even when everything else passes. Keep it in sync with `ops/release-lanes.json`.
- `GET /health` is a liveness endpoint; `ready=false` explicitly means **not operational**, even if Coolify reports the container healthy.
- `tools/call` always returns `structuredContent` as a JSON **object**, never a bare array. GitHub list endpoints are wrapped with their own key and a `count` (`{deployments:[...],count}` / `{rulesets:[...],count}`), so an empty result is an empty list inside an object. A provider reply that is not a list fails closed (`DEPLOYMENTS_INVALID` / `RULESETS_INVALID`) instead of being emitted as a non-conforming payload.
- No generic shell, no arbitrary GitHub URL, no author self-approval, branch protection mutation, auto-merge, token provisioning, Coolify deploy, HOLD bypass or implicit user delegation.
- Write tools enforce a separate GitHub App grant and `GITHUB_OPS_WRITES_ENABLED=true`. `github_convert_pr_to_draft` remains a safe HOLD projection. `github_mark_pr_ready_for_review` is restricted to a verified owner Cloudflare Access JWT, exact repo/PR/head preflight and readback; because GitHub's GraphQL mutation has no expected-head CAS, the server compensates by restoring draft if the head changes during the transition. Native required reviews/checks/rulesets still govern merge. Creating a PR defaults to `draft:true`; creating a ready PR also requires owner Access.
- `github_submit_pr_review` uses a separate, narrowly scoped reviewer App token file (`GITHUB_OPS_REVIEWER_TOKEN_FILE`), never the writer credential. The role must be `github-ops-reviewer-harness` (App `5774969`, installation `182354529`, only the Harness repo, `checks:read`, `contents:read`, `metadata:read`, `pull_requests:write`). The registered reviewer bot login `multica-zar-i-szlif[bot]` was independently read from GitHub's public user endpoint. Before any review POST, the tool queries GraphQL `viewer { login }` with the reviewer token, requires that exact App identity, and rejects case-insensitive PR-author matches; it then pins `commit_id` to `expected_sha` and verifies returned reviewer/event/head. If the reviewer file/role is absent or expired, review submission fails closed with `REVIEWER_CREDENTIAL_MISSING`/`AUTH_*`; do not substitute writer or author identity. No reviewer credential is provisioned by this source change, and the current production app has no reviewer-token-file setting, so formal-review production E2E remains unavailable until the authorized issuer projects that grant and the app mounts it.
- PR close and title/body update have exact-head preflight/readback but GitHub REST exposes no head-SHA CAS for these endpoints. They are optimistic operations, not atomic against a simultaneous branch push. Close refuses merged PRs; update cannot change head/base/state/draft. Atomic file edits/deletes instead create one tree and commit, then move only the exact branch parent with GraphQL `updateRefs.beforeOid`; stale file blobs or ref movement reject the whole batch.
- `github_merge_pull_request` calls GitHub's native `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge` with the exact head `sha` and `merge_method` (default `squash`); GitHub itself enforces required reviews, checks, rulesets, changes-requested reviews and branch protection. No MCP merge allowlist or custom COO status gate is used. A draft PR is still refused and merge readback is verified. Multica blocked state is not visible to this GitHub-only service; project it onto the PR as a draft/review/check hold.
- The dedicated `github-ops-writer` role now requires exactly `actions:write`, `contents:write`, `pull_requests:write` and `metadata:read`; the original reader remains strictly read-only. Without App permission approval, a projected root-owned writer token file, and explicitly enabled writes the new mutation tools return `WRITE_DISABLED` or `WRITE_CREDENTIAL_MISSING`. Setting the flag is an operator task after independent review and writer-credential E2E; updating server source alone does not enable writes or refresh the ChatGPT client's cached tool schemas.
- `github_preview_branch_delete` verifies exact SHA, default/protected/pinned/rules/open-PR guards and reports whether history is merged, closed-unmerged/cancelled, abandoned or unavailable. It never deletes. Merged-branch deletion additionally requires verified merged-PR identity and merge ancestry. Both delete tools use Git `--force-with-lease=refs/heads/<branch>:<expected>` CAS; no operator deletion allowlist is required. A concurrent push is rejected (`STALE_LEASE_REJECTED`) and preserved. No REST `DELETE /git/refs` is used. The command is an argv list, token is in the child environment (never argv/URL), and 404 readback is required.
- `github_dispatch_workflow` is NOT exposed. GitHub `workflow_dispatch` with `ref: main` can run a different commit if main advances after checking SHA. Checking the run later detects the problem too late. Calls fail closed before any GitHub request (`TOOL_UNKNOWN`, zero provider traffic). No tool advertises a `workflow` input any more.
- A client that still lists `github_dispatch_workflow` has a stale cached tool table, not a live capability. The server never re-adds it; reconcile by re-initializing/re-registering the MCP server in the client (re-read `tools/list`) and confirm the advertised count is 39. That reconciliation is a client/connector-owner action, not a server change.
- Branch protection/ruleset endpoints may reply HTTP 403 due to GitHub App scopes or private-repository plan limitations. Never treat that as protection enabled.
- All writes must satisfy the separate existing CTO review, release HOLD, CI and operator access boundaries. This service does not enforce the complete GitHub→Coolify promotion policy.

## Release HOLD projection contract

A Multica `blocked` state or a HOLD comment is the durable record, not a merge control: this service has GitHub-only credentials and never claims to read Multica. Before the issue is updated with a HOLD, project it onto the exact PR:

1. Convert the PR to draft with `github_convert_pr_to_draft` (`repo`, `pr_number`, `expected_sha`). A draft cannot be merged by this service, and GitHub also refuses a direct merge of a draft.
2. Where the authority exists, also request changes in GitHub; GitHub natively refuses a merge with outstanding changes-requested review, failed required checks or unmet branch rules.
3. Record the HOLD in Multica (blocked status) only after the GitHub projection. A comment alone is never enforcement.

The owner clears a HOLD explicitly, never by inference: call `github_mark_pr_ready_for_review` with a fresh expected head SHA through Cloudflare owner Access, then resolve or dismiss any changes request. That GraphQL transition has no native SHA precondition; BGH verifies before/after and restores draft if the head changed during the request. GitHub continues to enforce the live ruleset, required checks and review state at merge.

## Native diagnostics and pagination

- `github_list_branches`, `github_list_pull_requests`, `github_get_pr_files`, `github_get_check_runs`, `github_get_workflow_runs`, deployment/status lists, commit lists, comparisons and workflow jobs accept bounded `page`/`per_page` (1–100 where supported). Results carry `next_page`/`truncated`; where GitHub provides no `Link` header, a full page is marked `full_page_without_next_link` rather than silently claiming completeness. PR file patches are capped at 5,000 characters and identify missing/truncated patches.
- `github_get_check_runs` returns check `app` slug and `app_id`; `github_get_deployment_statuses` returns `performed_via_github_app` metadata where GitHub provides it (otherwise `null`). Workflow jobs do not have an authoritative publishing App field; BGH reports check-run URLs and run/head provenance without fabricating an App identity.
- `github_get_job_logs` requires job ID plus expected run SHA, follows only HTTPS GitHub log-storage redirects, never forwards the GitHub bearer to the log host, never returns signed URLs, and caps output at 256 KiB. `github_rerun_failed_jobs` requires an exact SHA, completed failed run, the Harness repository and an exact workflow path allowlist; the default is only `.github/workflows/github-ops-mcp-ci.yml`, not deployment workflows or same-basename files elsewhere.
- `github_search_code` appends the repository qualifier server-side and rejects caller-supplied `repo:` scope. GitHub may deny Code Search to an installation token; provider denial is surfaced explicitly, never converted to an empty result.

## Run and check

`npm test` — HTTP-level and local-git positive/negative regressions. Coverage includes unique per-tool schemas plus runtime unknown-argument rejection, native merge and exact-SHA readback, draft/ready/close/update/review PR lifecycle, independent-reviewer role and author-self-approval denial, one-CAS multi-file create/update/delete, pagination/provenance, bounded log redirects, allowlisted failed-job rerun, and abandoned/closed-unmerged/merged branch preview/delete protections. The lease tests run against throwaway local bare repos and prove stale/racing pushes preserve refs. Tests use fake GitHub HTTP plus local Git; they make no real GitHub provider writes.

`PORT=3000 GITHUB_OPS_CALLER_TOKEN=<secure-secret> GITHUB_OPS_TOKEN_FILE=/run/secrets/github-ops/token.json node server.mjs`

The host's existing `multica-zar-github-app-refresh.service` mints `github-ops-reader` with six read permissions (`actions`, `administration`, `contents`, `deployments`, `pull_requests`, `metadata`), plus an **explicitly opt-in** `github-ops-writer` grant scoped to Actions write, Contents write, Pull Requests write and Metadata read (`GITHUB_OPS_WRITER_MINT_ENABLED=true` in root-owned systemd configuration). The MCP runtime temporarily recognizes the documented five-permission legacy reader contract for compatibility, but PR provenance operations require the current six-permission grant. These grants must be approved on the GitHub App before replacing the runtime. `ops/harness/credentials/github-ops-token-project.py` projects the reader JSON under `/etc/github-ops-mcp/reader/token.json` and, when the writer grant exists, the writer JSON under `/etc/github-ops-mcp/reader/writer.json` (root:1000, 0640) after refresh. Mount the whole `/etc/github-ops-mcp/reader/` directory read-only at `/run/secrets/github-ops`; mounting just the token file is incorrect because atomic rotation changes the inode. The private key remains in Coolify; the runtime reads renewed tokens per provider request and verifies identity, repositories, permissions, expiry and file ownership. New staging deployments must keep writes disabled.

Deletion additionally needs the `git` binary in the image (the Dockerfile installs it) and the separate, rotating `GITHUB_OPS_WRITER_TOKEN_FILE` grant. Global Git configuration is suppressed and the credential helper restricts protocol, host and exact repository path. The deprecated `GITHUB_OPS_PUSH_TOKEN` environment variable is not accepted in production.

Use a Coolify **private, manual** staging application with `base_directory=/mcp/github-mcp`, `Dockerfile` build and `is_auto_deploy_enabled=false`. No FQDN, no public port, no production secrets in build args. Do not turn on writes/deletion in a test deployment. Register its private MCP URL in Multica only after independent authorization, a supported secure secret injection path, and test of the exact target runtime's network reachability.

## Immutable production image and credential rotation (ZARI-240)

The Git-backed Coolify UUID `t09dqe2eppn2eiqmhzlf8xzp` remains the previous release and rollback target. Build the approved SHA once in trusted-main CI; deploy the GHCR image from a tag pinned to that SHA and verify the **actual RepoDigest and OCI revision**. A Dockerfile rebuild on Coolify is a different artifact and does not satisfy that contract. The new Docker Image app receives no domain or traffic without a separate scoped COO gate.

**Parity role:** Existing production can read both `jtrtdhrst/harness-zar-i-szlif` and `jtrtdhrst/zar-i-szlif`. The `github-ops-reader-image` role preserves both repositories and exact permissions `actions:read`, `administration:read`, `contents:read`, `deployments:read`, `pull_requests:read`, `metadata:read`. The smaller `github-ops-reader-harness` role is reserved for single-repository canaries, not this production cutover. The legacy `github-ops-reader` and `github-ops-writer` roles are unchanged.

Use `GITHUB_OPS_TOKEN_FILE=/run/secrets/github-ops/token.json`, `GITHUB_OPS_TOKEN_FILE_ROLE=github-ops-reader-image`, `GITHUB_OPS_WRITES_ENABLED=false`, and an app-specific caller bearer. Do not set `GITHUB_TOKEN`, copy the old production App token or private key, or mount a writer credential. Coolify must mount a distinct named volume at `/run/secrets/github-ops`, owned by that new image-app UUID, with no other app attached. The host root projector writes `root:1000` mode `0640`, nlink=1 and atomically replaces the file; Node checks owner, group-write/world bits, app/installation ID, role, repos, permissions and expiry on every request using `O_NOFOLLOW` and `fstat`. Invalid or stale files fail closed.

**Rotation owner:** existing native `multica-zar-github-app-refresh.service` and its 15-minute timer. Add the distinct `github-ops-reader-image` mint to the installed native source, then opt in the existing refresh service by setting BOTH non-secret `GITHUB_OPS_IMAGE_APP_UUID` and `GITHUB_OPS_IMAGE_READER_VOLUME`. After minting, it calls `ops/harness/credentials/github-ops-image-reader-project.py` (installed separately at `/usr/local/libexec/github-ops-image-reader-project.py`) to verify and project that role into the uniquely attached Coolify volume. This is not a second authority or extra timer. Do not enable opt-in until the exact UUID/volume have been reviewed and approved; failed projection fails the refresh unit, and a missing or near-expired file makes `/health.ready=false`. Confirm **two successful scheduled rotations without restart** before calling production credential delivery durable.

Post-cutover E2E must verify Cloudflare Access denials outside the origin, bearer denials at the MCP, both-repo real `github_repo_info`, the 39-tool list, `writes_enabled=false`, the approved GHCR digest and SHA revision, and an executable old-app alias rollback. `ZARI-213` HOLD stays independent.

## Host-source drift and writer readiness preflight

After an approved merge, the root-owned systemd service must run the **reviewed**
`multica-zar-github-app-refresh.py` and `github-ops-token-project.py` versions
from this repository. Merely merging the source or obtaining a green GitHub
workflow does not update `/usr/local/libexec/` on the VPS. The existing systemd
`ExecStartPost` copies the reader `token.json` to the Coolify named volume;
the reviewed `github-ops-token-project.py` separately projects an opted-in,
validated short-lived writer into `writer.json` in that same **existing** volume,
atomically, and removes it on revocation. This path must first be installed on
the host after review; until then the live volume has no writer. Keep the
existing refresher timer; do not add a second token controller.

Run the source-controlled read-only preflight on the target host using the
exact checked-out approved SHA:

```sh
python3 ops/harness/credentials/github-ops-runtime-preflight.py --installed-dir /usr/local/libexec
```

The preflight compares both installed script digests, checks the presence and
filesystem metadata of three writer grant files, prints no secret content,
and returns code **2** for source drift. The optional `--require-writer`
returns code **3** when writer credentials are not provisioned. Neither a
matching preflight nor an enabled flag is permission to mutate GitHub:
separate GitHub App writer approval, `GITHUB_OPS_WRITES_ENABLED=true`,
independent review and native GitHub protections remain binding. The
`GITHUB_OPS_MERGE_ALLOWLIST` and `GITHUB_OPS_DELETION_ALLOWLIST` variables
are no longer used by the server.

`github_preview_branch_delete` uses commit-associated PR evidence with
individual merged-PR readback, validates merge ancestry, blocks protected/
pinned branches, and reports `deletion_supported=false` if the scoped writer
file is absent or invalid. No preview issues a provider write.

## MCP verification

- `initialize` then `tools/list` (authenticated): 39 tools, unique names, each with its own input schema and `additionalProperties:false`.
- `github_get_deployments` for an exact SHA with no deployments returns HTTP 200 with an object envelope, count, page, truncation and deployment list — an empty list must not break the client schema.
- `tools/call` with repo outside the advertised allowlist: `ARGUMENT_INVALID` (schema rejection) without provider traffic.
- Without a configured valid `GITHUB_OPS_TOKEN_FILE` (or legacy `GITHUB_TOKEN` when no file is selected): `AUTH_NOT_CONFIGURED` or file/scope errors without provider traffic.
- Without caller token or invalid token: 401.
- With a scoped production credential: verify GitHub `repo_info`, `get_deployments` for a known exact SHA, and provider error handling before enabling any write. Independent QA must read back effect and correlate immutable image digest + authenticated live service QA via Coolify.

The current native Multica ZARI-213 isolation HOLD applies: do **not** grant a high-privilege operator server to unisolated agents or move it into production until that trust boundary is independently proven.

## Historical Cloudflare staging state (2026-11-20)

- URL: `https://github-ops-mcp.zariszlif.pl/mcp`, behind an owner-only Cloudflare Access app with Managed OAuth.
- Cloudflare Access forwards `Cf-Access-Jwt-Assertion`; the origin validates RS256 signature, issuer, AUD, expiration and exact owner identity against Cloudflare's JWKS. Docker network access does **not** skip JWT checks.
- GitHub Ops MCP is registered in the Multica workspace MCP library but **not assigned to any agent** while ZARI-213 isolation and independent review remain blocked.
- Coolify staging auto-deploy is disabled. Existing main and production containers are unchanged.
- **Status is not ready:** no scoped GitHub API credential has been provisioned; `/health.ready=false`. The server only provides OAuth/MCP discovery and safe structured errors without it.
- Full external OAuth authorization-code login and a real GitHub provider E2E remain unverified; do not report source-only tests or Docker health as operational readiness.

## Client action cache and writer scope

A registered BGH connector must refresh its MCP `tools/list` schema after the server has changed: the current server advertises 39 unique per-tool schemas, including the new lifecycle/diagnostic operations and the two exact-SHA branch-delete tools, and never `github_dispatch_workflow`. An outdated cached connector tool list is not evidence that the server offers dispatch.
