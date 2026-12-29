# Mantic MCP (Mautic 7)

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `bioufw4uxwuhmr51ueyahf0u`; katalog `mcp/mantic-mcp/`; Dockerfile `mcp/mantic-mcp/Dockerfile.http`; implementacja: `bridge.mjs, src/`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


MCP server for Mautic 7 marketing automation (Columba Edition): campaigns, contacts,
segments, emails, forms, projects and business tools over Mautic v1 (FOSRestBundle)
and v2 (API Platform) endpoints.

Two images, one source tree:

| Image | Dockerfile | Transport | Purpose |
|---|---|---|---|
| `mantic-mcp` | `Dockerfile` | MCP stdio | CLI / agent clients (`docker run --rm -i`) |
| `mantic-mcp-http` | `Dockerfile.http` | MCP Streamable HTTP | Paperclip "connect with a link", remote clients (port `8090`) |

The HTTP image is self-contained (it builds the stdio server and the bridge in one
image) so each service can be built independently by Coolify.

## Build

```bash
docker build -t mantic-mcp:local .            # stdio
docker build -f Dockerfile.http -t mantic-mcp-http:local .
```

## Run

```bash
# stdio
docker run --rm -i --env-file .env mantic-mcp:local

# HTTP bridge (BRIDGE_TOKEN is required; the bridge refuses to start without it)
docker run --rm -p 8090:8090 --env-file .env mantic-mcp-http:local
curl -s http://127.0.0.1:8090/health   # public health probe
curl -s -X POST http://127.0.0.1:8090/mcp \
  -H "Authorization: Bearer $BRIDGE_TOKEN" -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

## Env

See `.env.example`. `MAUTIC_BASE_URL`, `MAUTIC_CLIENT_ID`, `MAUTIC_CLIENT_SECRET`,
`MAUTIC_TOKEN_ENDPOINT` are all required; the process exits immediately when any is
missing.

`MAUTIC_REFRESH_TOKEN` is optional. The v1 API accepts `client_credentials` tokens,
but on Mautic 7.2.x the v2 API (API Platform, used by the project tools) answers
`401 Invalid credentials` to them (upstream mautic/mautic#17611). API v2 needs a
user-bound OAuth token from the `authorization_code` grant for a Mautic user with
project permissions: set `MAUTIC_REFRESH_TOKEN` from that flow. Without it the v2
tools fail closed with that prerequisite instead of returning fabricated projects.

## Scoped HTTP endpoints

The HTTP bridge exposes `/mcp/mautic-read` for contact reads and
`/mcp/mautic-edit` for contact reads, creation and updates. Each endpoint
requires its own bearer binding. A binding cannot be used on another endpoint
or on the general `/mcp` route. Tool and argument allowlists are enforced
before an upstream call. The existing Product Host binding remains on `/mcp`.

The service owner supplies distinct `MAUTIC_READ_TOKEN` and
`MAUTIC_EDIT_TOKEN` values through the service's secret configuration. Missing
bindings deny access and duplicate bindings prevent startup. Configure only
the matching endpoint in each Multica MCP binding. Keep the general
`BRIDGE_TOKEN` restricted to trusted operators. Verify allowed reads and
denied writes before enabling an agent binding, and verify an authorized write
in a controlled test environment before release.

The bridge integration suite needs the pinned service dependencies installed
with `npm ci --ignore-scripts --no-audit --no-fund` in this directory.

## Provenance

Source of the running container (`mantic-mcp:latest` / `mantic-mcp-http:latest` on the
production host). Upstream inspiration: `Cbrown35/mantic-MCP`. The copy in this folder
is the deployed source of truth — upstream changes are applied here first.

## Worker (Cloudflare)

`worker/` = ten sam MCP jako Cloudflare Worker (`mantic-mcp.zariszlif.pl`):

- protokół MCP (JSON-RPC) obsłużony **ręcznie** — bez `@modelcontextprotocol/sdk`
  i bez `axios` (klient Mautic na `fetch`, `worker/src/mautic-client.ts`);
- bundle **68 KiB** (gzip 10 KiB) zamiast 1245 KiB z SDK + axios;
- narzędzia te same co w stdio (`src/tools/**`), błędy MCP przez `src/errors.ts`
  (bez zoda w bundlu) — serwer stdio tłumaczy je na SDK-owy `McpError`;
- deploy: `.github/workflows/mcp-workers.yml` (push do repo = build + `wrangler deploy`).

Konfiguracja Workera: `MAUTIC_BASE_URL`, `MAUTIC_TOKEN_ENDPOINT` (vars) +
`MAUTIC_CLIENT_ID`, `MAUTIC_CLIENT_SECRET`, `MCP_AUTH_TOKEN` (sekrety).
