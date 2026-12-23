# Headless Coolify MCP access for Multica/Hermes agents

This is an **opt-in, read-only machine-authentication path** for `mcp/coolify-mcp`. It avoids interactive browser OAuth for unattended agents without reusing the human's OAuth refresh token, the Coolify origin API credential, or another role's token.

## Trust boundaries

- Human ChatGPT and browser clients continue using the existing OAuth 2.1 + PKCE flow.
- Each authorized machine identity receives its own 256-bit random bearer. The MCP service stores only the SHA-256 fingerprint in `MCP_MACHINE_PRINCIPALS_JSON`, never the raw bearer.
- The machine bearer is accepted only on `/mcp`, checked in constant time, and dispatched to a separately constructed `CoolifyMcpServer` with `readonly: true` **and a fixed allowlist of seven diagnostic tools** (`get_version`, `get_mcp_version`, `list_servers`, `list_applications`, `observe_application_runtime`, `list_services`, `list_deployments`). Every data tool is additionally filtered by that principal's exact `allowed_uuids` with a page size capped at 10. It cannot read application logs, database internals, or invoke deployment, restart, deletion, secret changes, or other non-allowlisted tools. OAuth authorization and OAuth token issuance are unaffected.
- A principal entry without `allowed_uuids` is valid and fail-closed, but exposes metadata tools only; the server logs a startup warning for it. A principal with a non-empty scope gets the data tools, restricted to exactly those UUIDs. Foreign and malformed UUIDs are denied.
- Invalid/absent credentials receive the existing 401 challenge. An invalid machine-token configuration causes startup failure; the mode is disabled entirely when the variable is absent.
- Cloudflare Access managed OAuth and machine mode cannot be enabled simultaneously. The origin must remain HTTPS behind the existing proxy.
- **This is not a release-authority bypass.** A machine identity never clears `ops/release-lanes.json`, approves PRs, or authorizes production changes. COO release approvals and interactive destructive-operation confirmation remain separate.

## Reviewed scope inventory

The per-role UUID scope is source-controlled in `config/machine-principal-scopes.json` (non-secret: role id -> exact Coolify resource UUIDs, no fingerprints or bearers). Every entry is reconciled against the reviewed release inventory. `harness-engineer` keeps the `coolify-mcp` lane's production application `gmhjl0et6iq9jqcwyatpmbbb` and rollback service `f7smgdueq8frlex9lfhp9iji`, and adds the Product delivery manifest's `Product Web` and `Product MCP Host` application UUIDs so Product readiness can be observed without an operator readback. The Product Supabase service stays out: its release lane is on hold and the uncataloged sanitized observer is application-only. `coo` and `ui-qa` keep that pair and add the exact production application UUIDs approved for normal releases in the Harness release lanes (`github-ops-mcp`, `multica-mcp`, `emailens-mcp`, `plasmic-mcp`, `supabase-mcp`, `ubuntu-mcp`, `mantic-mcp`, `playwright-mcp`) and in the Product delivery manifest (`Product Web`, `Product MCP Host`). Other lanes' rollback services, held resources and unrelated applications stay out. A UUID that is not in that reviewed inventory must not be added here without separate evidence and review. No wildcard, global read or write scope is representable.

The owned image bundles that inventory and the server applies it **in memory at startup** with the same strict validation as the operator helper: principal ids and fingerprints are preserved byte-for-byte, an existing non-empty scope must already equal the reviewed one, unlisted principals are left untouched (metadata-only, with the startup warning), and an inventory naming an absent principal, a conflicting scope, a malformed identity or an invalid/broadening UUID list fails startup closed. The deployed `MCP_MACHINE_PRINCIPALS_JSON` therefore keeps only ids and fingerprints; it does not need to carry the scope by hand. When the variable is absent or empty, machine mode stays disabled and the inventory is never read.

The deployed configuration can be extended without reading it back: a separate protected `MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON` value may carry one or more extra principal entries. The startup path validates each value on its own, appends the additional entries to the existing ones in memory and parses the combined list again, so malformed JSON, an invalid id or fingerprint, or a duplicate id or token fingerprint across the two lists fails startup closed. The reviewed inventory applies to the merged list; an additional principal the inventory does not name keeps its own `allowed_uuids` exactly as configured. When the additional variable is absent or empty, behavior is unchanged.

## One-time native provisioning (after independent review and scoped release authorization)

1. Generate a unique high-entropy token for each role using an approved secret manager or a local cryptographic RNG. One offline example:

   ```js
   const { randomBytes, createHash } = require('node:crypto');
   const token = randomBytes(32).toString('base64url');
   const token_sha256 = createHash('sha256').update(token).digest('hex');
   // Place token in that agent's protected secret store only.
   // Place only token_sha256 in the MCP service configuration.
   ```

