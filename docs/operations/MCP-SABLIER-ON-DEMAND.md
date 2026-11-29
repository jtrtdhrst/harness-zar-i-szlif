# Sablier on-demand lifecycle for Harness MCP services

**Status: NOT ROLLED OUT to the MCP fleet.** Last host inspection: **2026-11-29 (Europe/Warsaw)**. This is a source-controlled operational runbook and a set of negative/positive E2E observations, **not** evidence that all tools can be safely suspended. Do not promote this to VERIFIED_DONE without the per-service acceptance records below.

## Scope and invariants

- Canonical repository: `jtrtdhrst/harness-zar-i-szlif`. Use native Coolify Git-backed deployment, approved configuration and existing Sablier; do **not** introduce a second sleep controller, cron, watchdog or modify any application upstream source.
- The central agent runtime, Multica, message queues, database/storage dependencies, authentication gateways, reverse proxies, Sablier and its socket-proxy must stay reachable. Background workers and long-running jobs cannot be stopped solely on the basis of HTTP ingress inactivity.
- `sablier.enable=true` is an **active stop opt-in**. The observed instance runs with `--provider.auto-stop-externally-started=true`: marking an already-running MCP container without a verified wake route can stop it and permanently break direct Docker-network callers.
- Both the public and private/agent MCP endpoints must be traced. A public Caddy `forward_auth` route does not wake a service if an agent connects directly to `http://container:port` or through a different bridge/tunnel. Preserve OAuth/auth headers, SSE and MCP session semantics.
- No mass rollout until each service has its own verified wake path, authenticated functional test, a bounded inactivity policy and rollback evidence. Do not label a shared backend or datastore merely because an MCP uses it.

## Current observed state

| Area | Host evidence | Operational meaning |
| --- | --- | --- |
| Sablier | Container `sablier-ra0iy2xs7abgms1r0phx4iqg` healthy, pinned by digest, up 8 days | Provider exists; installation is not necessary |
| Docker socket proxy | `socket-proxy-ra0iy2xs7abgms1r0phx4iqg` healthy | Restrict Docker API permissions; never replace with an unrestricted socket |
| Session configuration | Default duration 30m, expiration sweep 30s, blocking timeout 45s; `auto-stop-externally-started=true` | Duration must be longer than the longest active call, including network jitter; asynchronous jobs need an independent liveness mechanism |
| Opt-in labels | Of 95 inventoried containers, only `comfyui-hdn0rl4wznbvaoizna61bbyy` was labeled `sablier.enable=true`, group `comfyui-on-demand` | No fleet-wide on-demand management |
| ComfyUI engine | Exited (137) at inspection | Do not interpret this as a successful graceful sleep without investigating exit/OOM; do not blindly wake under memory pressure |
| Existing Comfy wake gateway | Coolify service `vd8p9vvwbmlbf2drqtfmwczt`, image `caddy:2-alpine`; `forward_auth` to Sablier then proxy to ComfyUI | Route exists but application-level Comfy wake E2E was not proven |
| Main Caddy | `/data/caddy/Caddyfile` had Sablier `forward_auth` stanzas for Emailens, Plasmic, Mantic and retired Qdrant, but some upstream names were historical; these MCPs had no opt-in labels | Existing stanzas do **not** prove a working route or a safely deployable sleep policy |
| MCP images | Running MCP containers generally use 7–93 MiB of idle RAM; see current Docker metrics | Per-container savings may be small compared with cold-start failure risk |
| Main reverse proxy | `coolify-caddy` was `caddy:2-alpine`, without the Sablier Caddy plugin; separate existing routes use `forward_auth` | A native Caddy plugin is **not** already installed; do not assume proxy-wide interception |
| RepoWise | Harness index was stale against live HEAD at inspection; no indexed Sablier documentation found | Reindex and verify retrieval after this documentation reaches main |

The canonical MCP list is in [`mcp/README.md`](../../mcp/README.md): Comfy, Coolify, Emailens, GitHub, Hindsight, Mantic, Multica, Opik, Plasmic, Playwright, Supabase and Ubuntu; RepoWise is an additional MCP service with its own running endpoint. The retired Qdrant MCP must **not** be reactivated. Core Opik/Hindsight databases, Hermes/Multica runtimes and bridges are separate lifecycle components, not interchangeable with stateless MCP frontends.

## Disposable production-host canary (completed, no MCP modified)

On 2026-11-29 a disposable Caddy HTTP backend was created in a dedicated Sablier group, behind a disposable Caddy gateway attached to the existing `coolify` network. The target had Docker healthcheck and `sablier.enable=true`. The proxy called `/api/strategies/blocking?group=...&session_duration=...&timeout=...`.

1. Target `created` (not running) -> first HTTP request returned **200 in 6.575530s**; target became `running, healthy`.
2. Subsequent HTTP request returned **200 in 0.007706s**.
3. After the 12s session expired and the Sablier sweep ran, target became `exited`; Sablier logged `instance expired`.
4. With a **12s** session and a backend deliberately delaying its HTTP response **42s**, the request returned **502 in 15.485262s** and the backend was **stopped during the request**. **NEGATIVE TEST: session expiration can interrupt an in-flight operation.**
5. With the exact same 42s delayed response and **90s** session, the request returned **200 in 45.280538s** with body `OK`, target remained `running, healthy`.
6. The disposable test containers, Caddy config, HTTP response and slow-response script were removed; `docker ps -aq --filter name=sablier-e2e` returned zero. Existing MCP containers and their labels were not modified.

