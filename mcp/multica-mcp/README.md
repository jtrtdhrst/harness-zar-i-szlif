# Multica MCP control plane

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `5o4edyfjo0wftfg08mtkknir`; katalog `multica-mcp/`; Dockerfile `multica-mcp/Dockerfile`; implementacja: `server.mjs, catalog.mjs`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


Independent, stateless MCP adapter for the official Multica **v0.19.0** CLI at commit `f1decae6d078061f91ef6b96245836139eb16ff7`. It does not patch or deploy Multica Core. The Dockerfile copies the pinned CLI from `ghcr.io/multica-ai/multica-backend:v0.19.0@sha256:dc815ed4b2ca3054bc47adc238c00fc03674e55781449db6a9aaff61ab6d3bca`; each tool invocation delegates to it with the caller’s token, so Multica remains the authorization authority.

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

The capability-selection tests run identical natural-language fixtures against the hash-pinned pre-change catalog snapshot and current advertised cards, then report measured tool/argument accuracy, context size, selector-call deltas, and safe no-mutation behavior. The selector ranks tool names, descriptions, and schema fields; fixture oracle paths are used only for scoring, never to choose a tool. It never accepts a command string, shell fragment, arbitrary URL, or arbitrary HTTP path. Unknown flags/arguments are rejected, subprocesses run with `shell:false`, and credentials are excluded from logs and redacted from returned output.
At startup, the adapter discovers leaf commands and argument types from the pinned CLI’s own `--help` output. The catalog is startup-only and advertises `tools.listChanged=false`; after upgrading/restarting this server, reconnect the MCP client and call `tools/list` again to refresh cached tool descriptions and schemas. Clients must not assume an already-connected session receives a catalog-change notification. `tools/list` exposes native issue dependency/queue controls (`--blocked-by`, `--remove-blocked-by`, `issue.list --blocked`, and active/sibling run filters) plus native Workspace Docs tools. The adapter delegates queueing and dependency decisions to Multica; it does not schedule or retry runs itself. A failed agent run does not release a blocker unless the predecessor issue becomes done/closed/cancelled or the blocker is removed; backlog still suppresses auto-start.

The complete machine-readable catalog is available as the MCP resource `multica://capabilities/v0.19.0.json` and can be regenerated with `npm run catalog` (requires the pinned CLI at `MULTICA_CLI`). It includes every discovered CLI leaf, typed flag schema, semantic guidance, filtered host-local flags, and one status:

- `PASS_NATIVE`: fixed operation delegated to the pinned CLI with caller identity.
- `BLOCKED`: depends on a file/path in the CLI container that is not the caller’s filesystem.
- `ARCHITECTURALLY_INCOMPATIBLE`: local login/config/daemon/profile command that cannot safely operate as a remote Multica control-plane operation.
- `PASS_ADAPTER`: HTTP/stdio transport and JSON-RPC surface.
- `PASS_EXTERNAL_INTEGRATION`: none claimed.
- `FAIL`: none silently converted into success; runtime errors return MCP `isError: true`.

The read-only Paperclip snapshot in `docs/paperclip-tool-baseline.json` contains all 200 observed Paperclip tool names and is exposed as the `multica://capabilities/paperclip-baseline.json` resource. Its direct target-compatibility entries keep every Paperclip-named operation `ARCHITECTURALLY_INCOMPATIBLE`: this service is for Multica and never calls or modifies Paperclip. Conceptual similarities are not represented as semantic parity; the generated `docs/paperclip-parity-matrix.json` artifact was retired because no live consumer reads it.

Destructive, mutating, and run-creating native commands require `confirm: true` in the MCP call in addition to Multica’s own permission checks. This includes dispatch-sensitive operations such as `issue.update`, `issue.assign`, `issue.status`, `issue.comment.add`, `issue.wakeup.create`, and `issue.wakeup.update`; no confirmation is forwarded to the CLI. Host-local file/path flags are not exposed. The process is bounded to 120 seconds and 2 MiB of output.

