# GitHub Ops MCP — scoped augmentation (not a deployment controller)

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `t09dqe2eppn2eiqmhzlf8xzp`; katalog `mcp/github-mcp/`; Dockerfile `mcp/github-mcp/Dockerfile`; implementacja: `server.mjs`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


Canonical source and Docker build context: `mcp/github-mcp/` in `jtrtdhrst/harness-zar-i-szlif`. Coolify BGH application must use `base_directory=/mcp/github-mcp`, `dockerfile_location=/Dockerfile` and reviewed `main`; do not build from `github-ops-mcp/` or `coolify-mcp/`. The Docker verify stage runs both HTTP regression suites.


An owner-authenticated GitHub operator MCP for the two current repositories. The 24-tool catalog includes source files and blob SHAs, branch reads/listing, pull requests/diffs, exact-SHA CI/runs, existing rule/deployment evidence, and guarded branch, commit, PR and merge mutations. It does not bypass GitHub rulesets, release HOLD or independent reviews. Workflow dispatch stays disabled because GitHub workflow_dispatch cannot atomically bind a mutable ref to a reviewed SHA.

## Fail-closed defaults

- Hard-coded repository ceiling: `jtrtdhrst/harness-zar-i-szlif`, `jtrtdhrst/zar-i-szlif`.
- `POST /mcp` requires either a constant-time checked `GITHUB_OPS_CALLER_TOKEN` or a cryptographically verified Cloudflare Access JWT restricted to the configured issuer, application AUD and owner email. The Cloudflare path requires `CF_ACCESS_ISSUER`, `CF_ACCESS_AUD`, `CF_ACCESS_OWNER_EMAIL` and Cloudflare Managed OAuth on the Access application. For GitHub API calls use the existing Coolify GitHub App: the independent host refresher mints a read-only installation token, and the `GITHUB_OPS_TOKEN_FILE` runtime path points to a private **read-only directory-mounted** `token.json`. A legacy `GITHUB_TOKEN` is accepted only when no token file is configured; a bad token file always fails closed. No PAT or private GitHub App key is injected into the container.
- `GITHUB_OPS_WRITES_ENABLED` defaults to false. `GITHUB_OPS_WORKFLOWS` defaults to `release-lanes-policy.yml` only. `GITHUB_OPS_WRITER_TOKEN_FILE=/run/secrets/github-ops/writer.json` is a separate, rotating GitHub App grant for explicit owner-authorized writes (including branch creation, feature-branch file commits, pull requests, exact-SHA merges, SHA-verified cancellation and safe branch-delete git leases). The old environment-provided `GITHUB_OPS_PUSH_TOKEN` is no longer accepted by production code; absent writer file denies mutations. Tests may inject credentials through explicit in-process configuration. `GITHUB_OPS_PINNED_BRANCHES` lists branches a live Coolify application tracks (default `feat/github-ops-mcp-20261120`); those are refused even when everything else passes. Keep it in sync with `ops/release-lanes.json`.
- `GET /health` is a liveness endpoint; `ready=false` explicitly means **not operational**, even if Coolify reports the container healthy.
- `tools/call` always returns `structuredContent` as a JSON **object**, never a bare array. GitHub list endpoints are wrapped with their own key and a `count` (`{deployments:[...],count}` / `{rulesets:[...],count}`), so an empty result is an empty list inside an object. A provider reply that is not a list fails closed (`DEPLOYMENTS_INVALID` / `RULESETS_INVALID`) instead of being emitted as a non-conforming payload.
- No generic shell, no arbitrary GitHub URL, no self-approval, branch protection mutation, auto-merge, token provisioning, Coolify deploy, HOLD bypass or implicit user delegation.
- The additional tools are 8 reads (`github_get_file`, `github_get_branch`, `github_list_branches`, `github_list_pull_requests`, `github_get_pull_request`, `github_get_pr_files`, `github_get_check_runs`, `github_get_workflow_runs`) and 5 writes (`github_create_branch`, `github_commit_file`, `github_create_pull_request`, `github_convert_pr_to_draft`, `github_merge_pull_request`). `github_convert_pr_to_draft` is the one-way HOLD projection: it verifies the exact repository, PR and head, converts through GitHub's native `convertPullRequestToDraft` mutation, reads the draft state back and exposes no ready or merge operation. New write tools enforce a separate GitHub App grant and `GITHUB_OPS_WRITES_ENABLED=true`; branch creation requires the exact current `main` SHA, branch commits require the exact branch SHA and current blob SHA for modifications, PR creation requires a verified branch SHA, and merges require a configured exact `GITHUB_OPS_MERGE_ALLOWLIST=repo:pr_number@head_sha`, an approval bound to that exact head, verified effective main review protection and GitHub's native protection. The merge path also re-reads the exact-head commit statuses: the required `COO release approval` context (pinned by the ruleset to App `5774969`) must be the newest status for that context and `success`. A later HOLD published on the same context supersedes an earlier approval, and a missing, unreadable or non-success status fails closed before any merge request. Native holds are also honoured directly: a draft pull request is refused, and an outstanding `CHANGES_REQUESTED` review blocks even when another reviewer approved earlier. A Multica issue blocked state is not readable from this service's GitHub-only credentials, so it must be projected as one of these GitHub states or a non-success COO status. Never issue generic arbitrary GitHub mutation requests or mutate `main` directly.
- The dedicated `github-ops-writer` role now requires exactly `actions:write`, `contents:write`, `pull_requests:write` and `metadata:read`; the original reader remains strictly read-only. Without App permission approval, a projected root-owned writer token file, and explicitly enabled writes the new mutation tools return `WRITE_DISABLED` or `WRITE_CREDENTIAL_MISSING`. Setting the flag is an operator task after independent review and writer-credential E2E; updating server source alone does not enable writes or refresh the ChatGPT client's cached tool schemas.
- `github_preview_branch_delete` verifies exact source SHA, a merged PR whose head SHA is exactly this branch head, a reachable merge commit, no open PR reference, no protection and no repository rules. It NEVER deletes. `github_delete_merged_branch` performs the same checks and then deletes **through the git protocol with an expected-SHA lease**: `git push --force-with-lease=refs/heads/<branch>:<expected> <remote> :refs/heads/<branch>`. The receive-pack delete command carries the old oid, so a push that lands after verification makes the server reject the lease (`STALE_LEASE_REJECTED`) — the ref and the concurrent commit survive. This replaces the unsafe REST `DELETE /git/refs`, which has no expected-SHA precondition. The command is an argv list (no shell), the push token is passed in the child environment (never argv, never a URL), and the result is read back: HTTP 404 afterwards, otherwise `DELETE_NOT_CONFIRMED`.
- `github_dispatch_workflow` is NOT exposed. GitHub `workflow_dispatch` with `ref: main` can run a different commit if main advances after checking SHA. Checking the run later detects the problem too late. Calls fail closed before any GitHub request (`TOOL_UNKNOWN`, zero provider traffic). No tool advertises a `workflow` input any more.
- A client that still lists `github_dispatch_workflow` has a stale cached tool table, not a live capability. The server never re-adds it; reconcile by re-initializing/re-registering the MCP server in the client (re-read `tools/list`) and confirm the advertised count is 20. That reconciliation is a client/connector-owner action, not a server change.
- Branch protection/ruleset endpoints may reply HTTP 403 due to GitHub App scopes or private-repository plan limitations. Never treat that as protection enabled.
- All writes must satisfy the separate existing CTO review, release HOLD, CI and operator access boundaries. This service does not enforce the complete GitHub→Coolify promotion policy.

