# Mantic MCP (Mautic 7)

MCP server for Mautic 7 marketing automation: campaigns, contacts, segments, emails, forms, projects and related tools over Mautic v1 and v2 APIs.

Two images share one source tree:

| Image | Dockerfile | Transport | Purpose |
|---|---|---|---|
| `mantic-mcp` | `Dockerfile` | MCP stdio | CLI and agent clients |
| `mantic-mcp-http` | `Dockerfile.http` | MCP Streamable HTTP | Remote MCP clients on port 8090 |

The HTTP image is self-contained: it builds the studio server and the bridge in one image.

## Build

```bash
docker build -t mantic-mcp:local .
docker build -f Dockerfile.http -t mantic-mcp-http:local .
```

## Run

```bash
docker run --rm -i --env-file .env mantic-mcp:local
docker run --rm -p 8090:8090 --env-file .env mantic-mcp-http:local
curl -s http://127.0.0.1:8090/health
```

## Environment

See `.env.example`. `MAUTIC_BASE_URL`, `MAUTIC_CLIENT_ID`, `MAUTIC_CLIENT_SECRET` and `MAUTIC_TOKEN_ENDPOINT` are required; the process exits when any is missing.

`MAUTIC_REFRESH_TOKEN` is optional. The v1 API accepts `client_credentials` tokens, but on Mautic 7.2.x the v2 API answers `401 Invalid credentials` to them (upstream `mautic/mautic#17611`). API v2 needs a user-bound OAuth token from the `authorization_code` grant for a Mautic user with project permissions. Without it the v2 tools fail closed with that prerequisite instead of returning fabricated projects.

## Scoped HTTP endpoints

The HTTP bridge exposes `/mcp/mautic-read` for contact, segment and identity reads, and `/mcp/mautic-edit` for those reads plus contact writes, tag operations and contact point additions. Both endpoints accept the single shared inbound bearer configured with `MAUTIC_MCP_TOKEN`; the shared key is not itself a read/write isolation boundary. Each endpoint enforces its server-side tool and argument allowlist before any upstream call. The shared key is rejected on `/mcp`, and `BRIDGE_TOKEN` and `PRODUCT_HOST_TOKEN` are rejected on the scoped Mautic endpoints. Assign each Multica binding natively to the intended endpoint; do not add agent-side routing or per-agent MCP copies.

The read endpoint allows only `get_contact`, `search_contacts`, `get_instance_identity` and `list_segments`. The edit endpoint allows those read tools plus `create_contact`, `update_contact`, `list_tags`, `create_tag`, `add_contact_tags` and `add_contact_points`. The existing `create_contact` and `update_contact` argument allowlists are unchanged. Ambiguous provider writes (contact writes, tag changes and point additions) are not retried automatically; verify provider state before retrying.

Missing `MAUTIC_MCP_TOKEN` denies both Mautic endpoints. Configured bearer bindings must be unique across `BRIDGE_TOKEN`, `PRODUCT_HOST_TOKEN` and `MAUTIC_MCP_TOKEN`, and duplicate values prevent startup. Supply `MAUTIC_MCP_TOKEN` through the service secret configuration. Never reuse the general bridge or Product Host token.

The bridge integration suite needs the pinned service dependencies installed with `npm ci --ignore-scripts --no-audit --no-fund` in this directory.
