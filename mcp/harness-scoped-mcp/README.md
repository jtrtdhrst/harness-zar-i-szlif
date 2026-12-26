# harness-scoped-mcp

Root-operated, fixed-purpose stdio MCP for the operator path. The
legacy entrypoint keeps its existing tool surface. Separate single-tool
entrypoints keep role-local readback capabilities out of existing callers and
each other's bindings.

| Tool | Scope | Backend |
| --- | --- | --- |
| `product_readiness` | exactly `k0vwdsjazxguvgmh4qixjgxn` (Product Web) and `xevk2uwgf7lgbnflyvwkaoqp` (Product MCP Host); every other identifier is denied before any call | the canonical Coolify MCP over HTTP, calling only `observe_application_runtime`, authenticated by the root-held `harness-product-read` machine-principal bearer |
| `supabase_qa_probe` | no caller input at all - no SQL, no tool name, no target, no credential | resolves the one running container labelled `coolify.applicationUuid=j2cgtpvno54pjdchn9jvmte0`, then runs the fixed `--qa-probe` CLI mode of supabase-mcp inside it |
| `product_supabase_auth_status` | fixed Product Supabase service `r2gnunvpkqwmuew1tupbf7lx`; no caller input | reads fixed db/auth container state, Google key presence booleans, non-secret redirect/allowlist values and GoTrue external flags; never returns client ID/secret or other credential values |
| `product_supabase_auth_action` | fixed enum only: `recover_db`, `stage_google`, `enable_google`, `disable_google`; no caller-supplied target/value | fixed-target Coolify API writes and exact db/auth container restarts; enable/disable require keys already present and never read secret values |
| `host_opik_exporter_status` | no caller input | exact installed Opik exporter release/source hash, fixed systemd service/timer state, up to two distinct successful invocations, and retained release references; available only through `harness_exporter_readback.py` |
| `opik_run_trace_readback` | exact issue UUID and run UUID | one trace in the fixed `multica-zar-i-szlif` project, with all project/thread/source identity fields checked and metadata projected to aggregate-only allowlisted fields; available only through `harness_opik_trace_readback.py` |
| `playwright_process_snapshot` | no caller input | timestamped snapshot of exact Playwright service `9e4fzsodixl4qzzap4zg0ntp`, sub-app `buwob80mlgbtouaazlwmev0b`, and container `playwright-mcp-9e4fzsodixl4qzzap4zg0ntp`; verifies live process identity through `/proc` (exact cgroup, parent tree, state and `node` executable basename, including the real `MainThread` comm) and reports container/init/PID-1 state, cgroup `pids.current`/`pids.max`, zombie count, and backend/Chromium process presence; available only through `harness_playwright_readback.py` |

The separate readback entries expose no write tool, shell or caller-controlled command
line. The exporter readback accepts no target. Opik readback accepts only the
two exact UUIDs and fails closed on missing or conflicting project/run/issue
identity. The Playwright snapshot accepts no service, container or command
input, reads only the fixed Docker container and its cgroup/process state, and
does not start, stop or restart anything. It reports current process absence;
the caller must correlate it with the controlled idle-stop cycle because the
snapshot cannot prove that an idle-stop event occurred. Raw process command
lines are neither collected nor returned.

Timer cycles require a unique systemd service start, a successful completion,
and either the historical exact timer-elapsed record or the fixed
`timer-authorized service invocation` marker. The versioned exporter service
sets `RefuseManualStart=yes` and emits that marker at info priority from
`ExecStartPre`; readback also requires the loaded service policy and the timer's
exact `Triggers` relationship. A manual start is refused before the marker can
run. Missing policy, duplicate/ambiguous evidence, or a trigger/start gap over
five seconds fails closed.

The journal query is bounded to 1,024 entries and an explicit field allowlist,
so ordinary runuser/PAM log volume does not crowd out two complete exporter
cycles or expose unrelated journal fields. The existing 1 MiB command-output
limit remains fail-closed.

## Identity and trust boundary

