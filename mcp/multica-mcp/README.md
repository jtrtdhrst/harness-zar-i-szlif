# Multica MCP control plane

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `5o4edyfjo0wftfg08mtkknir`; katalog `multica-mcp/`; Dockerfile `multica-mcp/Dockerfile`; implementacja: `server.mjs, catalog.mjs`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


Independent, stateless MCP adapter for the installed Multica **v0.13.0** CLI at commit `35b54a3742bb51bdf5ffa688655367ec98044862`. It does not patch or deploy Multica Core. The Dockerfile copies the pinned CLI from `ghcr.io/multica-ai/multica-backend:v0.13.0`, pinned by OCI digest; each tool invocation delegates to it with the caller’s token, so Multica remains the authorization authority.

## Transports and identity

- Streamable HTTP: `POST /mcp`; liveness: unauthenticated `GET /health`.
- stdio: `node server.mjs stdio`, with `MULTICA_TOKEN` set by the MCP host.
- HTTP requires `Authorization: Bearer <Multica PAT or task-scoped mat_ token>` on every MCP request, or the same token as a `?key=` query parameter when the MCP client cannot set headers. Query tokens leak into proxy/access logs; prefer the header. The adapter never stores the token and never falls back to a profile, administrator PAT, cookie, or client-supplied identity header. Multica validates/revokes the token and enforces its real user/agent/task/workspace permissions.
- Supply `workspace_id` per tool call where needed. Multica performs the membership and role checks.
- OAuth is **not implemented**: the installed Multica version is not a generic OAuth authorization server. No OAuth token exchange is emulated. Use a caller-owned, revocable Multica PAT or the task’s actual `mat_` token.
- MCP request cancellation stops the local CLI process only; it does not claim to cancel an already accepted Multica run. Use the native `issue.cancel-task` tool for Multica run cancellation.

## Tool results

`content[0].text` carries the raw CLI output. `structuredContent` is always a JSON object, as the MCP specification requires: operations whose CLI output is a top-level array (`agent.list`, `workspace.mcp.list`, `project.list`, `runtime.list`, `issue.comment.list`, `issue.timeline`, …) return `{"items": [...]}`, while object-returning operations are passed through unwrapped. SDK clients reject an array here with `expected record, path ["structuredContent"], received array`.

## Catalog and compatibility

At startup, the adapter discovers leaf commands and argument types from the pinned CLI’s own `--help` output. The catalog is startup-only and advertises `tools.listChanged=false`; after upgrading/restarting this server, reconnect the MCP client and call `tools/list` again to refresh cached tool descriptions and schemas. Clients must not assume an already-connected session receives a catalog-change notification. `tools/list` exposes every native, non-host-local operation as an individual fixed tool, with intent-oriented guidance for issue batches/blockers, active and sibling runs, incremental run messages, wakeup events/conditions/readback, PR links, squad handoffs, and autopilot filters. The capability-selection tests run identical natural-language fixtures against a reconstructed pre-change catalog control and the current advertised cards, then report measured tool/argument accuracy, context size, selector-call deltas, and safe no-mutation behavior. The selector ranks tool names, descriptions, and schema fields; fixture oracle paths are used only for scoring, never to choose a tool. It never accepts a command string, shell fragment, arbitrary URL, or arbitrary HTTP path. Unknown flags/arguments are rejected, subprocesses run with `shell:false`, and credentials are excluded from logs and redacted from returned output.

The complete machine-readable catalog is available as the MCP resource `multica://capabilities/v0.13.0.json` and can be regenerated with `npm run catalog` (requires the pinned CLI at `MULTICA_CLI`). It includes every discovered CLI leaf, typed flag schema, semantic guidance, filtered host-local flags, and one status:

- `PASS_NATIVE`: fixed operation delegated to the pinned CLI with caller identity.
- `BLOCKED`: depends on a file/path in the CLI container that is not the caller’s filesystem.
- `ARCHITECTURALLY_INCOMPATIBLE`: local login/config/daemon/profile command that cannot safely operate as a remote Multica control-plane operation.
- `PASS_ADAPTER`: HTTP/stdio transport and JSON-RPC surface.
- `PASS_EXTERNAL_INTEGRATION`: none claimed.
- `FAIL`: none silently converted into success; runtime errors return MCP `isError: true`.