## Release HOLD projection contract

A Multica `blocked` state or a HOLD comment is the durable record, not a merge control: this service has GitHub-only credentials and never claims to read Multica. Before the issue is updated with a HOLD, project it onto the exact PR:

1. Convert the PR to draft with `github_convert_pr_to_draft` (`repo`, `pr_number`, `expected_sha`). A draft cannot be merged by this service, and GitHub also refuses a direct merge of a draft even while an older `COO release approval` status is still green.
2. Where the authority exists, also request changes and publish a non-success `COO release approval` status on the exact head.
3. Record the HOLD in Multica (blocked status) only after the GitHub projection. A comment alone is never enforcement.

The owner clears a HOLD explicitly, never by inference: mark the PR ready for review in GitHub (this server deliberately has no ready operation), resolve or dismiss the changes request, and publish a fresh exact-head COO approval. The merge path still requires a non-draft PR, no outstanding changes request and the newest `COO release approval` status to be `success`.

## Run and check

`npm test` — HTTP-level and local-git positive/negative regressions (81 tests at this revision). These include disabled workflow dispatch, missing authentication, fail-closed branch deletion (writes disabled, missing push credential, pinned branch, stale SHA, protection, repository rules, unknown rule state, no merged PR), merge refusal after a superseding release HOLD, unavailable or absent COO release authorization, a ruleset that does not pin the COO context to its App, a draft candidate with a green status, an owner changes request predating a stale green status, the exact-head draft projection (idempotent, stale-head and readback-race denials, no ready or merge operation), and a schema-invariant regression that every advertised tool returns object `structuredContent` for empty and non-empty GitHub lists. The lease tests run against a throwaway local bare repository: a stale expected SHA is rejected and the ref survives; the exact SHA deletes it; a push that lands between verification and delete is refused by the lease. A rules endpoint that answers 403 "Upgrade to GitHub Pro" (private repo, no rulesets possible) is accepted only together with `protected: false`; any other 403 stays fail-closed. They make no real GitHub provider writes.

