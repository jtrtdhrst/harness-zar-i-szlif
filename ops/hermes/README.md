# Native Hermes ACP: task-scoped COO MCP credentials (ZARI-361)

## Why this is needed

Multica v0.13.0 injects a role's `custom_env` into the task process. Its Hermes ACP adapter also gives every issue a private `HERMES_HOME` overlay. Hermes' MCP `${VAR}` interpolation is intentionally **profile-secret-scoped**; in a routed/multiplexed profile it does not inherit process environment credentials. A configured `coolify-machine` MCP server therefore fails to connect with `missing_credentials`, even when the role has its own credential values in the runtime environment.

`multica_hermes_scoped_launch.py` is a **one-shot launch adapter** for the existing Multica-to-Hermes binary path. It makes the already injected COO-only machine credentials available through the existing Hermes `<HERMES_HOME>/.env` secret scope *before* the real Hermes binary starts. It creates no new task runner, controller, daemon, cron job or token. It never contacts external services.

## Security contract

- Requires the exact COO agent ID, an active task ID and the native path `/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions/<coo-agent-id>/<profile>/<issue>`.
- Confirms ownership, refuses symlink directories or dotenv, refuses broad dotenv permissions, uses an advisory lock and atomic replacement with mode `0600`.
- Writes **only** `COOLIFY_MCP_AGENT_TOKEN`, `COOLIFY_MCP_CLIENT_ID`, `COOLIFY_MCP_CLIENT_SECRET`, already provided to *this task* by Multica. Values never enter code, Git, logs, arguments, output or another role's directory. Invalid values are rejected without mutation.
- Preserves other `.env` entries unchanged. On missing/revoked input, deletes stale copies of these named keys from the current task scope. Other agents and unrelated CLI invocations pass straight through to the original Hermes executable.
- Does not disable Hermes multiplexing, modify its source, lower MCP access controls, or change the Coolify MCP release HOLD.
- Keeping task-local `.env` mode `0600` is necessary but not sufficient for separate UNIX-account isolation because the existing Multica daemon runs agents as the same `multica-zar` user. Preserve native task sandbox, signed task identity and role ACL restrictions.

## Controlled deployment

1. Inspect current daemon environment, source repo, exact protected main SHA, branch/PR review and trusted CI. Verify that the existing real binary equals `/srv/multica-zar/hermes-clean-20261127/data/hermes-agent/.hermes/bin/hermes`. A Hermes upgrade requires a new reviewed launcher pin.
2. Run `python3 -m unittest discover -s ops/hermes -p 'test_*.py' -v` plus `python3 -m py_compile ops/hermes/multica_hermes_scoped_launch.py`; test as the actual user with **synthetic-only** secrets and a disposable fake role-owned home. Do not import real credentials into test fixtures or use another agent profile.
3. Under a production release-approved infrastructure change, copy the byte-exact file at reviewed SHA into a root-owned executable path (mode `0755`), e.g. `/usr/local/libexec/multica-hermes-scoped-launch`. Record its SHA256. Do not patch Hermes or Multica upstream source or running containers.
4. Preserve the existing systemd user drop-in and point only `MULTICA_HERMES_PATH` to the reviewed executable. Check that the **effective** daemon process environment reflects it. Apply only at safe quiescence (no active writer/agent run), via the existing `multica-daemon-zar-prod.service`; do not add a second service. Keep the existing concurrency, custom env and `HERMES_HOME` policies unchanged.
5. In fresh native Multica issue sessions verify actual COO identity, original model `openai-codex/gpt-6-luna`, secret scope hydration (key presence and `0600` only, **never values**) and actual callable `coolify-machine` read methods. Verify positive `get_mcp_version` and `list_servers`; independent invalid-token HTTP 401, denied machine write, and denied foreign-role access. Agent tool registration is not success until `tool_use` + `tool_result` exists.
6. Pin source SHA → CI → running Coolify MCP UUID `f7smgdueq8frlex9lfhp9iji`, OCI digest, authenticated live operations and rollback evidence. Native task production Done requires every applicable verified gate, not this config patch alone.

## Rollback

Revert only the `MULTICA_HERMES_PATH` systemd drop-in to its original exact binary, daemon-reload and restart **when quiescent**; verify active process environment and a fresh launch. For the already-generated COO issue-local `.env` files, secrets are role-owned and expire with Multica's native workspace GC. Rotate/revoke the machine principal at both Cloudflare and Coolify MCP if compromised. Do not delete other agent homes or existing persistent data.
