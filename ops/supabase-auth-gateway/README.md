# Supabase Auth / Envoy OAuth configuration

Source-managed contract for the shared Supabase deployment
(Coolify service `r2gnunvpkqwmuew1tupbf7lx`: GoTrue v2.189.0, Envoy v1.39.0,
PostgREST v14.12). It carries the owner-approved Auth and gateway settings for
ZARI-649's AI-client OAuth discovery and the smallest reversible way to apply
them. It is a one-shot operational config, like `ops/caddy/`, not an MCP
server.

Owner-approved values (2026-12-21): `SITE_URL=https://panel.zariszlif.pl`,
issuer `https://supabase-staging.51.89.174.58.sslip.io/auth/v1`, OAuth enabled
with `/oauth/consent/`, only the required gateway routes, no key rotation and
no dynamic registration.

## Artifacts

| File | Purpose |
| --- | --- |
| `auth.env` | Exact effective environment of the Auth container after the change. `API_EXTERNAL_URL` is preserved unchanged. |
| `compose-auth.yaml` | Keys to merge into the `auth` service `environment:` of `docker_compose_raw`. Replaces the `GOTRUE_JWT_ISSUER: ${API_EXTERNAL_URL}` mapping; keeps the `GOTRUE_SITE_URL: ${SITE_URL}` mapping. |
| `envoy-routes.yaml` | Route fragment inserted before the broad `/auth/v1/` route, plus the exact CORS policy for that route. |
| `fixtures/` | Disposable Docker fixture (pinned images, no volumes). |
| `test_supabase_auth_gateway.py` | Static contracts (always run) and the end-to-end fixture (opt-in). |

The matching non-secret Coolify service variables must hold the values from
`auth.env`, plus `SITE_URL=https://panel.zariszlif.pl`.

## Verified defect

The Envoy route table has a path-inserted discovery prefix without a rewrite,
so `GET /.well-known/oauth-authorization-server/auth/v1` returns 404, while the
metadata that AI clients fetch is advertised under that path. GoTrue also has
OAuth disabled and derives its issuer from `API_EXTERNAL_URL` (HTTP origin).

## Verified behavior (installed versions, disposable fixture)

`ZARI667_DOCKER_FIXTURE=1 python3 -m unittest discover -s ops/supabase-auth-gateway -p 'test_*.py' -v`

- Discovery: `/.well-known/oauth-authorization-server/auth/v1` and
  `/.well-known/openid-configuration/auth/v1` return 200 with `issuer` exactly
  the approved URL and endpoints `issuer + /oauth/authorize|/oauth/token|/oauth/userinfo`
  and `issuer + /.well-known/jwks.json`; no `registration_endpoint`. The same
  path on the modeled live route table returns 404.
- Authorize redirects to `https://panel.zariszlif.pl/oauth/consent/?authorization_id=...`.
- Consent: `GET /oauth/authorizations/{id}` and `POST .../consent` work with a
  user JWT and `Origin: https://panel.zariszlif.pl`; denied without a JWT,
  with an invalid JWT, and with a foreign origin (400).
- PKCE: code exchange succeeds with the S256 verifier; a wrong verifier, a
  code presented by another client and a `resource` not requested at
  authorize time are all rejected with `invalid_grant`.
- Consent deny returns `error=access_denied`; userinfo works with the OAuth
  access token and is denied without one.
- Existing behavior: signup/password login/refresh return tokens with the
  exact issuer, `aud=authenticated`, `role=authenticated`; PostgREST accepts
  the Auth token (RLS-granted read 200, anonymous and unauthenticated denied,
  policy-denied insert 403); `/auth/v1/health` and
  `/auth/v1/.well-known/openid-configuration` stay 200; dynamic registration
  stays closed; `/auth/v1/oauth/authorizations/*` stays behind user auth.
- CORS: with the committed policy the panel-origin preflight is answered with
  `access-control-allow-origin: https://panel.zariszlif.pl` and
  `allow-credentials: true`; without it the browser sees `*`.
- Rollback: re-creating Auth with the previous env (no OAuth settings, issuer
  from the HTTP origin) makes `/oauth/authorize` 404 again while
  signup/login keep working.

## Google sign-in (prepared, not applied)