- The server is installed `root:root 0755` at
  `/usr/local/libexec/harness_scoped_mcp.py` plus three fixed entrypoint copies
  `/usr/local/libexec/harness_exporter_readback.py` and
  `/usr/local/libexec/harness_opik_trace_readback.py` and
  `/usr/local/libexec/harness_playwright_readback.py`. Each has its own exact
  no-argument sudoers rule (`harness-scoped-mcp.sudoers`); there is no broad
  sudo, shell or docker grant through these rules.
- `multica-zar` is shared by every Multica agent on the host. This is a
  **shared runtime identity**: the rule bounds what the identity can execute,
  not who the agent is. OS-level per-agent isolation is **not claimed**. The
  native Multica MCP assignments must bind `harness_exporter_readback` only to
  COO, and `harness_opik_trace_readback` plus `harness_playwright_readback` only
  to UI QA; the legacy binding does not gain these tools. Native role-local
  assignment is an owner/admin action and is not changed by this source task.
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
- The Opik readback uses the fixed loopback private API and project UUID from
  source; it has no caller-controlled URL, project, token or request method.
  Only a single exact trace is fetched and only aggregate identity/metrics
  fields survive the projection.
- The Playwright readback uses only the fixed container name and verifies its
  exact Docker name and cgroup path before returning counters. Each Node
  candidate must match its live `/proc` pid/parent/state/comm, exact target
  cgroup and `node` executable basename; a `MainThread` comm is never treated
  as Node without that proof, and missing, racing or ambiguous identity fails
  closed. It returns no process IDs, command lines, environment values, logs or
  unrelated container data.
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

`--check` reports each server, `sudoers`, `config_dir`, `config` and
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

The new role-specific entries use these fixed commands:

```json
{"name": "harness_exporter_readback", "transport": "stdio",
 "command": "sudo", "args": ["-n", "/usr/local/libexec/harness_exporter_readback.py"]}
{"name": "harness_opik_trace_readback", "transport": "stdio",
 "command": "sudo", "args": ["-n", "/usr/local/libexec/harness_opik_trace_readback.py"]}
{"name": "harness_playwright_readback", "transport": "stdio",
 "command": "sudo", "args": ["-n", "/usr/local/libexec/harness_playwright_readback.py"]}
```

Provision/assign these with native Multica workspace/agent MCP configuration
only after owner authorization; assign exporter status to COO, trace readback to
UI QA, and Playwright process readback only to UI QA. Do not share role-specific
entries with other agents. Native binding and role-local behavior are separate
release/QA evidence and are not proven by these source tests.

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
before/without leaking output; fixed exporter release/systemd/journal readback,
distinct-success counting and symlink escape denial; exact Opik issue/run/project
identity, malformed/foreign trace denial, aggregate projection and payload
redaction; legacy and single-tool surface separation; missing token and
insecure secret handling; rejection of SQL/extra arguments/unknown tools; the
stdio JSON-RPC transport (initialize, tools/list, ping, notifications,
malformed and oversized messages); real loopback HTTP transport with redirect
refusal; installer idempotency, mode/layout, preservation of operator
configuration, and rollback refusal on modified files.

The in-container QA mode itself is covered by
`mcp/supabase-mcp/tests/runtime-qa-probe.mjs`, which the supabase-mcp Dockerfile
runs in its builder stage: the fixed query is the only SQL executed, the
privileged backend order is fixed, and the shipped CLI prints exactly one
sanitized JSON line with no secret.

## What this task does and does not prove

Proven in this repository by the tests above: the legacy surface stays fixed,
the new exporter and Opik surfaces remain separate, host release/systemd/journal
data is projected from fixed targets, Opik identity is exact, private trace
payloads are excluded, and install/rollback is idempotent.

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
- The real host installation, exporter release/rollback contents, systemd
  cycles, native COO/UI-QA assignments, or live Opik identity/readback.

Until those are executed and read back by the authorized owner and an
independent QA stage, the ZARI-639/ZARI-676 production predicates remain open.
