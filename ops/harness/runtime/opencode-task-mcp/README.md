# Native OpenCode task-scoped Multica MCP configuration

Source-managed copy of the read-only OpenCode v2 task configuration installed at
`/etc/opencode/multica-task-mcp.jsonc`. Each role agent receives it through the
native per-agent `OPENCODE_CONFIG` custom env (currently Engineer, Harness
Engineer, CHO, CTO, COO, MCP Engineer and UI QA). There is no new service,
controller, bridge or credential.

## Contract

- OpenCode v2 shape `mcp.servers.<name>` (verified against the installed
  v2.5.1 runtime); the v1 flat `mcp.<name>` shape is not valid.
- Exactly one remote server, `multica-mcp`, at
  `https://mcp-multifca.zariszlif.pl/mcp` with `oauth: false`.
- The only header is `Authorization: Bearer {env:MULTICA_TOKEN}`. The file
  contains no literal secret and no stored credential; Multica validates the
  caller's workspace membership and role for every operation.
- No `permission`, `tools`, `agent` or other grant keys. Per-agent permissions
  remain owned by each agent's own config layers and are never widened by this
  shared file.

## Installation (operator-only, root)

Agents cannot write `/etc`. Preserve the current bytes first, install the
reviewed source, then verify equivalence and the retained owner/mode:

```sh
install -d -o root -g root -m 0755 /etc/opencode
cp -p /etc/opencode/multica-task-mcp.jsonc \
  /var/lib/multica-opencode-task-mcp/multica-task-mcp.jsonc.before
install -o root -g root -m 0444 \
  ops/harness/runtime/opencode-task-mcp/multica-task-mcp.jsonc \
  /etc/opencode/multica-task-mcp.jsonc
cmp ops/harness/runtime/opencode-task-mcp/multica-task-mcp.jsonc \
  /etc/opencode/multica-task-mcp.jsonc
sha256sum ops/harness/runtime/opencode-task-mcp/multica-task-mcp.jsonc \
  /etc/opencode/multica-task-mcp.jsonc
```

Rollback restores the preserved bytes with the same owner and mode; it does not
stop or restart running tasks. The per-agent `OPENCODE_CONFIG` value itself is
native Multica agent state, changed only through the authorized
`multica agent env set <agent-id> --custom-env-stdin` route.

## Verification

```sh
python3 -m unittest discover -s ops/harness/runtime/opencode-task-mcp \
  -p 'test_*.py' -v
```

On a host with the installed file present, the same suite proves byte
equivalence in addition to the static shape checks. Runtime acceptance needs a
real native task session: `multica-mcp` discovery, a successful native issue
read and Workspace Docs read, and a denied foreign-workspace request. A file
diff alone is not runtime proof.