The read-only Paperclip snapshot in `docs/paperclip-tool-baseline.json` contains all 200 observed Paperclip tool names. Its parity matrix labels every direct Paperclip operation `ARCHITECTURALLY_INCOMPATIBLE`: this service is for Multica and never calls or modifies Paperclip. Conceptual similarities are not represented as semantic parity.

Destructive, mutating, and run-creating native commands require `confirm: true` in the MCP call in addition to Multica’s own permission checks. This includes dispatch-sensitive operations such as `issue.update`, `issue.assign`, `issue.status`, `issue.comment.add`, `issue.wakeup.create`, and `issue.wakeup.update`; no confirmation is forwarded to the CLI. Host-local file/path flags are not exposed. The process is bounded to 120 seconds and 2 MiB of output.

## Build and test

Requires Node 24+ and Docker. The CLI is copied from the pinned public backend image, so no local binary is needed:

```sh
npm test
docker build -t local/multica-mcp-control-plane:0.2.0 .
```

`MULTICA_MCP_HOME` overrides the CLI runtime working directory (default `/tmp/multica-mcp-home`), which lets the suite run where that path is not writable by the current user.

The Docker image fails closed unless the copied CLI reports v0.13.0 and commit prefix `35b54a374`. PR CI downloads the official Linux CLI release asset, verifies its SHA-256 before use, and runs the adapter suite on Node 24. No npm packages or database are required. `npm run catalog` additionally requires `MULTICA_CLI` to point at that binary.

## Coolify deployment

Production is a Coolify Git-backed application from this folder (`base_directory=/multica-mcp`, `Dockerfile=/Dockerfile`, watch path `multica-mcp/**`). Coolify builds on every push to `main`; no local image or host build context is used. The dedicated Cloudflare Tunnel connector is a separate Coolify service and routes `mcp-multifca.zariszlif.pl` to `http://multica-mcp:3000` over the `coolify` network alias. Keep `TUNNEL_TOKEN` in Coolify’s secret environment variables, never in Git or Compose source.

The local `docker-compose.yml` is for development only. It publishes port 3000 and does not include the tunnel connector.

`MULTICA_API_URL` defaults to `https://multica.zariszlif.pl`; update it only when the native Multica endpoint is intentionally migrated. The MCP endpoint is `https://mcp-multifca.zariszlif.pl/mcp`.

## Upgrade and rollback

Keep the adapter in this repository and commit every release. To upgrade, pin the new CLI version/commit, update `catalog.mjs`, regenerate the catalog, run all tests, commit, and let Coolify rebuild the application. No Multica migration is performed. For rollback, revert the adapter commit and redeploy; do not reset shared state. Verify `/health`, MCP initialize/list/call, and a token-scoped read/write/readback before declaring completion.

## Known limits

- This adapter does not implement generic OAuth discovery or token exchange; OAuth clients requiring that contract are blocked until an authorization-server integration is provided.
- Local daemon/config/login commands and CLI-host file transfers are not exposed as remote capabilities.
- The Paperclip 200-tool inventory is a read-only differential baseline, not a promise to implement Paperclip behavior in Multica.
- This adapter does not implement Core scheduling, queueing, workflow, permissions, PR completion, or task cancellation; these remain native Multica behavior.

GitOps: every push to `main` under `multica-mcp/` triggers a Coolify rebuild of the application; the container is not built on the host.


## Production release and rollback evidence

This MCP adapter is a control-plane dependency. A successful `main` merge alone is not release proof. Every deployment must retain the source commit SHA, the resulting image identifier, the CI result, the Coolify deployment UUID, and an authenticated `tools/list` / safe read-only tool result. Liveness `GET /health` is necessary but not sufficient.

A release canary should: (1) run the PR CI checks; (2) merge only the reviewed SHA; (3) verify that Coolify built/deployed that SHA; (4) confirm `GET /health` and one task-scoped MCP call; (5) exercise rollback to a previously healthy image, verify availability, and then restore the newly tested release. Never use a status field or a queued deploy as evidence of a completed rollout.

This contract documents the existing native GitHub Actions and Coolify controls. It introduces no custom release adapter, does not change the Multica Core, and does not turn Paperclip into a write target.
