## Authenticated run admission (not public health)

The built-in Hermes `testEnvironment` previously counted `/health` HTTP 200 as
PASS even when the API bearer was invalid. A real, read-only Paperclip task
assigned to Engineer (`ARI-20`, run `42b42538-ac96-47ab-aac0-330e605b3332`)
failed at `POST /p/engineer/v1/runs` with HTTP 401 and
`hermes_gateway_auth_failed`; Hermes itself logged an invalid API key. The
agent and temporary staging bridge were rolled back after this test.

The owned adapter now extends testEnvironment with a *nonmutating*
`GET /p/<profile>/v1/runs/<fresh UUID>` using the configured bearer and
`redirect: error`. Real Hermes authenticates before returning a JSON
`run_not_found` 404. Only that specific authenticated 404 passes; HTTP 401,
403, unexpected proxy 404, redirects, failures and foreign-origin requests
fail closed. The bearer is not included in returned diagnostics or issue text.
This validates profile credential matching but does not replace an actual
model run, granted MCP tool call, formal review or production E2E.

## Verified profile routing

The current Coolify Hermes multiplexer serves `engineer`, `harness-engineer`,
`cto`, `cho`, `coo`, `mcp-engineer`, `ui-qa`, and `zari-github-pr-reviewer`.
Requests to the seven former `zari-*` development routes returned HTTP 404,
while their canonical routes returned HTTP 200. Native Paperclip adapter tests
using the existing secret references and an isolated staging bridge passed for
all eight canonical routes (8/8). This changes the owned adapter's identity
allowlist only; the production Paperclip `apiBaseUrl` values and bridge must be
migrated atomically via an authorized deployment before any actual run can use
this mapping. Do not copy or rotate credentials, expose the Gateway publicly,
or enable reviewer `low_trust_review` without a genuine sandbox driver.

# Native Paperclip MCP handoff to Hermes Gateway

This *owned transport-only* Paperclip adapter override uses Paperclip's supported
external adapter plugin mechanism. It retains the built-in Hermes Gateway HTTP/SSE
execution implementation; it only packages the **issuer-minted**, run-scoped
`runtimeMcp.getServers()` into the already deployed and source-pinned Hermes
`paperclip_run_mcp` receiver envelope. No broker, additional agent, model-mediated
tool relay, global MCP token or vendor file edit is introduced.

## Version and security contract

- Exact base adapter `@paperclipai/hermes-paperclip-adapter@2026.1207.0`.
- The explicit `role-map.mjs` allowlist binds eight existing delivery agents to
  their exact company and named Hermes profiles. Each profile must use its own
  `API_SERVER_KEY`. Only Paperclip-issued `runtimeMcp` assignments are forwarded;
  no new tool permissions are granted by the map. A reviewer run requires a
  nonempty native assignment. Ordinary text-only tasks may run without one,
  but static caller-supplied MCP envelopes are rejected. Unmapped agents remain
  on the built-in adapter. No credentials in Git.
- **Trust precondition (release HOLD):** Paperclip `low_trust_review` requires a
  real `sandbox` environment driver and an isolated execution workspace. The
  current Coolify-hosted Hermes Gateway is outside that Paperclip sandbox, so
  native preflight correctly rejects the reviewer. Do **not** change its trust
  preset to `standard`, disable the boundary, or label an external gateway as
  sandboxed. Promotion requires a genuinely sandbox-backed Hermes reviewer,
  independent security validation, and exact-head GitHub formal approval.
- Paperclip-to-Hermes localhost connector `127.0.0.1:18642` must forward to
  reviewed Coolify Gateway UUID `2sganhxhhnioiqh4an9g2f4k`, never the separate
  plain `hermes-fpe...` instance.
- Paperclip `PAPERCLIP_API_URL` must be a reachable, trusted public HTTPS base
  of this exact Paperclip installation so Hermes can call the issuer gateway.
