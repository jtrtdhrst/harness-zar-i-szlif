# Native Paperclip MCP handoff to Hermes Gateway

This *owned transport-only* Paperclip adapter override uses Paperclip's supported
external adapter plugin mechanism. It retains the built-in Hermes Gateway HTTP/SSE
execution implementation; it only packages the **issuer-minted**, run-scoped
`runtimeMcp.getServers()` into the already deployed and source-pinned Hermes
`paperclip_run_mcp` receiver envelope. No broker, additional agent, model-mediated
tool relay, global MCP token or vendor file edit is introduced.

## Version and security contract

- Exact base adapter `@paperclipai/hermes-paperclip-adapter@2026.1207.0`.
- Active **reviewer only**: Paperclip agent ID `e3646cdf-8093-4645-a391-0418a0bcdcc4`.
- Named Hermes Gateway profile `zari-github-pr-reviewer` must use its *own*
  `API_SERVER_KEY`, not CHO/default identity. No credentials in Git.
- **Trust precondition (release HOLD):** Paperclip `low_trust_review` requires a\n  real `sandbox` environment driver and an isolated execution workspace. The\n  current Coolify-hosted Hermes Gateway is outside that Paperclip sandbox, so\n  native preflight correctly rejects the reviewer. Do **not** change its trust\n  preset to `standard`, disable the boundary, or label an external gateway as\n  sandboxed. Promotion requires a genuinely sandbox-backed Hermes reviewer,\n  independent security validation, and exact-head GitHub formal approval.\n- Paperclip-to-Hermes localhost connector `127.0.0.1:18642` must forward to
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
  `AsyncLocalStorage`-scoped fetch guard **only for reviewer runs**, enforcing
  an exact trusted endpoint and `redirect: error` for create/SSE/poll/stop.
  Real localhost HTTP 302/307/308 negative tests assert zero requests reached
  a separate collector; normal native wire tests still pass. This does **not**
  independently approve a production rollout, solve the sandbox incompatibility,
  or protect against an external actor replacing the process-wide fetch during
  an in-flight call. Reject if a previously installed fetch wrapper was changed.
  The plugin must remain subject to independent review and a verified sandbox
  execution model; HOLD stays in force.
- Only `https://paperclip.zariszlif.pl/mcp/gateways/gw_<32 hex>` and the two
  documented first-party MCP paths (plus the existing *exact* legacy `/mcp`)
  can receive a bearer. No redirect, untrusted host, sandbox bypass, broad token,
  or second controller.

## Controlled promotion and E2E

1. Source branch/PR with passing `Native MCP Transport CI`, required base CI,
   independent GitHub review and unchanged HOLD policy.
2. Confirm Hermes Coolify image digest/SHA and named reviewer profile/key.
3. Install/reload the *reviewed* Paperclip external adapter through the native
   Adapter Manager, scoped to the existing `hermes_gateway` type with built-in
   fallback; configure the named endpoint and issue-bound reviewer permissions.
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