Source contract: `google-provider.yaml`. Target and versions are the same as
above: Coolify service `r2gnunvpkqwmuew1tupbf7lx`, GoTrue v2.189.0, Envoy
v1.39.0. Nothing here is activated: the `supabase` release lane is on HOLD and
this needs the same independent CHO review and COO approval of the exact HEAD.

Non-secret mapping (`auth_env` in `google-provider.yaml`):

| Key | Value |
| --- | --- |
| `GOTRUE_EXTERNAL_GOOGLE_ENABLED` | `true` |
| `GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID` | `${GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID}` (Coolify variable) |
| `GOTRUE_EXTERNAL_GOOGLE_SECRET` | `${GOTRUE_EXTERNAL_GOOGLE_SECRET}` (Coolify **secret** variable) |
| `GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI` | `https://panel.zariszlif.pl/auth/v1/callback` |

The callback is on the Product panel host (owner decision 2026-12-23): the
Product Worker proxies that exact route to the existing Supabase GoTrue
callback `https://supabase-staging.51.89.174.58.sslip.io/auth/v1/callback`,
preserving the OAuth query and response and never logging code/state values.
The separate Product issue implements the proxy. The URI is set explicitly
because `API_EXTERNAL_URL` stays the existing HTTP origin (preserved for email
links and existing provider callbacks) and Google rejects a non-localhost HTTP
redirect URI. `GOTRUE_EXTERNAL_GOOGLE_URL` is not set: GoTrue v2.189.0 ignores
it for Google and always uses `accounts.google.com`.

Owner action for the Google client (this role cannot read it): in the owner's
Google Cloud Console, create or verify a Web application OAuth client, add the
exact panel redirect URI above (no wildcard, no other URI), and place the
client id and secret only in the Coolify service variables named above,
marking the secret as a secret. Never put them in this repository, an issue, a
log or a fixture. Whether a Google client already exists is NOT_VERIFIED.

Product return URLs after the callback are `https://panel.zariszlif.pl` and
`https://panel.zariszlif.pl/oauth/consent/`. GoTrue accepts any URL on the
`SITE_URL` host, so no `GOTRUE_URI_ALLOW_LIST` entry is needed for them.

Gateway condition: the public redirect lands on the Product panel, so the
panel `/auth/v1/callback` proxy is Product scope (ZARI-736) and must forward
to the Supabase callback preserving path, query and response without logging
sensitive values. Verify it with the same synthetic error query on both sides
(for example `?error=access_denied&state=probe`): the panel response must match
the Supabase GoTrue response and the query must not appear in logs. On the
Supabase side, `curl -si
https://supabase-staging.51.89.174.58.sslip.io/auth/v1/callback` must reach
GoTrue (its own 400 for a missing state), not the gateway's 401. If the broad
`/auth/v1/` route enforces the API key and the proxy cannot present it, add
the exact open route in `envoy_callback_route`; if the path is already open,
do not add it.

Preserved unchanged: `SITE_URL`, `GOTRUE_JWT_ISSUER`, `API_EXTERNAL_URL`, the
JWT secret, the Envoy OAuth routes and CORS policy, and PostgREST. Existing
password login, refresh and PostgREST token acceptance are covered by the
fixture tests.

Tests: the static Google contract runs in the same command as the rest of the
suite and checks the exact panel callback, the Supabase upstream, symbolic
secrets and the conditional route. The opt-in Docker fixture additionally
enables Google from this mapping, checks `GET /auth/v1/settings` reports
`external.google: true`, disables it again and checks `false` while password
login keeps working.

Rollback: remove the four Google keys, recreate only Auth
(`docker compose up -d --no-deps --force-recreate auth`), and confirm
`external.google` is `false` and password login works. Existing Google
identities stay in `auth.identities`; revoke the Google client separately if
the owner wants. No signing key is rotated and no OAuth data is deleted.

For the separate AI-client MCP OAuth path (issuer, consent, client
registration, resource binding, rollback) see `MCP-OAUTH.md`. It stays
conditional on owner authorization and the shared-Auth HOLD.

## Apply (COO / protected release only)