`PORT=3000 GITHUB_OPS_CALLER_TOKEN=<secure-secret> GITHUB_OPS_TOKEN_FILE=/run/secrets/github-ops/token.json node server.mjs`

The host's existing `multica-zar-github-app-refresh.service` reads its existing Coolify GitHub App and mints `github-ops-reader` with five read-only permissions (actions, administration, contents, deployments, metadata), plus an **explicitly opt-in** `github-ops-writer` grant scoped to Actions write, Contents write, Pull Requests write and Metadata read (`GITHUB_OPS_WRITER_MINT_ENABLED=true` in root-owned systemd configuration, disabled by default). Absent App approval cannot prevent existing reader refresh; disabling or rejecting the writer grant revokes stale source and projected credential files. These grants must be approved on the GitHub App before replacing the current runtime. `ops/harness/credentials/github-ops-token-project.py` projects the reader JSON under `/etc/github-ops-mcp/reader/token.json` and, when the writer grant exists, the writer JSON under `/etc/github-ops-mcp/reader/writer.json` (root:1000, 0640) after refresh. Mount the whole `/etc/github-ops-mcp/reader/` directory read-only at `/run/secrets/github-ops` in the BGH container; mounting just the token file is incorrect because atomic rotation changes the inode. The private key remains in Coolify; the runtime reads the renewed token per provider request, verifies identity, repositories, permissions, expiry and file ownership. Keep all writes disabled.

Deletion additionally needs the `git` binary in the image (the Dockerfile installs it) and the separate, rotating `GITHUB_OPS_WRITER_TOKEN_FILE` grant. Global Git configuration is suppressed and the credential helper restricts protocol, host and exact repository path. The deprecated `GITHUB_OPS_PUSH_TOKEN` environment variable is not accepted in production.

Use a Coolify **private, manual** staging application with `base_directory=/mcp/github-mcp`, `Dockerfile` build and `is_auto_deploy_enabled=false`. No FQDN, no public port, no production secrets in build args. Do not turn on writes/deletion in a test deployment. Register its private MCP URL in Multica only after independent authorization, a supported secure secret injection path, and test of the exact target runtime's network reachability.

## Immutable production image and credential rotation (ZARI-240)

