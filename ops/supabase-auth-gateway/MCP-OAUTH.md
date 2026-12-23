# MCP OAuth path (conditional, not activated)

Precise plan for the AI-client OAuth path through the shared Supabase Auth
(GoTrue v2.189.0) and the MCP resource. It is **conditional**: nothing here is
authorized or active. The `supabase` release lane is on HOLD, ZARI-649 was
cancelled by the owner with its HOLD preserved, and every step below needs
explicit owner authorization plus the native CHO review and COO release.

Verified basis: GoTrue v2.189.0 source (`conf/configuration.go`,
`api/external.go`, `api/oauthserver/`, `utilities/request.go`) and the
read-only preparation recorded on ZARI-649. Live state beyond the owner
readback is NOT_VERIFIED by the writer role.

## Issuer

`https://supabase-staging.51.89.174.58.sslip.io/auth/v1` (no trailing slash).

These three values must be byte-identical before activation:

| Owner | Value |
| --- | --- |
| GoTrue | `GOTRUE_JWT_ISSUER` |
| MCP protected-resource metadata | `authorization_servers` entry |
| Product Host | `SUPABASE_JWT_ISSUER` pin |

GoTrue builds the discovery `issuer` and every endpoint URL from
`GOTRUE_JWT_ISSUER`, not from `API_EXTERNAL_URL`.

## Consent page

- `GOTRUE_SITE_URL=https://panel.zariszlif.pl`
- `GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH=/oauth/consent/` (trailing slash
  avoids a redirect)
- `GOTRUE_OAUTH_SERVER_ENABLED=true`
- Consent API: `GET /auth/v1/oauth/authorizations/{id}` and
  `POST /auth/v1/oauth/authorizations/{id}/consent` with a user JWT and
  `Origin: https://panel.zariszlif.pl`. Keep both behind the API key plus user
  JWT; only the metadata, authorize, token and userinfo paths are opened.
- The panel's `config.json` must carry the Supabase URL and publishable key
  (currently empty live; Product-owned change).

## Client registration

- `GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION=false` is the default and
  owner-approved value. Use it only with a pre-registered client whose exact
  redirect URIs are known.
- A pre-registered client must be public (`token_endpoint_auth_method=none`),
  use PKCE S256, and list the exact redirect URIs (GoTrue matches them
  exactly; HTTP is allowed only for loopback). Add the client id to the
  Product Host `MCP_OAUTH_CLIENT_IDS` allow-list.
- Native MCP clients use an ephemeral loopback callback, so either dynamic
  registration or per-client manual registration with the exact URI is
  required. Enabling dynamic registration is a separate owner decision.
- Do not request `openid` unless asymmetric signing is configured
  (ZARI-659); with symmetric-only keys the ID token step fails.

## Resource binding

- The OAuth access token audience stays the normal Supabase audience
  (`authenticated`). GoTrue v2.189.0 stores and matches the `resource`
  parameter at token exchange but does not derive the token `aud` from it.
- The Product Host requires the MCP resource in `aud`
  (`MCP_RESOURCE_AUDIENCE`, default `https://mcp.zariszlif.pl/mcp`). That
  needs the custom access-token hook (ZARI-652) or another approved
  mechanism; the hook affects all token issuance and needs its own owner
  authorization.
- Do not advertise `openid` in the protected-resource metadata while keys are
  symmetric-only.

## Gateway routes

Same Supabase public host and Envoy route table as
`envoy-routes.yaml`; the first two rows are RFC 8414 discovery.

| Public path | API key | Upstream |
| --- | --- | --- |
| `GET /.well-known/oauth-authorization-server/auth/v1` | none | `/.well-known/oauth-authorization-server` |
| `GET /.well-known/openid-configuration/auth/v1` | none | `/.well-known/openid-configuration` |
| `GET /auth/v1/oauth/authorize` | none | `/oauth/authorize` |
| `POST /auth/v1/oauth/token` | none | `/oauth/token` |
| `GET /auth/v1/oauth/userinfo` | none (bearer) | `/oauth/userinfo` |
| `GET/POST /auth/v1/oauth/authorizations/{id}[/consent]` | key + user JWT | unchanged |

No route for `/auth/v1/oauth/clients/register` while dynamic registration is
disabled. The CORS policy must allow `Origin: https://panel.zariszlif.pl`.
If Google sign-in is enabled too, Google redirects to
`https://panel.zariszlif.pl/auth/v1/callback`; the Product Worker proxies that
exact route to the Supabase `/auth/v1/callback`, which must reach GoTrue (see
`google-provider.yaml`).

## Rollback

1. Restore the previous Auth env (no `GOTRUE_OAUTH_SERVER_*`; `SITE_URL` and
   `GOTRUE_JWT_ISSUER` back to their previous values) and recreate only Auth.
   OAuth routes return 404 again; password login and refresh keep working.
2. Remove the route fragment and the CORS change from `lds.template.yaml`,
   validate, then restart or xDS-reload only Envoy.
3. Revert the Product Host `SUPABASE_JWT_ISSUER` pin and client allow-list.
4. Keep the OAuth tables and issued grants; do not delete
   `auth.oauth_clients` / `oauth_consents` / `oauth_authorizations` rows as
   part of rollback. Revocation is a separate owner-authorized action.
5. No signing key is rotated. Refresh tokens remain valid; access tokens
   issued with the new `iss` stay valid until they expire (about one hour).

## Owner inputs still missing

1. Owner authorization for the Auth env change and the Auth restart.
2. Owner decision on dynamic registration or the exact pre-registered client
   redirect URIs.
3. Owner authorization for the custom access-token hook / audience change.
4. Panel Supabase URL and publishable key, plus its redeploy.
5. Lifting the shared-Auth HOLD in the native release workflow.

No live activation, client registration, secret read or shared Auth change is
part of this document.
