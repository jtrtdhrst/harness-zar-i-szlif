# Hermes Gateway build and Paperclip per-run MCP receiver candidate

**Canonical current status, evidence and end-to-end operations:**
[Hermes operations and E2E runbook](../OPERATIONS-STATUS.md).
H01 adapter/security source review was independently approved by CTO on
2026-11-04 for source commit `792598741832c31d91d74c8de9e787639944d13e`.
This is **not** approval for Hermes release or agent migration.
The volume-preserving host/runtime upgrade gates are in
[`ops/harness/runtime/hermes-1.0.3-upgrade.md`](../../../ops/harness/runtime/hermes-1.0.3-upgrade.md).


Source of truth: jtrtdhrst/harness-zar-i-szlif. Base image is pinned to
`nousresearch/hermes-agent@sha256:e9dd9c02a6545a48f0f3d2c8540dfd5f84d1b2666bb14072adafacbaeaf4149d`
(linux/amd64; Hermes v1.0.3, upstream source commit
`0d1146454c1f98757ec420f14ab480c29dc8367e`).

Coolify candidate build contract: use the **per-service reviewed promotion policy**
(PR #41 merged), not an assumed globally forced `main` branch. Build context
`/integrations/hermes-paperclip/gateway`, Dockerfile `/Dockerfile`,
watch path `integrations/hermes-paperclip/gateway/**`, health
GET http://127.0.0.1:8642/health. Persistent /opt/data and existing profile keys
remain managed by Coolify. No secrets in the image or Git.

## Runtime patch (source pinned)

install_run_mcp.py checks SHA-256
`2d354c3df231c5063ed234ec284861809df817046a72b67cd924aed480d0d940`
for the pinned Hermes v1.0.3 `gateway/platforms/api_server_runs.py` and fails
the build on drift. The installer was applied to the official v1.0.3 source
file and all exact anchors matched; the pinned image build and runtime tests
remain required before this change can be accepted. It installs a private
ephemeral bridge using Hermes'
existing session_local_mcp._borrowed registry; run_mcp.py validates the grant.
Historical v0.22.5 image build, Python compilation, and synthetic 401/403
admission checks passed. They do not certify the v1.0.3 candidate. Neither the
official-source patch check nor an isolated health response is proof of a
positive Paperclip-issued run or production compatibility.

## Wire contract — adapter and receiver

The Paperclip Hermes adapter POSTs to the named profile's /v1/runs endpoint
using that profile's distinct API_SERVER_KEY. X-Paperclip-Run-Id contains the
canonical Paperclip run UUID. Private JSON field paperclip_run_mcp carries:
version=1, company_id, agent_id, issue_id, run_id, profile,
scopes=["tools:call"], expires_at (ISO UTC) and
servers=[{name, url (HTTPS), token (opaque Paperclip bearer)}].

Security boundary for bearer destinations (verified production issuer contract on 2026-11-06):
- Existing legacy destination remains the **exact** HTTPS URL `https://paperclip-mcp.zariszlif.pl/mcp`, or separately operator-listed exact HTTPS `/mcp` URLs via `HERMES_PAPERCLIP_MCP_URLS`.
- **Actual Paperclip Core native issuer** creates run-bound named gateways under `https://paperclip.kompaszbiorek.pl/mcp/gateways/gw_<32 lowercase hex>`; this strict first-party hostname + path pattern is admitted. The Core's exact `/api/mcp/project-tools` and `/mcp/runtime-tools` may also be admitted; all still require independently validated run-specific bearers.
- There is **no wildcard hostname, path suffix, arbitrary `/mcp` subpath, query/fragment, HTTP, port override, URL credentials, encoded-path escape or cross-origin bearer redirect**. Hermes' MCP client enforces `strict_redirect_headers`; Paperclip Core itself validates scope, run, agent, expiry and revocation on every call.
- An explicit empty `HERMES_PAPERCLIP_MCP_URLS` disables **all** borrowed remote MCP servers (including the first-party Core routes). A request body can never extend the allowed origins. Tests in `tests/test_run_mcp.py` cover valid gateway URLs, SSRF/path negatives and operator disable semantics.

Root cause of the 2026-11-06 first true Designer canary HTTP 403: the former Hermes receiver only allowed `/mcp` on the external MCP host and therefore rejected Paperclip's **real** `/mcp/gateways/gw_<id>` URLs before a tool could run. This patch fixes that versioned wire mismatch without copying a token to logs or changing Paperclip's issuer authority.

The receiver strips paperclip_run_mcp before routing, prompts, session history,
durable run status or Opik. The tool config is registered only while the
synchronous agent turn is running and cleared on exit/error. The caller-provided
run ID and profile cannot on their own confer authorization: the profile
API_SERVER_KEY authenticates the route and the Paperclip MCP gateway verifies
the original short-lived bearer and actual grant on EVERY tool call, including
run/agent identity, access and revocation.

The adapter MUST set sessionKeyStrategy=run and provide an actual UUID. It
derives the profile from the named URL, uses only runtimeMcp.getServers()
(not payloadTemplate), sends its token only in the ephemeral request, and
redacts the bearer in every error/log path. The local expires_at is an
admission bound, not a substitution for the issuer's token expiry.

## Historical v0.22.5 validation and remaining release gates

- Standalone Python grant-validation tests: 4/4 PASS.
- Installer dry-run against exact running pinned source checksum: PASS.
- Isolated Docker build and Python compilation: PASS.
- Local isolated container module import, HTTP health 200: PASS.
- Unauthenticated POST returned 401; authenticated malformed/null grant 403.
- **Historical** adapter Vitest 104/104 and TypeScript PASS in earlier worktree.
- **Current approved H01 source**: Vitest 114/114, adapter TypeScript PASS,
  `git diff --check` PASS; pinned image Vitest 108/108, adapter TypeScript
  PASS; source SHA-256 exact match; 3/3 code-HEAD GitHub CI SUCCESS.
- A real local HTTP 307/308 redirect regression using **synthetic** bearer
  produced zero redirected-target calls and zero detected token disclosures.
  These checks do **not** prove a real Paperclip-issued token path.

BLOCKED for production **despite the completed independent H01 CTO source review**:
real Paperclip-issued token and named profile authentication; native Named MCP
Wiki + Skills read with positive and negative run/agent authorization; Hindsight
selfhost retain, separate session exact recall and cross-bank denial; Opik
thread_id and task_id with the SAME real Paperclip run UUID; reviewed merge,
GitHub-to-Coolify exact SHA/digest, rollback and cohort-by-cohort verification.
No Core edits, Cloud data deletion or mass agent cutover permitted.

## Audited native run-scope positive controls — 2026-11-04

The source-pinned candidate image was rebuilt from current receiver code, not reused from an older image:

- GitHub receiver PR #36 candidate revision `965ad5a77bcea3a9fd837c628fda21c27c0ba915`.
- Docker image (isolated, NOT production): `hermes-gateway-runmcp-candidate:965ad5a`, image ID `sha256:afb7651ccd0a41f82483c1784cee3d6eb79fbbabbcb7e2cf57f0e7ab5ade6e51`.
- Image `/opt/hermes/gateway/run_mcp.py` SHA-256 `b9fcbaed6f1ac385cc5497438514a2aa2b7ce01c1d2cc5457215d3a8aaccf80a` matches the actual GitHub source.
- `python3 -m py_compile` and image import of modified Hermes `_RunLaunch` **PASS**.
- New `tests/test_run_mcp_scope.py` supplies 5 native-registry seam tests: positive scoped registration and cleanup, concurrent role/run isolation, wrong-profile admission denial, missing-discovery rejection, cleanup under agent exception. Combined with 7 grant/auth tests: **12/12 PASS**, repeated using the newly built image in `--network none` with synthetic test credentials.
- **Not real external MCP E2E:** the scope tests mock only the native `_borrowed` registry boundary; no real Paperclip-issued bearer, real Wiki call, or correlated Opik Hermes trace is asserted. No production container or profile was altered.

## Existing plugin compatibility migration (clone only)

The v1.0.3 image includes `plugin-compat/prepare_home.py`. It parses enabled
plugin manifests with Hermes' native manifest parser, collects their declared
Python requirements (including legacy `pip_dependencies`), and provisions them
with native `pm.ensure_environment` in a dependency generation under the clone.
The PM lock and environment receipt remain in that clone; the helper does not
install into Hermes' global environment, hard-code replacement packages, patch
plugin files, or change the enabled/disabled selection. Hermes' native doctor
then loads each installed plugin. Opik's 12 undeclared-hook warnings are accepted
only alongside a successful native doctor exit; its manifest is not modified.

Use only a **credential-free, isolated copy** of the old `/opt/data` home. Do
not mount the live volume or provide credentials. Add the marker to that copy
only after sanitizing it:

```sh
printf 'credential-free-clone-v1\n' > /path/to/clone/.zari506-plugin-home-clone
```

Run the sync phase in a disposable candidate-image container with package-index
egress but no credentials, host mounts, or host sockets. It uses only a read/write
bind of the clone:

```sh
docker run --rm --read-only \
  --mount type=bind,src=/path/to/clone,dst=/opt/plugin-home,rw \
  -e HERMES_HOME=/opt/plugin-home \
  -e TMPDIR=/tmp \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --entrypoint python3 <candidate-image> \
  /opt/hermes/gateway/plugin-compat/prepare_home.py \
  --phase sync --home /opt/plugin-home
```

Then run the plugin load/doctor phase in a separate container with networking
disabled and only the same clone mounted. The helper refuses to run doctor unless
`/sys/class/net` contains only `lo`:

```sh
docker run --rm --network none --read-only \
  --mount type=bind,src=/path/to/clone,dst=/opt/plugin-home,rw \
  -e HERMES_HOME=/opt/plugin-home \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --entrypoint python3 <candidate-image> \
  /opt/hermes/gateway/plugin-compat/prepare_home.py \
  --phase doctor --home /opt/plugin-home
```

Both phases require the original config to keep Hindsight, Opik, and Tokenwatch
enabled and Ponytail disabled; neither phase may change `config.yaml`. The doctor
phase explicitly checks all four installed plugin targets and fails on any native
doctor error. This is a source-controlled migration tool and contract test, **not**
evidence that the private plugin-home E2E has run. Do not execute it against
production `/opt/data`; production dependency migration remains a separately
approved, backed-up release operation.

**Historical note only:** this earlier candidate had a wedged reviewer and
missing H01 approval. That condition was resolved: Paperclip issue
`KOMAA-1564` is `done` with independent first-class CTO approval at
2026-11-04 19:14 UTC. H02/H05, the real issuer-bound Wiki/Skills test,
negative grant lifecycle tests, Hindsight cross-bank checks, same-run Opik,
GitHub/Coolify digest promotion and rollback **remain separate release gates**.
The authoritative, ordered checks and evidence requirements are in the
[operations runbook](../OPERATIONS-STATUS.md).