The Git-backed Coolify UUID `t09dqe2eppn2eiqmhzlf8xzp` remains the previous release and rollback target. Build the approved SHA once in trusted-main CI; deploy the GHCR image from a tag pinned to that SHA and verify the **actual RepoDigest and OCI revision**. A Dockerfile rebuild on Coolify is a different artifact and does not satisfy that contract. The new Docker Image app receives no domain or traffic without a separate scoped COO gate.

**Parity role:** Existing production can read both `jtrtdhrst/harness-zar-i-szlif` and `jtrtdhrst/zar-i-szlif`. The separate newly minted `github-ops-reader-image` role preserves both repositories and exact permissions `actions:read`, `administration:read`, `contents:read`, `deployments:read`, `metadata:read`. The smaller `github-ops-reader-harness` role is reserved for single-repository canaries, not this production cutover. The legacy `github-ops-reader` and `github-ops-writer` roles are unchanged.

Use `GITHUB_OPS_TOKEN_FILE=/run/secrets/github-ops/token.json`, `GITHUB_OPS_TOKEN_FILE_ROLE=github-ops-reader-image`, `GITHUB_OPS_WRITES_ENABLED=false`, and an app-specific caller bearer. Do not set `GITHUB_TOKEN`, copy the old production App token or private key, or mount a writer credential. Coolify must mount a distinct named volume at `/run/secrets/github-ops`, owned by that new image-app UUID, with no other app attached. The host root projector writes `root:1000` mode `0640`, nlink=1 and atomically replaces the file; Node checks owner, group-write/world bits, app/installation ID, role, repos, permissions and expiry on every request using `O_NOFOLLOW` and `fstat`. Invalid or stale files fail closed.

**Rotation owner:** existing native `multica-zar-github-app-refresh.service` and its 15-minute timer. Add the distinct `github-ops-reader-image` mint to the installed native source, then opt in the existing refresh service by setting BOTH non-secret `GITHUB_OPS_IMAGE_APP_UUID` and `GITHUB_OPS_IMAGE_READER_VOLUME`. After minting, it calls `ops/harness/credentials/github-ops-image-reader-project.py` (installed separately at `/usr/local/libexec/github-ops-image-reader-project.py`) to verify and project that role into the uniquely attached Coolify volume. This is not a second authority or extra timer. Do not enable opt-in until the exact UUID/volume have been reviewed and approved; failed projection fails the refresh unit, and a missing or near-expired file makes `/health.ready=false`. Confirm **two successful scheduled rotations without restart** before calling production credential delivery durable.

Post-cutover E2E must verify Cloudflare Access denials outside the origin, bearer denials at the MCP, both-repo real `github_repo_info`, 24-tool list, `writes_enabled=false`, the approved GHCR digest and SHA revision, and an executable old-app alias rollback. `ZARI-213` HOLD stays independent.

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
the exact operator branch/PR allowlists, independent review and the existing
ZARI-213 / native release HOLD all remain binding.

`github_preview_branch_delete` uses commit-associated PR evidence with
individual merged-PR readback, validates merge ancestry, blocks protected/
pinned branches, and reports `deletion_supported=false` if the scoped writer
file is absent or invalid. No preview issues a provider write.

## MCP verification

- `initialize` then `tools/list` (authenticated): twenty-four tools.
- `github_get_deployments` for an exact SHA with no deployments returns HTTP 200 and `{"repo":...,"sha":...,"count":0,"deployments":[]}` — an empty list must not break the client schema.
- `tools/call` with repo outside ceiling: `REPO_DENIED` without provider traffic.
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

A registered ChatGPT BGH connector must refresh its MCP `tools/list` schema after the server has changed: current server advertises `github_delete_merged_branch` and never `github_dispatch_workflow`. An outdated cached connector tool list is not evidence that the server offers dispatch. Keep write operations disabled until reviewed exact-SHA CI + independent release authorization and provider E2E confirm the new grant flow.
