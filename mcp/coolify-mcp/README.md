# coolify-mcp

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, katalog `mcp/coolify-mcp/`; Dockerfile `mcp/coolify-mcp/Dockerfile`; implementacja: `src/`.
> Od 2026-12-17 ruch produkcyjny obsługuje natywna aplikacja Git-backed `gmhjl0et6iq9jqcwyatpmbbb` budowana z `main` (ZARI-577); operator włącza auto-deploy po scaleniu kontraktu. Stara usługa obrazu `f7smgdueq8frlex9lfhp9iji` (`127.0.0.1:5000/harness-coolify-mcp@sha256:46c9b8d6…`) pozostaje wyłączonym rollbackiem z zachowanym wolumenem OAuth `/data`, a `coolify-mcp-ci.yml` publikuje obraz tylko na jawne `workflow_dispatch`. Kontrakt: `ops/release-lanes.json`.


Coolify project/service folder. Runtime data volumes are owned by this
project; only `volumes/` markers are committed.

- Project metadata: `project.yml`
- Runtime source/image: see `docs/COOLIFY-PROJECTS.md`
- No secrets or runtime data in Git.

**Odczyt produkcji 22.11.2026:** kontener healthy na `ghcr.io/jtrtdhrst/coolify-mcp@sha256:3680d1b58fbc6c5097ac3f525e9e1b0aaec390be0a05ab5580eba322f70d734d`, image source revision `b0bb233c2c6ca5c1a81c38d80aa75d3fd9f9c4b9`; obecny po merge folder `mcp/coolify-mcp/` pozostaje jeszcze niezweryfikowany jako osobny produkcyjny build. Wolumen `/data` zachowany i legacy OAuth file bind nie występuje. Nie utożsamiać obrazu z etykietą SHA z niezależnym E2E.

## Resource scope exclusion

A deployment that shares one Coolify instance across trust domains can hide
specific resources from every MCP tool without a second Coolify instance or a
front proxy. The filter is off unless `COOLIFY_SCOPE_EXCLUDE` is set:

```json
{"uuids":["project-uuid","service-uuid"],"names":["Lab Project","lab-service"],"path_ids":["services/53","applications/99"]}
```

- `uuids` and `names` remove matching resources from all JSON responses.
- Nested `project` / `environment` objects are matched by uuid or name.
- `path_ids` are exact consecutive path segments blocked before the request.
- A direct request containing an excluded uuid is answered as `404 Resource not found`.
- Empty or unset means no filtering; malformed JSON fails closed at client construction.

The harness production Coolify MCP uses this to hide the isolated `Hermes Lab`
project/service from Multica agents while keeping them visible to the operator.