These results establish working Docker stop/wake and a timeout hazard, **not** session safety for arbitrary MCP calls. A request lasting longer than the configured session can fail. The first Caddy canary configuration initially failed validation because a directive was placed on one line; it was corrected, validated and retested. No production Caddy configuration was changed.

## Mandatory per-MCP rollout gate

For **each** HTTP MCP (and every public/private path that can call it), collect a separate record:

1. Identify the exact canonical source root, image digest, Coolify UUID, container/Compose service, relevant networks and actual private/public URLs. Check whether the caller uses HTTP, SSE, streamable HTTP, WebSocket or stdio. Do not try to sleep a stdio or always-on worker through an HTTP proxy.
2. Verify current auth on *both* paths (OAuth/Bearer/Cloudflare Access, scoped agent identity, negative unauthorized request). Confirm no token or MCP session headers are exposed to Sablier.
3. Prove a source-controlled, restart-safe ingress that reaches Sablier **before** a stopped backend (native Caddy module or validated existing `forward_auth`; no network-bypass consumers). Verify the upstream name resolves in Docker, including after Coolify redeploy.
4. Prove a real readiness healthcheck (not merely PID exists), safe idle-stop policy, rollback and provider Docker API permissions. Beware of `auto-stop-externally-started`.
5. Test backend stopped -> one **authenticated** MCP `initialize` and `tools/list` or equivalent -> exact state `running, healthy`; then verify a harmless read-only MCP tool call returns its expected result. Include concurrent first requests and session reuse.
6. Test idle expiry -> graceful stop. Test a second cold start and a full tool call. Measure p50/p95 cold and warm latency; verify client timeout/retry policies and no duplicate writes on retry.
7. Test overlapping long calls, SSE/streaming and operations longer than the expected idle session; test background jobs and transactions. Session duration must exceed the maximum operation *plus margin*, or use verified activity-aware keepalive / no-stop policy. A simple 30m session is not a safety guarantee.
8. Verify image/source SHA -> CI -> native Coolify deployment -> running digest -> **real production end-to-end**. Preserve rollback target and verify recovery to the previous hot routing/labels with functional retest.
9. Stop promotion on any **502, premature stop, session loss, unauthenticated access, deadlock, missing backend healthcheck, stale upstream, network bypass or retry side effect**. Do not mark an issue Done by labeling a container.

### Suggested disposition before tests

- **Do not stop:** Multica runtime and its indispensable MCP control path, Hermes Gateway, Coolify control plane, socket-proxy/Sablier, authentication bridges that must answer first requests, databases, Opik/Hindsight core services, background task executors, active browser sessions. This is a *safety classification*, not a deployed policy.
- **Candidates subject to the full gate:** low-state HTTP MCP frontends (Emailens, Plasmic, Mantic, Supabase, Ubuntu, GitHub, Coolify, Comfy MCP, RepoWise, and other independently audited frontends). Their current traffic/routing and job semantics must be verified first.
- **Special cases:** ComfyUI engine (high RAM, prior exit 137), Playwright (browser sessions), Hindsight (vector/memory state), Opik (trace writes), Multica (native orchestration), RepoWise (indexing). Sleeping a frontend is not equivalent to sleeping its backing state or in-flight jobs.

## Required next implementation

The following are **not yet done**: correcting source-controlled Caddy routes and stale upstream names; validating internal agent routing; per-MCP labels and service-specific idle policy; one verified stop/wake/read-write-session test per endpoint; tracing merged Git SHA to the production container; RepoWise fresh reindex. A source-controlled rollout must be staged, tested, and independently verified before switching all MCP services.

Rollback for each future change: restore the last working image/config and normal always-on routing/labels through the authorized Git/Coolify deployment, ensure running digest matches the rollback target, and execute an authenticated MCP E2E call. Do **not** patch only the live `/data/caddy/Caddyfile` or hand-edit running containers as a substitute for source-controlled delivery.

### Evidence commands (read-only)

```bash
docker ps -a --format '{{.Names}}|{{.Image}}|{{.Status}}' | grep -Ei 'mcp|sablier|socket-proxy'
docker inspect sablier-ra0iy2xs7abgms1r0phx4iqg --format '{{json .Config.Cmd}}'
docker ps -aq | xargs -r docker inspect | jq -r '.[] | select((.Config.Labels // {})|has("sablier.enable")) | [.Name,.Config.Labels["sablier.enable"],.Config.Labels["sablier.group"],.State.Status] | @tsv'
docker exec coolify-caddy caddy list-modules | grep -i sablier || true
```

For a future authorized change, do not infer support from Docker `healthy` or the presence of a Sablier container alone. The acceptance evidence must show the **actual user-facing MCP invocation while sleeping**, successful re-wake, in-flight call survival, and no task interruption.
