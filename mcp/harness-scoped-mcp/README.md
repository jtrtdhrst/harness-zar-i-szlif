# harness-scoped-mcp

Root-operated, fixed-purpose stdio MCP for the ZARI-716 operator path. It
exposes exactly two read-only capabilities and keeps every credential away from
the calling agent.

| Tool | Scope | Backend |
| --- | --- | --- |
| `product_readiness` | exactly `k0vwdsjazxguvgmh4qixjgxn` (Product Web) and `xevk2uwgf7lgbnflyvwkaoqp` (Product MCP Host); every other identifier is denied before any call | the canonical Coolify MCP over HTTP, calling only `observe_application_runtime`, authenticated by the root-held `harness-product-read` machine-principal bearer |
| `supabase_qa_probe` | no caller input at all - no SQL, no tool name, no target, no credential | resolves the one running container labelled `coolify.applicationUuid=j2cgtpvno54pjdchn9jvmte0`, then runs the fixed `--qa-probe` CLI mode of supabase-mcp inside it |
| `product_supabase_auth_status` | fixed Product Supabase service `r2gnunvpkqwmuew1tupbf7lx`; no caller input | reads fixed db/auth container state, Google key presence booleans, non-secret redirect/allowlist values and GoTrue external flags; never returns client ID/secret or other credential values |
| `product_supabase_auth_action` | fixed enum only: `recover_db`, `stage_google`, `enable_google`, `disable_google`; no caller-supplied target/value | fixed-target Coolify API writes and exact db/auth container restarts; enable/disable require keys already present and never read secret values |

There is no write tool, no shell and no caller-controlled command line or
scope. Responses are projected onto fixed scalar fields; a backend object
cannot smuggle extra data through.

## Identity and trust boundary

- The server is installed `root:root 0755` at
  `/usr/local/libexec/harness_scoped_mcp.py` and runs as **root** through one
  narrow sudoers rule (`harness-scoped-mcp.sudoers`): the shared OS user
  `multica-zar` may run exactly that command with **no arguments**. There is no
  broad sudo, no shell and no docker grant to the agent.
- `multica-zar` is shared by every Multica agent on the host. This is a
  **shared runtime identity**: the rule bounds what the identity can execute,
  not who the agent is. Per-agent isolation is **not claimed** - a Multica
  stdio MCP entry is available to any agent the owner assigns it to, and the
  sudoers rule itself does not distinguish agents. The preferred role-local
  path remains a native Multica MCP binding with its own protected header
  secret (owner/admin provisioning).
- The Coolify MCP machine-principal bearer lives only in
  `/etc/harness-scoped-mcp/coolify-mcp-token` (`0600 root:root`). The URL is in
  `/etc/harness-scoped-mcp/config.json` (`0600 root:root`, HTTPS only). The
  server reads them at call time and never returns or logs them; no bearer is
  placed in an agent environment.
- The fixed Product Supabase Auth actions use a separate root-held Coolify API
  bearer in `/etc/harness-scoped-mcp/coolify-api-token` (`0600 root:root`). It
  is copied from the existing root Coolify API token, is used only by the fixed
  helper, and is never printed or returned. No arbitrary Coolify/Docker access
  is exposed.
- **No QA JWT or standing privileged credential exists here.** The Supabase
  probe runs inside the exact deployed container, so the container's own
  backend credentials (database URL / service-role key) never leave it and are
  never given to an agent or to this operator. The agent receives only the
  sanitized probe result.

## Coolify MCP principal (ZARI-676)

The operator's bearer belongs to one distinct machine principal,
`harness-product-read`, configured on the Coolify MCP service through its
separate protected `MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON` value:

```json
[{"id": "harness-product-read", "token_sha256": "<64 lowercase hex>",
  "allowed_uuids": ["k0vwdsjazxguvgmh4qixjgxn", "xevk2uwgf7lgbnflyvwkaoqp"]}]
```

Exactly those two UUIDs, no write tools (the machine handler is always
read-only and exposes only its fixed diagnostic toolset). The reviewed
`config/machine-principal-scopes.json` does not need to name it: an additional
principal the inventory does not list keeps its own validated `allowed_uuids`
exactly as configured. Provisioning that Coolify value and the one restart is a
native Coolify-operator action (owner), never an agent action.

`product_readiness` therefore exercises #482's authorization end to end:
multica principal entry -> startup merge -> UUID scope -> MCP tool call. The
operator still checks the same two-UUID allowlist locally before the call, so a
foreign identifier never reaches the MCP.

## Container identity

`supabase_qa_probe` never accepts a container, image or command. At call time
it:

1. lists running containers with the exact label
   `coolify.applicationUuid=j2cgtpvno54pjdchn9jvmte0` and requires exactly one
   strict container id;
