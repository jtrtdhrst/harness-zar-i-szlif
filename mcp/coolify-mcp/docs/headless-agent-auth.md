# Headless Coolify MCP access for Multica/Hermes agents

This is an **opt-in, read-only machine-authentication path** for `mcp/coolify-mcp`. It avoids interactive browser OAuth for unattended agents without reusing the human's OAuth refresh token, the Coolify origin API credential, or another role's token.

## Trust boundaries

- Human ChatGPT and browser clients continue using the existing OAuth 2.1 + PKCE flow.
- Each authorized machine identity receives its own 256-bit random bearer. The MCP service stores only the SHA-256 fingerprint in `MCP_MACHINE_PRINCIPALS_JSON`, never the raw bearer.
- The machine bearer is accepted only on `/mcp`, checked in constant time, and dispatched to a separately constructed `CoolifyMcpServer` with `readonly: true` **and a fixed allowlist of six diagnostic tools** (`get_version`, `get_mcp_version`, `list_servers`, `list_applications`, `list_services`, `list_deployments`). It cannot read application logs, database internals, or invoke deployment, restart, deletion, secret changes, or other non-allowlisted tools. OAuth authorization and OAuth token issuance are unaffected.
- Invalid/absent credentials receive the existing 401 challenge. An invalid machine-token configuration causes startup failure; the mode is disabled entirely when the variable is absent.
- Cloudflare Access managed OAuth and machine mode cannot be enabled simultaneously. The origin must remain HTTPS behind the existing proxy.
- **This is not a release-authority bypass.** A machine identity never clears `ops/release-lanes.json`, approves PRs, or authorizes production changes. COO release approvals and interactive destructive-operation confirmation remain separate.

## One-time native provisioning (after independent review and scoped release authorization)

1. Generate a unique high-entropy token for each role using an approved secret manager or a local cryptographic RNG. One offline example:

   ```js
   const { randomBytes, createHash } = require('node:crypto');
   const token = randomBytes(32).toString('base64url');
   const token_sha256 = createHash('sha256').update(token).digest('hex');
   // Place token in that agent's protected secret store only.
   // Place only token_sha256 in the MCP service configuration.
   ```

2. Set a Coolify service environment variable (not tracked in Git) equivalent to:

   ```json
   [
     { "id": "coo", "token_sha256": "<64 lowercase hex characters>" },
     { "id": "harness-engineer", "token_sha256": "<different 64 lowercase hex characters>" }
   ]
   ```

   The environment variable name is `MCP_MACHINE_PRINCIPALS_JSON`. Do not copy the example verbatim. Preserve `COOLIFY_ACCESS_TOKEN` as a server-only upstream Coolify API credential. It must **never** be exposed in an agent environment.

3. In each **authorized** Multica agent's protected environment set `COOLIFY_MCP_AGENT_TOKEN` to that agent's own random bearer. Configure the agent's native Hermes MCP binding as HTTP header authentication (not OAuth):

   ```yaml
   mcp_servers:
     coolify:
       url: https://coolify-mcp.kompaszbiorek.pl/mcp
       auth: header
       headers:
         Authorization: 'Bearer ${COOLIFY_MCP_AGENT_TOKEN}'
   ```

   Hermes resolves `${ENV}` during discovery and tool invocation. Keep per-role credential values out of workspace-wide configuration, logging, command-line arguments and repository files. An agent without its own secret must fail closed, not borrow a workspace owner token. Use a separate human OAuth binding where human interaction is required.

4. Rotate a leaked or retired token by generating a new bearer and replacing the corresponding server fingerprint and same-role agent secret under normal scoped change control. Revoke the old fingerprint immediately. Never reuse one machine bearer for multiple agents.

## Acceptance gate

- Current branch exact SHA, protected PR, independent review, CI, immutable OCI digest, approved per-service Coolify release, running digest/rollback verification.
- Positive: authenticated **actual Multica COO Hermes session** discovers read-only tools and invokes `get_mcp_version` and `list_servers`.
- Negative: the same session cannot see or execute `deploy_application`; absent/wrong/cross-role bearer 401; existing ChatGPT OAuth still completes normally; unrelated services are unchanged.
- Production writes/deployments require the independent authorized release channel, not the machine read-only identity.

Do not declare production E2E complete from unit tests, HTTP 200, a PR, an image build, or a healthy container. The `coolify-mcp` release lane is currently HOLD: keep it in place until an authorized scoped release clears it.
