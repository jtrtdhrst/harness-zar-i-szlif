# Hermes MCP broker

Source for the existing private-network MCP broker of the Hermes Lab container:
Coolify service `hermes-openpost-mcp-proxy`,
UUID `coptyslkstj2g2s9rttshkoi`. This is the existing broker, not a second
proxy, and this directory is its canonical source after the migration.

## Source migration status

- The credential-free runtime snapshot attached to ZARI-593 was verified on
  2026-12-19: its trailing-newline bytes hash to
  `d4b6930aa716d3d945b310fbf2fa284f98743cd6486211d2527517ea75d5f82a`.
  That snapshot is deliberately **not** stored here: it contains private
  topology, mount paths and upstream addresses. Re-verify the hash before
  release.
- Runtime-specific peer addresses, token-file mount paths and upstream URLs
  are deployment inputs read from the environment. The public source contains
  no private address, path or credential.
- Tool allowlists and the read-only instructions stay in reviewed source, so a
  runtime environment cannot widen them.
- The existing Coolify service, its volumes, private network, GitHub routes,
  token handling, health endpoint and rollback identity remain owned by the
  deployment. This source tree does not authorize a deployment.

## Routes and fixed policy

| Route | Upstream | Peer allowlist | Tools |
| --- | --- | --- | --- |
| `/github/mcp` | `BROKER_GITHUB_UPSTREAM_URL` | `BROKER_GITHUB_PEERS` | GitHub MCP proxy, token from `BROKER_GITHUB_TOKEN_FILE` |
| `/github-av/mcp` | `BROKER_GITHUB_UPSTREAM_URL` | `BROKER_GITHUB_AV_PEERS` | GitHub MCP proxy, token from `BROKER_GITHUB_AV_TOKEN_FILE` |
| `/openshorts/mcp` | `BROKER_OPENSHORTS_UPSTREAM_URL` | `BROKER_OPENSHORTS_PEERS` | `get_job_status`, `list_clips`, `get_quota` |
| `/openpost/mcp/code` | `BROKER_OPENPOST_UPSTREAM_URL` | `BROKER_OPENPOST_PEERS` | `search_operations`, `query_operation` |

The OpenShorts and OpenPost routes accept only `initialize`, `tools/list`,
`tools/call` and `ping`; `tools/call` is limited to the table above and
`tools/list` is filtered to the same allowlist. Any other tool, including a
mutation, is rejected with JSON-RPC `-32601` before upstream traffic.

## Deployment inputs

All values are set by the deployment. Empty or absent values fail closed.

| Variable | Required when | Meaning |
| --- | --- | --- |
| `PORT` | never (default `8080`) | Listen port. |
| `OPENPOST_MCP_TOKEN` | always | Existing OpenPost bearer credential, under its existing name. |
| `BROKER_GITHUB_UPSTREAM_URL` | any GitHub peer | GitHub MCP upstream URL. |
| `BROKER_GITHUB_TOKEN_FILE` | `BROKER_GITHUB_PEERS` | Read-only file with the regular GitHub role token. |
| `BROKER_GITHUB_AV_TOKEN_FILE` | `BROKER_GITHUB_AV_PEERS` | Read-only file with the GitHub AV role token. |
| `BROKER_GITHUB_PEERS` | optional | Comma-separated peer IPs allowed on `/github/mcp`. |
| `BROKER_GITHUB_AV_PEERS` | optional | Comma-separated peer IPs allowed on `/github-av/mcp`. |
| `BROKER_OPENSHORTS_UPSTREAM_URL` | any OpenShorts peer | OpenShorts MCP upstream URL. |
| `BROKER_OPENSHORTS_PEERS` | optional | Comma-separated peer IPs allowed on `/openshorts/mcp`. |
| `BROKER_OPENPOST_UPSTREAM_URL` | any OpenPost peer | OpenPost MCP upstream URL. |
| `BROKER_OPENPOST_PEERS` | optional | Comma-separated peer IPs allowed on `/openpost/mcp/code`. |

`BROKER_GITHUB_PEERS` and `BROKER_GITHUB_AV_PEERS` must be disjoint: one
container holds one GitHub identity, never both. The token files are read on
every request so native rotation keeps working; a missing, unreadable or
malformed file returns `503` without provider traffic.

## Authorization model

- Peer identity is the socket remote address only. `X-Forwarded-For` and
  similar headers are never trusted for authorization.
- Each route has its own allowlist. A peer authorized for one route has no
  implicit access to another.
- The minimal Hermes Lab fix is expressed by listing its address in
  `BROKER_GITHUB_AV_PEERS`, `BROKER_OPENSHORTS_PEERS` and
  `BROKER_OPENPOST_PEERS`: GitHub AV access is preserved, OpenShorts and
  OpenPost become reachable read-only, and the regular GitHub route stays
  denied for that peer.
- The other existing peer keeps its previous access by being listed in
  `BROKER_GITHUB_PEERS`, `BROKER_OPENSHORTS_PEERS` and
  `BROKER_OPENPOST_PEERS` and staying absent from `BROKER_GITHUB_AV_PEERS`.
- Unknown peers are rejected with `403` before any upstream connection.

## Preserved behavior

- `GET /health` answers only from `127.0.0.1`, as before.
- Request bodies are capped at 1 MiB; larger bodies get `413`.
- JSON-RPC validation, `-32700` / `-32600` / `-32601` / `-32000` codes,
  notification `202`, `ping`, `405` with `Allow: POST`, upstream status/body
  forwarding and `502` on provider failure follow the existing runtime.
- GitHub proxying preserves method, body, `accept`, `content-type`,
  `mcp-protocol-version`, `mcp-session-id` and the upstream
  `mcp-session-id`/`content-type` response headers.
- `initialize` still replaces the upstream instructions with the route's
  read-only instructions.
- No request body, token or upstream address is logged.

## Tests

```sh
npm test
```

The suite covers the authorized Hermes peer on all three permitted routes
(including real `initialize`, `tools/list` and `tools/call` reads against mock
upstreams), the other peer's preserved GitHub/OpenShorts/OpenPost behavior and
AV denial, unknown peers, per-route allowlist independence, both GitHub token
files (valid, missing and malformed), mutations rejected before upstream,
malformed JSON and JSON-RPC, oversized bodies, notifications, `ping`, wrong
methods, query strings, loopback-only health, upstream HTTP errors, invalid
upstream JSON, a malformed `tools/list` reply and credential-free `502`s.

## Image

```sh
docker build -t hermes-mcp-broker .
```

The Dockerfile has a `verify` stage that runs the same suite, so a successful
image build is also a test run. The image contains no token, peer address,
mount path or upstream URL.

## Release boundary

Source-only change. Review, protected merge, immutable image publication,
deployment to the exact existing service, live positive/negative E2E and
rollback remain separate gates owned by the current HOLDs, CHO review, COO
release authorization and Production QA.


## Agent-facing GitHub bypass isolation

The `/github/mcp` and `/github-av/mcp` routes stay agent-facing. They preserve the upstream GitHub MCP catalog for normal protected merge calls, but remove the `use_repository_bypass` parameter from `github_merge_pull_request` in `tools/list` and reject any `tools/call` carrying that parameter (including `false`) with JSON-RPC `-32602` before upstream traffic. A malformed `tools/list` reply fails closed with `502` rather than leaking an unfiltered catalog. The trusted owner-facing GitHub Ops MCP keeps its direct bypass capability; no owner or BGH credential is added to this broker.