This repository's `supabase` release lane is on HOLD (`promotion_state:
hold`); nothing here is applied by the writer. The release needs independent
CHO review, required CI and COO approval of the exact HEAD.

1. Read back the current state and take an auth backup (COO scope):
   - non-secret Auth settings only, from the container environment:
     `docker inspect <auth-container> --format '{{json .Config.Env}}' \
       | jq -r '.[] | select(test("^(SITE_URL|(GOTRUE_)?API_EXTERNAL_URL|GOTRUE_SITE_URL|GOTRUE_JWT_ISSUER|GOTRUE_OAUTH_SERVER_(ENABLED|AUTHORIZATION_PATH|ALLOW_DYNAMIC_REGISTRATION))="))'`
     Never print the rest of the environment.
   - `sha256sum /data/coolify/mission/supabase-staging-config-restore-20261028T2125Z/envoy/lds.template.yaml`
     (expected baseline `9d9a6d6ea0a372be99e165d995f012d383d5cc8473b92a06b7aa0bbd73566c3d`)
   - `pg_dump` of schema `auth` into restricted storage: an owner-only
     directory (`umask 077`) outside this repository, never echoed to the
     terminal, issue or logs. Verify the restore into a disposable database
     before relying on it. A backup is required before enabling.
2. In the Coolify service, set the non-secret variables: `SITE_URL`,
   `GOTRUE_JWT_ISSUER`, `GOTRUE_OAUTH_SERVER_ENABLED`,
   `GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH`,
   `GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION`, with the values from
   `auth.env`.
3. Edit `docker_compose_raw` per `compose-auth.yaml`: keep
   `GOTRUE_SITE_URL: ${SITE_URL}`, replace the issuer mapping, add the three
   OAuth mappings, leave `API_EXTERNAL_URL` (and everything else) untouched.
4. Edit the mounted `lds.template.yaml`: insert the `routes` block from
   `envoy-routes.yaml` at the top of the Supabase virtual host route list,
   before the broad `/auth/v1/` prefix route, substituting the existing
   GoTrue cluster name. Add the `cors_policy` as the broad route's
   `envoy.filters.http.cors` per-route config (or merge the exact origin into
   its existing policy). Do not add a route for `oauth/clients/register` or
   `oauth/authorizations`.
5. Restart only the affected components: the Auth container
   (`docker compose up -d --no-deps auth`, or Coolify's restart for that
   container) and the Envoy container (`envoy --mode validate` first, then
   restart or xDS reload). Do not restart Postgres, PostgREST, Storage or Meta.
6. Verify through the public host, without credentials:
   - `curl -s https://supabase-staging.51.89.174.58.sslip.io/.well-known/oauth-authorization-server/auth/v1 | jq .issuer`
   - `curl -si '.../auth/v1/oauth/authorize?client_id=...&redirect_uri=...&response_type=code&code_challenge=...&code_challenge_method=S256' | grep -i '^location'`
     (must point at the panel consent page only for a registered client)
   - `curl -s -o /dev/null -w '%{http_code}' .../auth/v1/oauth/authorizations/x` (401/403)
   - password login and refresh still work, PostgREST still accepts the token.
7. Coordinate the Product Host pin (`SUPABASE_JWT_ISSUER`) to the exact
   issuer, no trailing slash, in the same activation window (ZARI-649, other
   repository).

## Rollback

Restore the previous values and recreate only Auth (OAuth routes 404 again;
refresh tokens remain valid; access tokens issued with the new `iss` stay
valid until they expire, about one hour):

- previous env: no `GOTRUE_OAUTH_SERVER_*`, `GOTRUE_JWT_ISSUER` back to the
  `API_EXTERNAL_URL` value, `SITE_URL` back to the HTTP Supabase origin;
- remove the route fragment and the CORS change from `lds.template.yaml`,
  validate and restart Envoy;
- Product Host pin back to the previous value;
- keep the OAuth tables and issued grants: do not delete
  `auth.oauth_clients` / `oauth_consents` / `oauth_authorizations` rows as
  part of rollback. Revocation is a separate owner-authorized action if it
  is ever needed. No signing key is rotated.

## Not verified here / limits

- The live Envoy route table and the mounted `lds.template.yaml` are not
  readable by the writer role: the fragment must be merged by the operator
  against the actual file (the issue records its SHA256).
- The existing CORS policy on the live broad route, the API-key enforcement
  primitive, existing OAuth client rows, asymmetric key state and the live
  Auth container env beyond the owner readback are unknown to this role.
- The Product Host issuer pin lives in `jtrtdhrst/zar-i-szlif` and is
  coordinated through ZARI-649.
- No live activation or client registration is part of this change.
