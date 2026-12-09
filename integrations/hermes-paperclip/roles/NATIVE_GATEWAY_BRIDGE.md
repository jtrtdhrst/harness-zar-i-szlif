# Native Paperclip → Hermes Gateway bridge

The existing Paperclip agents use `http://127.0.0.1:18642/p/<profile>` via the
existing `paperclip-hermes-bridge.service`. On 2026-12-09 the helper on the VPS
pointed to the **exited** legacy `hermes-fpe7gmkwires5abh6byx2os5` container.
The healthy Coolify-managed Hermes Gateway has resource UUID
`2sganhxhhnioiqh4an9g2f4k`.

This fix modifies **only the owned helper source**. No vendor adapter, gateway
receiver, GitHub MCP proxy, scheduler, agent or secret is modified.

## Release (after independent review, required CI, HOLD authorization)
1. Confirm Coolify resource `2sganhxhhnioiqh4an9g2f4k` is the canonical
   production Hermes Gateway, healthy on port 8642, and pinned image digest.
2. Run `sh integrations/hermes-paperclip/roles/test-native-gateway-bridge.sh`.
3. Install reviewed script atomically at
   `/usr/local/libexec/paperclip-hermes-connect`, keeping an immutable backup
   of previous content and the source commit SHA in deployment evidence.
   Retain the **existing** `paperclip-hermes-bridge.service` (no new service).
4. Confirm `GET http://127.0.0.1:18642/health` HTTP 200 from the host,
   then run an authenticated, read-only Hermes profile admission through
   the **same** Paperclip credentials; a public health check is not sufficient.
5. Verify an actual Paperclip task starts, Hermes receives the correct profile
   and model, its native tool access works, output returns to the task, and the
   independent GitHub review status is correct.
6. Restart/redeploy regression: when Coolify replaces the container with the
   same UUID, the script must reconnect without changing Paperclip agent config.

## Rollback
Restore the previous helper file atomically, retaining its owner, mode and
service unit. If the previous target is already dead, do not claim rollback
restored working connectivity; leave release HOLD and record the failure.

## Security
The helper fails closed if the exact Coolify resource is absent, unhealthy, or
has no valid PID. It uses Docker's network namespace only to reach the
existing localhost-only Hermes API; no public listening port or auth bypass.

This change fixes the stale bridge. It does **not** solve any independent
Hermes profile API key mismatch, missing per-run Paperclip MCP tool delivery,
or GitHub branch review. Those require separate authenticated E2E proof.