- `sessionKeyStrategy=run`, UUID-bound `X-Paperclip-Run-Id`, a private
  `paperclip_run_mcp` envelope, and `tools:call` scope are mandatory.
- The Hermes receiver verifies the profile/run pairing and short-lived grant;
  the Paperclip Tool Gateway re-verifies permission, identity, expiry and
  revocation for each individual MCP tool call.
- **Redirect security mitigation (requires independent review):** the pinned
  built-in Hermes Gateway adapter uses implicit redirect-following fetch, which
  a negative HTTP 307 fixture proved can forward a synthetic run token off the
  original trusted loopback endpoint. The owned plugin now uses an
  `AsyncLocalStorage`-scoped fetch guard **for the eight mapped delivery roles**, enforcing
  an exact trusted endpoint and `redirect: error` for create/SSE/poll/stop.
  Real localhost HTTP 302/307/308 negative tests assert zero requests reached
  a separate collector for concurrent reviewer and Engineer runs; cross-profile
  fetches are denied and normal native wire tests still pass. This does **not**
  independently approve a production rollout, solve the sandbox incompatibility,
  or provide OS/filesystem isolation between shared-profile runtimes,
  or protect against an external actor replacing the process-wide fetch during
  an in-flight call. Reject if a previously installed fetch wrapper was changed.
  The plugin must remain subject to independent review and a verified sandbox
  execution model; HOLD stays in force.
- Only `https://paperclip.zariszlif.pl/mcp/gateways/gw_<32 hex>` and the two
  documented first-party MCP paths (plus the existing *exact* legacy `/mcp`)
  can receive a bearer. No redirect, untrusted host, sandbox bypass, broad token,
  or second controller.

## Native connection-control delivery

The adapter explicitly declares `runtimeToolDelivery: native_mcp` so Paperclip
can include its run-scoped connection discovery/request MCP server in
`runtimeMcp`. Ordinary task-bound delivery roles forward it through the same
private envelope. Non-task heartbeats do not receive unscoped controls. The
low-trust reviewer never receives this connection-control server or project
control credentials, and requires a real named assigned-tool gateway.
`supportsLocalAgentJwt` remains false: the remote gateway is not a trusted
local agent process. Connection discovery/request tools are not task-completion
credentials and cannot authorize repository access by themselves.

## Controlled promotion and E2E

1. Source branch/PR with passing `Native MCP Transport CI`, required base CI,
   independent GitHub review and unchanged HOLD policy.
2. Confirm Hermes Coolify image digest/SHA and named reviewer profile/key.
3. Install/reload the *reviewed* Paperclip external adapter through the native
   Adapter Manager, scoped to the existing `hermes_gateway` type with built-in
   fallback; configure each named endpoint and separately verify least-privilege
   native tool assignments. This transport does not mint Paperclip task API keys,
   create project GitHub grants, or supply a sandbox provider.
4. Install the *reviewed* `roles/paperclip-hermes-connect.sh` into the existing
   `paperclip-hermes-bridge.service` target and verify actual upstream/image.
5. Send an authorized test PR through GitHub App -> Paperclip -> Hermes Gateway
   and verify exact `tools/list`, `read_pull_request`, `begin_review`,
   `submit_review`, `formal_review` decisions and GitHub checks; test stale SHA,
   HOLD and wrong-user/grant denials. Verify both repos independently.
6. Only a separate, approved release is eligible for merge, CI, immutable image,
   Coolify deploy, authenticated prod E2E and rollback. NEVER remove GitHub
   `Paperclip Review`, 1 independent approval or existing required CI checks.

Rollback: pause/uninstall the external adapter via native Adapter Manager,
restore the previously recorded bridge script and restart only
`paperclip-hermes-bridge.service`; do not change unrelated Hermes profiles.

Test source locally with `npm ci --ignore-scripts && npm test`. Unit and
synthetic transport tests do not count as real issuer-bound production E2E.
