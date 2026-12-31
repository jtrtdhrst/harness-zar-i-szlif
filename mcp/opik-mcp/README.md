# opik-mcp

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `egasedqaofxnzcqppuxi805h`; katalog `mcp/opik-mcp/` obejmuje **backend MCP**, `access-guard/` oraz `proxy/`. Dockerfile backendu: `backend/Dockerfile`; kontrola JWT: `access-guard/Dockerfile`, implementacja: `access-guard/guard.py`, `proxy/mcp-proxy.conf`.
> Backend odtworzono w `backend/` z lokalnego obrazu używanego na produkcji; sam fakt istnienia źródła w Git nie dowodzi, że bieżący kontener jest z tego SHA. Aktualne produkcyjne obrazy należy odczytać i porównać osobno.


To folder **serwera MCP przyjmującego żądania Opik**. Nie jest tym samym co `workers/opik-run-enricher/`: historyczny worker wzbogacał zakończone ślady Opik o bezpieczne statystyki i nie wystawiał narzędzi MCP; jego źródło zostało usunięte i nie jest bieżącym komponentem. `ops/` przechowuje z kolei mapy infrastruktury, a nie kod Opik. Runtime data volumes are owned by the Coolify project; only `volumes/` markers are committed.

- Project metadata: `project.yml`
- Source roots and production image inventory: see `ops/service-build-roots.json`, `ops/mcp-images/catalog.json` and `docs/REPOSITORY-ARCHITECTURE.md` (from repository root)
- No secrets or runtime data in Git.

## Cloudflare Access + origin JWT (production 2026-11-05)

The deployment is **Cloudflare Access Managed OAuth → Cloudflare Tunnel → Coolify Caddy → private Nginx proxy → Opik MCP**. The Caddy upstream is `proxy-egasedqaofxnzcqppuxi805h:8080` on the `coolify` network, not the host-published port. The host publishes port 18082 on `127.0.0.1` only. Coolify service UUID: `egasedqaofxnzcqppuxi805h`.

An Access application on `mcp-opik.kompaszbiorek.pl` is enabled with dynamic OAuth registration limited to ChatGPT callback URLs and a pre-approved human identity policy (NOT bypass everyone). Access issues opaque OAuth tokens to the client and injects a signed JWT at the origin as `Cf-Access-Jwt-Assertion`. Nginx `auth_request` calls `access-guard` to check that JWT against the Cloudflare JWKS, issuer and exact application audience. The origin does **not** rely only on Cloudflare edge routing. The guard is non-root and fail-closed; absent/expired/wrongly signed/wrong issuer/wrong audience tokens are denied. Nginx strips JWT, Access user-email and Cookie headers before forwarding to Opik. The existing dummy backend bearer remains internal only.

Versioned source: `access-guard/guard.py`, `access-guard/Dockerfile`, `access-guard/test_guard.py`, `proxy/mcp-proxy.conf`. Actual production guard image digest at deployment: `sha256:475ab2e3ed35966dcc86a55920f79edf65cf3c7f2882522ce3cf82cf15d71fd6`. **This is an image built locally and referenced from Coolify, not proof of Git-backed automatic deployment.** Production Nginx source was mounted from `/home/opencode/projects/opik/mcp-proxy.conf`. Its reviewed SHA256 after header scrubbing: `2292a15220f1dcc72b89f2f10cac73b151a9ae658b08ba027896d22a6e23e323`. Do not print credentials from runtime Compose.

Run regressions with:
```bash
python -m pip install PyJWT==2.10.1 cryptography==46.0.5
python -m unittest discover -s mcp/opik-mcp/access-guard -p test_guard.py -v
docker build -t local/opik-access-guard:test mcp/opik-mcp/access-guard
```

### Production verification