2. Set the Coolify service environment variable `MCP_MACHINE_PRINCIPALS_JSON` (not tracked in Git) with one entry per existing role. The fingerprints already deployed must be preserved; the server adds each role's `allowed_uuids` from the bundled reviewed inventory at startup:

   ```json
   [
     {
       "id": "coo",
       "token_sha256": "<existing 64 lowercase hex characters>"
     },
     {
       "id": "harness-engineer",
       "token_sha256": "<existing 64 lowercase hex characters>"
     },
     {
       "id": "ui-qa",
       "token_sha256": "<existing 64 lowercase hex characters>"
     }
   ]
   ```

   Do not retype fingerprints or scopes. The server applies the bundled inventory to the configured ids and fingerprints at startup, and the reviewed helper can still preview the exact result (it copies every `id`/`token_sha256` unchanged, keeps entries the inventory does not name, and refuses to overwrite a different existing scope without `--replace`):

   ```sh
   node scripts/merge-machine-principal-scopes.mjs \
     --principals-file ./current-principals.json \
     --scopes-file ./config/machine-principal-scopes.json
   ```

   Keep `COOLIFY_ACCESS_TOKEN` as a server-only upstream Coolify API credential. It must **never** be exposed in an agent environment.

   To add one principal without reading or rewriting the shown-once existing value, set the separate protected `MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON` with only the new entry (or entries). It is validated on its own and appended in memory at startup; a duplicate id or token fingerprint against the existing list fails startup closed.

3. In each **authorized** Multica agent's protected environment set `COOLIFY_MCP_AGENT_TOKEN` to that agent's own random bearer. Configure the agent's native Hermes MCP binding as HTTP header authentication (not OAuth):

   ```yaml
   mcp_servers:
     coolify:
       url: https://coolify-mcp.kompaszbiorek.pl/mcp
       auth: header
       headers:
         Authorization: 'Bearer ${COOLIFY_MCP_AGENT_TOKEN}'
   ```

   Hermes resolves `${ENV}` during discovery and tool invocation. Keep per-role credential values out of workspace-wide configuration, logging, command-line arguments and repository files. An agent without its own secret must fail closed, not borrow a workspace owner token; a role's existing native HTTP binding keeps its own header configuration and fingerprint, and no token is copied into another role. Use a separate human OAuth binding where human interaction is required.

4. Rotate a leaked or retired token by generating a new bearer and replacing the corresponding server fingerprint and same-role agent secret under normal scoped change control. Revoke the old fingerprint immediately. Never reuse one machine bearer for multiple agents.

## Fixed-target operator principals

`MCP_OPERATOR_PRINCIPALS_JSON` is a separate, opt-in bearer list for a reviewed
live change on **one** Coolify service. An operator principal is still a
hashed-token identity (never a Coolify API token or another principal's OAuth
credential), but unlike a machine principal it can call a small, explicit set
of write operations. It is not a release authority: the target's release lane,
HOLD, artifact review, rollback and COO admission stay separate.

```json
[
  {
    "id": "mautic-operator",
    "token_sha256": "<64 lowercase hex characters>",
    "target_uuid": "8byf8qjxdixpwp7lsnr8zpto",
    "operations": [
      "get_service",
      "service.update",
      "service.list_containers",
      "service.restart_web"
    ],
    "web_application_uuid": "<the web sub-application UUID from list_containers>"
  }
]
```

| Operation                 | Permitted call                                                  | Everything else                                                         |
| ------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `get_service`             | `get_service` on `target_uuid`; `reveal` is refused             | other UUIDs, secret reveal                                              |
| `service.update`          | `service` `update` with `docker_compose_raw` only               | name, description, network, instant deploy, label escape, other actions |
| `service.list_containers` | `service` `list_containers` on `target_uuid`                    | other UUIDs                                                             |
| `service.restart_web`     | `service` `restart_application` for `web_application_uuid` only | any other sub-application                                               |

Enforcement is layered: the handler registers only `get_service` and
`service`, and each handler checks the target and the operation before calling
Coolify. A foreign target is refused without an upstream request. Operator
handlers have no fleet `instance` argument, no resources, no prompts and no
estate-wide tools, and every call is audited with its principal id. Startup
fails closed on an unknown operation, a missing or extraneous
`web_application_uuid`, a duplicate id or fingerprint (within the list or
against `MCP_MACHINE_PRINCIPALS_JSON`), a combination with Cloudflare Access
managed OAuth, or `MCP_READONLY=true`.

Provisioning is the same protected path as the machine principals: the
workspace owner/admin sets the server-side value in the Coolify service
environment, places the one bearer in the operator agent's protected
environment, and binds the native HTTP MCP entry with header authentication.
The Caddy route is host-mounted configuration and remains a reviewed
host-operator patch and reload; the MCP never edits it.

## Acceptance gate

- Current branch exact SHA, protected PR, independent review, CI, immutable OCI digest, approved per-service Coolify release, running digest/rollback verification.
- Positive: authenticated **actual Multica COO Hermes session** discovers read-only tools and invokes `get_mcp_version` and `list_servers`, and an authorized own-target read succeeds while a foreign UUID is denied.
- Negative: the same session cannot see or execute `deploy_application`; absent/wrong/cross-role bearer 401; existing ChatGPT OAuth still completes normally; unrelated services are unchanged.
- Production writes/deployments require the independent authorized release channel, not the machine read-only identity.

Do not declare production E2E complete from unit tests, HTTP 200, a PR, an image build, or a healthy container. The `coolify-mcp` release lane is currently HOLD: keep it in place until an authorized scoped release clears it.