## Native queue and Workspace Docs

- Issue create/update/list and run inspection expose only flags present in the pinned CLI. Multica remains authoritative for blocker cycles, terminal predecessor states, backlog suppression, role assignment, queue capacity, retries and wakeups; the adapter adds no scheduler, continuation loop or duplicate-run logic. A failed run alone does not close an issue; terminal done or closed/cancelled predecessor status, or removing the blocker, releases a dependency. Backlog status continues to suppress auto-start. Self/cyclic dependencies are native denials, not adapter-side scheduling rules.
- Workspace docs are visible to non-guest members; private docs are visible only to their owner and agent runs triggered by that person. `doc.list/search` preserve the caller's native scope, and `get`/`edit`/`update`/history/restore/move/comments/folders keep native workspace and private-document ACLs. The adapter neither widens scope nor copies private results into shared issues/docs. Cross-scope visibility changes are human-only and remain native permission denials. Tool arguments carry inline content with a 64 KiB UTF-8 limit; host-local `*-file` and `*-stdin` flags are omitted.
- `doc.update` and `doc.restore` require the caller-supplied `base-revision` returned by `doc.get`; no revision cache/autofill exists in this server. Multica is the sole optimistic-concurrency authority and returns stale-revision or merge-conflict errors unchanged. Prefer `doc.edit` with a unique quoted old string for targeted edits.
- Doc discussions are exposed as two fixed tools: `doc.comment.list` returns the discussion threads on a document (each root comment followed by its replies; `thread` reads one discussion, `include-resolved` also returns resolved threads, and a root comment’s anchor quote is the doc text it was left on) and `doc.comment.add` replies in an existing discussion (`parent` is the thread’s first comment or any reply in it; inline `content` only; `confirm: true`). Multica keeps the native workspace and private-document ACLs.
- Human-only, deliberately not exposed: starting an anchored discussion, editing a comment, resolving, reopening, deleting a discussion/comment, permanently deleting a document and deleting a folder. The pinned v0.19.0 CLI omits these operations because upstream reserves them for people. A person performs them in the Multica web UI when permitted, or upstream must add an agent-authorized CLI command. This adapter does not advertise a handoff tool, call privileged REST endpoints, impersonate a person or reuse a person’s token. Use native `doc.move` to an existing Archive folder for reversible archival.
- This MCP endpoint serves clients configured to connect to it with their own bearer token. It does not register itself as a native Hermes/agent tool; agent-side `multica doc` CLI access is a distinct surface and is not evidence that a client-facing adapter binding exists.
- `tools.listChanged=false`: an existing ChatGPT `$mt` connection may retain its old schema. Verify the installed app id and endpoint, then explicitly refresh/re-discover its tool schema in the ChatGPT UI or reconnect the same app; a server deployment alone is not proof that the current chat sees the new tools.

Example native calls (MCP callers use the corresponding fixed `multica__doc__*` tools):

```sh
multica doc search 'release runbook'
multica doc get DOC_ID --output json
multica doc edit DOC_ID --old 'exact text from get' --new 'replacement' --message 'Clarify the runbook'
multica doc history DOC_ID
multica doc update DOC_ID --base-revision REVISION_FROM_GET --content '# Updated runbook'
multica doc move DOC_ID --folder EXISTING_ARCHIVE_FOLDER_ID
```

Before production acceptance, the connected ChatGPT app's exact initialize/tools/list transport must prove the existing app id, tool inventory and typed schemas; authenticated calls must prove caller identity and positive/negative workspace and private-owner ACL behavior. The live dependency matrix must cover A→B release after A is done/cancelled or blocker removal, failed-run/timeout non-release while A remains open, backlog suppression, one correct-agent B run, duplicate-free recovery, and self/cyclic rejection. The live Docs matrix must run create→get→search→edit→history→restore→move-to-Archive, stale-revision denial, caller ACL denials, and discussion list/reply against a human-started thread (starting, resolving and deleting a discussion remain human-only). These are post-deploy live gates; local mock/protocol tests do not simulate Multica scheduling, ACLs or ChatGPT schema refresh.