- Unauthenticated public HTTPS MCP: 401 with a Bearer/OAuth challenge.
- Unauthenticated local Nginx proxy, direct Caddy route, forged JWT: 403.
- Docker `access-guard` and Nginx proxy: running/healthy; nginx config validation and reload PASS.
- Historical evidence from the removed `opik-run-enricher` described Opik and Hindsight reads without external MCP OAuth; it does not establish a current worker or live consumer.
- Known genuine Paperclip issue run `20269f6a-ec02-426c-9921-c9afac2f8adb` resolves to an Opik trace with LLM/tool spans, `paperclip.run.audit_summary` and `hindsight.bank.stats_snapshot`. The latter is a bank diagnostic, **not proof of native Hindsight use in that run**.
- **Outstanding mandatory positive gate:** reconnect the existing ChatGPT Opik plugin via the Access OAuth flow, then verify authorized MCP `tools/list` and `tools/call`. A failed tool after Access hardening is not a reason to reopen anonymous access.
- Stock Opik MCP queries indexed Opik content; it is not a direct authorized PC/VAI/Ubuntu/Coolify administrative client. Future data enrichment must use least-privilege named adapters and sanitization. Do not claim full cross-system E2E without those readbacks.

### Rollback and change control

Preserve root-only backup of the live Nginx config; validate candidate with `nginx -t` and reload, restoring backup on failure. Roll back deployment only to an already verified image by digest. **Never** roll back to public bypass authentication to fix OAuth reconnect. Release/promote through the per-service approved lane with independent reviewer; merging this source alone must not be treated as deployment.

## Native Git-backed Compose source (ZARI-576)

The owner authorized migrating Coolify service `egasedqaofxnzcqppuxi805h` to
native Git-backed Compose on `jtrtdhrst/harness-zar-i-szlif@main` (2026-12-17).
`compose.native.yml` is that source. It deploys nothing and clears no HOLD: the
held image-based definition in `compose.candidate.yml` and the running service
remain the rollback identity until an authorized cutover.

- **All required owned components, built from Git:** `opik-mcp-candidate`
  (`backend/Dockerfile`), `access-guard-candidate` (`access-guard/Dockerfile`)
  and `proxy-candidate` (`proxy/Dockerfile`). The legacy unconfigured duplicate
  backend `mcp` is not reproduced: it has no documented consumer and would be a
  second backend reachable without the Access/JWT boundary. Any real consumer
  must go through the guarded proxy.
- **Isolated candidate networking:** Docker Compose registers every service
  name as a network alias. The shared edge network is joined only under
  candidate-only names (`OPIK_MCP_PROXY_ALIAS`, default
  `opik-mcp-proxy-candidate`); the origin stack runs on its own private network
  (`OPIK_MCP_INTERNAL_NETWORK`). Production names are restored only through
  Coolify environment configuration at cutover - never by default.
- **Preserved Access boundary:** Cloudflare Access stays in front; the guard
  still validates the `Cf-Access-Jwt-Assertion` against the Cloudflare JWKS,
  exact issuer and audience (`CF_ACCESS_ISSUER` / `CF_ACCESS_AUD` are runtime
  references, never literals); the proxy keeps `auth_request`, the
  `172.19.0.0/16` + loopback allow-list with `deny all`, the internal-only
  verify location, the dummy internal bearer and the stripping of JWT, user
  email and Cookie headers. `proxy/mcp-proxy.candidate.conf` differs from the
  reviewed production `proxy/mcp-proxy.conf` only in the two in-stack upstream
  names (`opik-mcp-candidate`, `access-guard-candidate`), because the
  production names would collide on the shared network while the held service
  still runs.
- **Health checks:** the Python images (backend, guard) use Python
  (`urllib.request`), never `curl`/`wget`, which the slim images do not ship.
  The Nginx proxy probes its port with busybox `nc`.
- **Rollback:** the current Coolify service and its running image digests in
  `release-contract.json` stay untouched. Rollback restores the held image
  definition; never reopen anonymous access to fix OAuth.
- **Cutover gates:** one PR with independent security review, required CI and
  COO authorization. Live positive/negative auth, MCP read and rollback are
  verified on the candidate before production traffic moves; a green build or
  HTTP 200 is not acceptance.

Local regression (source-only; the Docker-backed proxy test needs a daemon):

```bash
python3 -m unittest discover -s mcp/opik-mcp/tests -p 'test_native_compose.py' -v
OPIK_MCP_DOCKER_TESTS=1 python3 -m unittest discover -s mcp/opik-mcp/tests -p 'test_native_compose.py' -v
python3 mcp/opik-mcp/tests/smoke_mcp_http.py --base-url http://127.0.0.1:8080
```
