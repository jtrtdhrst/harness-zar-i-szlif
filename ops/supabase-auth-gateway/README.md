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