## Build and test

Requires Node 24+ and Docker. The CLI is copied from the pinned public backend image, so no local binary is needed:

```sh
npm test
docker build -t local/multica-mcp-control-plane:0.2.0 .
```

`MULTICA_MCP_HOME` overrides the CLI runtime working directory (default `/tmp/multica-mcp-home`), which lets the suite run where that path is not writable by the current user.

The Docker image fails closed unless the copied CLI reports v0.19.0 and commit prefix `f1decae6d0`. PR CI downloads the official Linux CLI release asset, verifies SHA-256 `a15ba9d46ad681005b64e89d897d2938aaed67f02064ec327392e3cbb279b88f`, and runs catalog, protocol and negative-path tests on Node 24. No npm packages or database are required. `npm run catalog` additionally requires `MULTICA_CLI` to point at that binary.

## Coolify deployment

Production is a Coolify Git-backed application from this folder (`base_directory=/mcp/multica-mcp`, `Dockerfile=/Dockerfile`, watch path `mcp/multica-mcp/**`). Coolify builds on every push to `main`; no local image or host build context is used. The dedicated Cloudflare Tunnel connector is a separate Coolify service and routes `mcp-multifca.zariszlif.pl` to `http://multica-mcp:3000` over the `coolify` network alias. Keep `TUNNEL_TOKEN` in Coolify’s secret environment variables, never in Git or Compose source.

The local `docker-compose.yml` is for development only. It publishes port 3000 and does not include the tunnel connector.

`MULTICA_API_URL` defaults to `https://multica.zariszlif.pl`; update it only when the native Multica endpoint is intentionally migrated. The MCP endpoint is `https://mcp-multifca.zariszlif.pl/mcp`.

## Upgrade and rollback

Keep the adapter in this repository and commit every release. To upgrade, pin the new CLI version/commit, update `catalog.mjs`, regenerate the catalog, run all tests, commit, and let Coolify rebuild the application. No Multica migration is performed. For rollback, revert the adapter commit and redeploy; do not reset shared state. Verify `/health`, MCP initialize/list/call, and a token-scoped read/write/readback before declaring completion.

## Known limits

- This adapter does not implement generic OAuth discovery or token exchange; OAuth clients requiring that contract are blocked until an authorization-server integration is provided.
- Local daemon/config/login commands and CLI-host file transfers are not exposed as remote capabilities.
- The Paperclip 200-tool inventory is a read-only differential baseline, not a promise to implement Paperclip behavior in Multica.
- This adapter does not implement Core scheduling, queueing, workflow, permissions, PR completion, or task cancellation; these remain native Multica behavior. Synthetic issue lifecycle, role-specific at-most-once recovery, private/workspace ACL, and production deployment smoke tests require a real isolated test workspace and are not proven by local mock tests alone.

GitOps: every push to `main` under `multica-mcp/` triggers a Coolify rebuild of the application; the container is not built on the host.


## Production release and rollback evidence

This MCP adapter is a control-plane dependency. A successful `main` merge alone is not release proof. Every deployment must retain the source commit SHA, the resulting image identifier, the CI result, the Coolify deployment UUID, and an authenticated `tools/list` / safe read-only tool result. Liveness `GET /health` is necessary but not sufficient.

A release canary should: (1) run the PR CI checks; (2) merge only the reviewed SHA; (3) verify that Coolify built/deployed that SHA; (4) confirm `GET /health` and one task-scoped MCP call; (5) exercise rollback to a previously healthy image, verify availability, and then restore the newly tested release. Never use a status field or a queued deploy as evidence of a completed rollout.

This contract documents the existing native GitHub Actions and Coolify controls. It introduces no custom release adapter, does not change the Multica Core, and does not turn Paperclip into a write target.
