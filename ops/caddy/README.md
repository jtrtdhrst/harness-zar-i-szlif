# Coolify MCP: signed Access JWT before local Docker gateway

The production Caddyfile is currently an existing host-mounted infrastructure configuration at `/data/caddy/Caddyfile`, not a file in this repository. This directory stores the minimal source-controlled migration for that existing configuration. It is a **one-shot configuration migration**, not another dispatcher, controller or timer.

## Defect

The existing `@local_hermes remote_ip 172.19.0.1/32` matcher precedes the Cloudflare Access origin bridge. NAT causes host-side Hermes traffic carrying a valid Cloudflare Access service identity to match that rule. The upstream native OAuth handler then rejects the request with HTTP 401, `invalid_token: Missing Authorization header`.

## Security-preserving correction

`coolify-mcp-access-jwt-first.patch` inserts a more specific, first-match `Cf-Access-Jwt-Assertion` route to `coolify-mcp-access-bridge:9102`. The bridge verifies the Cloudflare JWT signature, issuer, audience, expiry and principal before injecting its existing origin credential. A locally fabricated header without a valid JWT remains HTTP 401. Ordinary local traffic without a JWT retains the existing native OAuth route, and other traffic retains the existing bridge route. No bypass, public unauthenticated route, new tunnel or copied Coolify API token.

## Release admission

1. Confirm the exact authorized Harness `main` SHA and trusted pull-request/main CI; use the signed/approved configuration change only. Preserve service release HOLD: this route change does **not** authorize a Coolify MCP image promotion.
2. Confirm the live host config is the assessed baseline (`sha256:5c7034a57f6d880869033c7103d2400ec1251af8372b2f4ed2fa850aa4ef0f7b`). Re-evaluate any drift rather than applying blindly.
3. Run `python3 -m unittest discover -s ops/caddy -p 'test_*.py' -v`, then `patch --batch --no-backup-if-mismatch --dry-run -p1 -d /data/caddy -i ops/caddy/coolify-mcp-access-jwt-first.patch`.
4. Validate a temporary patched copy with the **same immutable running Caddy image** using `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` in a network-isolated disposable container. Do not edit the running container's filesystem.
5. Only after approvals and passing validation, apply the reviewed patch to the host-mounted config and use Caddy's supported reload mechanism; compare live config SHA, process health and route readback.
6. In a fresh **actual** Multica COO task, verify authenticated `tools/list`, a read-only `tools/call`, and denied unauthorized access, recording the run, exact target UUID and results. Never infer availability from enabled bindings.
7. If the reload, access canary or regression fails, apply the reviewed patch in reverse, reload, prove original route behavior and retain the original production release HOLD.

Cloudflare Access machine identity is stored only in the COO native agent environment. Its service token must be rotated before expiry; never commit it or send it to the model, CLI output or logs.
