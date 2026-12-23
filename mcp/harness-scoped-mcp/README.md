# harness-scoped-mcp

Root-operated, fixed-purpose stdio MCP for the ZARI-716 operator path. It
exposes exactly two read-only capabilities and holds every credential itself;
the calling agent receives neither a Coolify token nor a Supabase identity.

| Tool | Scope | Backend |
| --- | --- | --- |
| `product_readiness` | exactly `k0vwdsjazxguvgmh4qixjgxn` (Product Web) and `xevk2uwgf7lgbnflyvwkaoqp` (Product MCP Host); every other identifier is denied before any call | Coolify `GET /api/v1/applications/{uuid}` at the trusted loopback `http://127.0.0.1:8001` |
| `supabase_qa_probe` | no caller input at all - no SQL, no tool name, no credential | the deployed `supabase-mcp` HTTP backend, invoking only `qa_authorization_probe` |

There is no write tool, no shell, no subprocess and no caller-controlled
configuration or command line. Responses are projected onto fixed scalar
fields; a backend object cannot smuggle extra data through.

## Identity and trust boundary

- The server is installed `root:root 0755` at
  `/usr/local/libexec/harness_scoped_mcp.py` and runs as **root** through one
  narrow sudoers rule (`harness-scoped-mcp.sudoers`): the shared OS user
  `multica-zar` may run exactly that command with **no arguments**. There is no
  broad sudo, no shell and no docker grant.
- `multica-zar` is shared by every Multica agent on the host. This is a
  **shared runtime identity**: the rule bounds what the identity can execute,
  not who the agent is. Per-agent isolation is **not claimed** - a Multica
  stdio MCP entry would be available to any agent the owner assigns it to, and
  the sudoers rule itself does not distinguish agents.
- Credentials live only in root-owned files under `/etc/harness-scoped-mcp/`:
  `coolify-token` (Coolify read token) and `supabase-qa-token` (the bounded QA
  identity's token). The server reads them at call time, requires mode without
  group/other access, and never returns or logs them.
- `supabase-mcp` keeps its own privileged backend credential. The QA identity
  is `authenticated`, not `service_role`; no service-role key is given to an
  agent or to this operator.

## QA identity lifecycle - no standing privileged credential

The Supabase QA identity is a bounded, temporary subject that an authorized
operator creates for verification and deletes afterwards. The operator holds
only that identity's short-lived access token in `supabase-qa-token` for the
verification window:

- it never refreshes, re-mints or extends the token, and holds no refresh
  token, JWT secret or service-role credential;
- an already-expired JWT is refused locally with `qa_token_expired` before any
  request (`exp` is read without trusting it; the backend still verifies the
  bearer);
- after the identity is cleaned up, the token is rejected by `supabase-mcp`
  with a sanitized `supabase_mcp_http_401`, and the tool stays unusable until an
  authorized operator supplies a fresh token for a new bounded window.

The `supabase_qa_probe` tool therefore delivers a repeatable verification
procedure, not standing access. A positive result proves only the predicates
the probe itself documents, during that window.

## Configuration

`/etc/harness-scoped-mcp/config.json` (`0600 root:root`) contains only:

```json
{"supabase_mcp_url": "https://<supabase-mcp-host>/mcp", "timeout_seconds": 10}
```

`supabase_mcp_url` must be HTTPS with no userinfo. Unknown keys, a malformed
URL, a timeout outside 1-30 s, or a missing file fails closed: the handshake
still answers, and every tool call returns `config_unavailable`. There is no
environment-variable override; the paths are fixed.

## Installation (operator only)

The installer is idempotent: it writes only when content or mode differs,
never overwrites an existing config or token, and refuses symlinked targets.

```sh
# from the reviewed checkout
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --check
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --install

# then supply the credentials yourself (protected stdin; never argv or logs)
sudo install -d -o root -g root -m 0750 /etc/harness-scoped-mcp
sudo tee /etc/harness-scoped-mcp/config.json >/dev/null <<'JSON'
{"supabase_mcp_url": "https://<supabase-mcp-host>/mcp"}
JSON
sudo chmod 0600 /etc/harness-scoped-mcp/config.json
sudo install -o root -g root -m 0600 /dev/stdin /etc/harness-scoped-mcp/coolify-token < /path/to/read-token
sudo install -o root -g root -m 0600 /dev/stdin /etc/harness-scoped-mcp/supabase-qa-token < /path/to/qa-token

sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --check
```

`--check` reports `server`, `sudoers`, `config_dir`, `config`,
`coolify_token`, `supabase_qa_token` as pending until each is in place.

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
sudo python3 mcp/harness-scoped-mcp/install_harness_scoped_mcp.py --rollback --purge-config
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

Covered: both approved UUIDs allowed and any other identifier denied without
a backend call; projection of backend responses; missing/invalid configuration;
missing/insecure secrets and symlink refusal; expired QA token refused without a
request and future token forwarded; fixed tool name with no caller input;
rejection of SQL/extra arguments/unknown tools; sanitized errors; the stdio
JSON-RPC transport (initialize, tools/list, ping, notifications, malformed and
oversized messages); real loopback HTTP transport with redirect refusal;
installer idempotency, mode/layout, preservation of operator secrets, and
rollback refusal on modified files.

## What this task does and does not prove

Proven in this repository by the tests above: the fixed two-tool surface, exact
UUID allowlisting, denial of everything else, fail-closed configuration, no
secret in output, and idempotent install/rollback of the files.

**NOT verified here** (needs the real host and the owner's grants):
- The actual root installation, the sudoers rule, and the Multica MCP binding.
- A live `product_readiness` read for both Product UUIDs and a live denial for
  an unrelated UUID against the real Coolify instance.
- The Supabase QA **positive**: a fresh bounded QA identity, its subject added to
  the runtime-only `QA_PROBE_SUBJECTS`, one authorized activation restart, and
  the fixed table-free privileged read on the exact deployed image. The
  ordinary-user denial, invalid-bearer 401 and probe-denial-without-allowlist
  were already verified on `e1609b03` in ZARI-639.
- Any service-role HTTP admission predicate: no service-role credential is
  used or shared.
- The live expiry/cleanup readback: the unit tests prove that an expired token
  is refused without a request and that an invalid one is denied by the
  backend, but no live 401 after identity deletion was observed in this task.

Until those are executed and read back by the authorized owner and an
independent QA stage, the ZARI-639/ZARI-676 production predicates remain open.
