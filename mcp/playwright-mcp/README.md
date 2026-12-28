# Playwright MCP

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `9e4fzsodixl4qzzap4zg0ntp`; katalog `mcp/playwright-mcp/`; Dockerfile `mcp/playwright-mcp/Dockerfile`; implementacja: `idle-proxy.cjs`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


Playwright MCP server with the idle HTTP proxy used by Paperclip.

- Build context: this directory only.
- Image: `local/playwright-mcp:0.0.83`.
- Ports: `8932` and `8761`; both expose `/mcp`.
- Data: stateless; browser profiles are ephemeral.
- The proxy starts the MCP backend on demand and stops it after
  `IDLE_SECONDS` without traffic.

```bash
docker build -t local/playwright-mcp:0.0.83 .
docker compose up -d
timeout 2 bash -c '</dev/tcp/127.0.0.1/8932'
```

The image starts from the slim official Node image and installs the Chromium
revision pinned by the lockfile together with its system dependencies.

## Backend lifecycle contract

The proxy owns the MCP backend process and may stop it only when nothing is
using it. A client session holds real browser state, so:

- the idle watcher stops the backend only when `inFlight == 0` **and**
  `openStreams == 0` (no request being proxied, no client-held SSE channel);
- the proxy imposes **no timeout of its own on a `GET`/`DELETE` stream**. A
  client-held SSE channel may legitimately carry no bytes for minutes (the
  server simply has no event to send), so only `POST` is bounded, by
  `REQUEST_TIMEOUT_MS` (default `120000`, env-overridable for tests). A
  stream that was cut by the proxy used to drop `openStreams` to 0, which then
  let the idle watcher stop a backend whose browser context was still in use;
- the shared backend session is published only after the backend accepted
  `notifications/initialized`; a delayed or rejected acceptance is retried a
  bounded number of times and never serves a session-less request early (MCP
  2025-06-18 lifecycle);
- a failed proxy request is returned to that one client and never tears the
  backend down — a single dropped socket must not reset every other client's
  browser context to `about:blank`;
- `/healthz` reports `backend`, `idleSeconds`, `inFlight` and `openStreams`
  for live diagnostics.

If the backend process itself exits, `backend` is cleared and the next request
spawns a fresh one; that is the only path that discards sessions.

`BACKEND_ENTRY` (default `/app/cli.js`) exists so the lifecycle regression
suite can drive a stub backend. Do not change it in production.

The Coolify Compose template sets `init: true`. Keep this enabled so Docker's
init process reaps orphaned Chromium descendants when the idle proxy stops the
backend. After an authorized live apply, verify the exact image and
`HostConfig.Init=true`, then run three sequential browser cycles: launch and
navigate a harmless page, close it, wait past `IDLE_SECONDS` with no MCP
traffic, and confirm the next launch succeeds. After every idle stop, record
`pids.current` and zombie count; require zero zombies, no cumulative pids
growth, and values safely below `pids_limit`. Reverting to the retained
pre-change Compose/image is the rollback, but restores the zombie-leak risk.

```bash
npm test           # lifecycle regression suite (stub backend, no Chromium)
```


## Concurrent clients

The backend runs with `--isolated`: one Chromium process serves every HTTP
client, and each independently initialized MCP session gets its own in-memory
browser context. The proxy's shared session for session-less callers remains
one context, so those callers keep sharing it as intended. This is the
upstream-supported way to run several clients in parallel: without it every
client launches its own persistent-profile browser at the same user-data
directory and the second one fails with `Browser is already in use for …,
use --isolated to run multiple instances of the same browser`.

Tradeoff: the profile lives in memory, so cookies and storage do not survive a
backend restart or an idle stop. That matches this service's stateless
contract; use `--storage-state` if a persisted login is ever required.

## HTTP MCP authentication (candidate hardening, 2026-11-28)

The existing idle proxy previously accepted unauthenticated `POST /mcp`:
a live internal-network canary returned HTTP 200 with 25 browser tools.
The owned proxy now requires a strong (32+ byte) `MCP_AUTH_TOKEN` before
ANY MCP POST/GET/DELETE may start or reach the browser backend. Missing,
invalid or empty credentials return HTTP 401, and `GET /healthz`
returns HTTP 503 if no strong token is provisioned. The Dockerfile
and Compose healthchecks use this readiness endpoint rather than merely
checking that a TCP port is listening.

Before promoting this image, provision a scoped `PLAYWRIGHT_MCP_TOKEN`
as a Coolify secret for the Playwright MCP service, configure each intended
authorized MCP client to send `Authorization: Bearer <secret>` over its
approved secure route, and run positive/negative live MCP tests.
Do not move the production service to this image until existing client
connections and rollback have been verified. No secret value is stored in Git.

This change is limited to the existing owned idle proxy; it does not modify
the upstream Playwright MCP package or Multica source.