2. inspects that container's labels and requires the same exact UUID back;
3. runs `docker exec -w /app <id> bun run dist/index.js --qa-probe` with a fixed
   argv, fixed environment (`DOCKER_HOST=unix:///var/run/docker.sock`) and no
   shell.

A missing, ambiguous or mislabelled container is denied before any exec. Owner
live inspection on 2026-12-23 found the exact Supabase MCP container labelled
`coolify.applicationUuid=j2cgtpvno54pjdchn9jvmte0` and **no**
`coolify.serviceUuid`; the operator therefore matches the application label
only (a `coolify.serviceUuid`-only container is rejected). If a deployment ever
lacks the application label, the tool fails closed and the operator must
re-verify the label rather than guess.

## Installation (operator only)

The installer is idempotent: it writes only when content or mode differs,
never overwrites an existing configuration or token, and refuses symlinked
targets.

```sh
# from the reviewed checkout
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --check
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --install

# then supply the URL and bearer yourself (protected stdin, never argv)
sudo install -d -o root -g root -m 0750 /etc/harness-scoped-mcp
sudo tee /etc/harness-scoped-mcp/config.json >/dev/null <<'JSON'
{"coolify_mcp_url": "https://<coolify-mcp-host>/mcp"}
JSON
sudo chmod 0600 /etc/harness-scoped-mcp/config.json
sudo install -o root -g root -m 0600 /dev/stdin /etc/harness-scoped-mcp/coolify-mcp-token < /path/to/principal-bearer

sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --check
```

`--check` reports `server`, `sudoers`, `config_dir`, `config` and
`coolify_mcp_token` as pending until each is in place. The separate
`coolify-api-token` used by `product_supabase_auth_action` is operator-supplied
and is not managed by the installer; its absence fails closed as
`secret_unavailable`.

The agent-side binding is a native Multica stdio MCP entry whose command is
exactly:

```json
{"name": "harness-scoped-mcp", "transport": "stdio",
 "command": "sudo", "args": ["-n", "/usr/local/libexec/harness_scoped_mcp.py"]}
```

Provision it with `multica workspace mcp add ... --server-config-stdin` and
assign it only to the intended agents (`multica agent mcp add`). Both operations
require a workspace owner/admin; an agent cannot provision another agent's MCP
binding.

## Rollback

```sh
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --rollback
# only when the operator configuration must go too:
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --rollback --purge-credentials
```

`--rollback` removes only files whose content still matches what was installed
(it refuses a modified sudoers rule or server), keeps the operator-supplied
configuration by default, and is a no-op when already rolled back. Remove the
Multica MCP assignment/binding through the native admin interface as well.

## Tests

```sh
cd mcp/harness-scoped-mcp
python3 -m unittest discover -s tests -v
```

Covered: both approved UUIDs forwarded to the fixed Coolify MCP tool and any
other identifier denied without a request; MCP response projection; SSE
initialization parsing; sanitized MCP/HTTP failures and identity mismatch;
missing URL or bearer; exact Supabase container resolution, label mismatch,
ambiguity, docker unavailability and exec failures all sanitized and denied
before/without leaking output; missing token and insecure secret handling; fixed
tool name with no caller input; rejection of SQL/extra arguments/unknown tools;
the stdio JSON-RPC transport (initialize, tools/list, ping, notifications,
malformed and oversized messages); real loopback HTTP transport with redirect
refusal; installer idempotency, mode/layout, preservation of the operator
configuration, and rollback refusal on modified files.

The in-container QA mode itself is covered by
`mcp/supabase-mcp/tests/runtime-qa-probe.mjs`, which the supabase-mcp Dockerfile
runs in its builder stage: the fixed query is the only SQL executed, the
privileged backend order is fixed, and the shipped CLI prints exactly one
sanitized JSON line with no secret.

## What this task does and does not prove

Proven in this repository by the tests above: the fixed two-tool surface, exact
UUID allowlisting, exact container identity resolution, fixed exec argv, denial
of everything else, no secret in output, and idempotent install/rollback.

**NOT verified here** (needs the real host and the owner's grants):
- The actual root installation, the sudoers rule, and the Multica MCP binding.
- The Coolify MCP additional-principals entry and restart (native Coolify
  operator), and a live `product_readiness` read for both Product UUIDs plus a
  live denial for an unrelated UUID against the real Coolify MCP.
- The Supabase QA **positive** on the exact deployed image (real container
  resolution and privileged read against production Supabase).
- Remote HTTP authorization for the Supabase QA probe: the local CLI mode
  deliberately has no JWT identity, so it neither tests nor changes that path.
  The ordinary-user denial, invalid-bearer 401 and probe denial without
  allowlist were already verified on `e1609b03` in ZARI-639 and their tests
  remain.
- Any service-role HTTP admission predicate: no service-role credential is
  used or shared.

Until those are executed and read back by the authorized owner and an
independent QA stage, the ZARI-639/ZARI-676 production predicates remain open.
