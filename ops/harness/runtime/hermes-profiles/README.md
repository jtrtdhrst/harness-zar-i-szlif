# Native Hermes Docker credential forwarding (ZARI-213)

Source-of-truth for the four **supported** Hermes role profile configurations. These files are non-secret declarations. No upstream Multica, Hermes or Coolify source is modified.

## Scope and acceptance
- Harness Engineer: `ops/harness/runtime/hermes-profiles/harness-engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/harness-engineer/profiles/harness-engineer/config.yaml`
- Engineer: `ops/harness/runtime/hermes-profiles/engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/engineer/profiles/engineer/config.yaml`
- MCP Engineer (read-only until independently proven isolated): `ops/harness/runtime/hermes-profiles/mcp-engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/mcp-engineer/profiles/mcp-engineer/config.yaml`
- UI QA: `ops/harness/runtime/hermes-profiles/ui-qa.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/ui-qa/profiles/ui-qa/config.yaml`
- `docker_forward_env` is role-specific and explicit. Harness Engineer and Engineer forward native task identity plus `GH_TOKEN` from their own scoped environments; UI QA and MCP Engineer forward only `MULTICA_AGENT_ID`, `MULTICA_TASK_ID`, `MULTICA_TOKEN`, and `MULTICA_WORKSPACE_ID` (never `GH_TOKEN`). The YAML has no token values.
- `docker_env` contains the static Multica CLI path and public HTTPS API URL. **Writer roles only** (Harness Engineer and Engineer) also pin the non-secret `GIT_AUTHOR_*` and `GIT_COMMITTER_*` values for the already-configured installation bot; read-only roles have none. Hermes profile `terminal:` settings override launcher `TERMINAL_DOCKER_ENV`, so setting Git identity only in Multica agent.env does **not** make it effective inside isolated Docker. Keep `docker_volumes: []`, ephemeral task containers, pinned image, and rootless host Docker.
- **Telemetry parity:** The installed, working Harness Engineer and Engineer profiles use `hermes_otel` (34 active hooks and Opik connectivity verified on 2026-11-30). Source-managed writer profiles must retain this exact plugin name while adding the Git identity; changing it to `traceverse_hermes_otel` would modify telemetry during a supposedly Git-only rollout. Read-only roles remain unchanged.
- Existing GitHub App installation roles are limited to their **one** respective repository. A role token must be current and never shared with the other role.
- Harness Engineer and Engineer canaries must prove native MAT issue read, their own GitHub App token authentication, foreign-repository credential denial, native feature-branch push/PR, CI and exact running Coolify revision. UI QA and MCP Engineer read-only isolation canaries must prove native MAT issue read and cross-agent credential/file denial by policy; GitHub token, push, and PR checks do not apply to either read-only role until an independently authorized, role-unique writer grant exists. Merely having these YAML files is NOT acceptance.
- ZARI-213 security HOLD was independently cleared after acceptance on 2026-11-28. Before any mutation, reread the current persisted root/target-specific HOLD; a newer or unknown HOLD fails closed. Never merge an unreviewed PR or bypass security admission.

## One-shot supported profile application, not a new service
1. Check protected GitHub `main` and exact trusted CI of this file version, document reviewed SHA. Never apply from a mutable PR head.
2. Ensure no active task uses the affected role profile; compare its current installed config to the recorded pre-change baseline, and stop on drift.
3. Back up the affected role's current config privately (mode 0600, same UID), stage the reviewed `main` bytes into the same directory and atomically replace the single `config.yaml` file. Preserve owner, group and mode 0600. Do not replace the profile root, `auth.json`, `.env`, skills or memories.
4. Rerun a new Multica task session for the affected role. Inspect **effective terminal environment**, not static settings. Writer-role acceptance requires `git var GIT_AUTHOR_IDENT` and `git var GIT_COMMITTER_IDENT` to return exit 0 inside `/workspace` (do not print identity values or secrets); readonly roles must still lack Git writer credentials. Validate GitHub installation access only for Harness Engineer and Engineer without logging token values; for UI QA, verify the exact four-variable forward allowlist and absence of GitHub credentials.
5. Retain the private backup. On failure, restore the exact prior bytes atomically and retest the affected role; maintain the release HOLD. Never restart the daemon with running tasks.

## Temporary token validity
GitHub App installation tokens expire. Native agent `GH_TOKEN` must be refreshed through an approved scoped integration with the **existing** rotation service before this may be called a reliable autonomous delivery pipeline. Do not create a second cron/controller or persist an App private key in the agent environment.
