# Native Hermes Docker credential forwarding (ZARI-213)

Source-of-truth for the four **supported** Hermes role profile configurations. These files are non-secret declarations. No upstream Multica, Hermes or Coolify source is modified.

## Scope and acceptance
- Harness Engineer: `ops/harness/runtime/hermes-profiles/harness-engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/harness-engineer/profiles/harness-engineer/config.yaml`
- Engineer: `ops/harness/runtime/hermes-profiles/engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/engineer/profiles/engineer/config.yaml`
- MCP Engineer (Product-only writer activation gated by ZARI-380/381 review and rootless isolation): `ops/harness/runtime/hermes-profiles/mcp-engineer.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/mcp-engineer/profiles/mcp-engineer/config.yaml`
- UI QA: `ops/harness/runtime/hermes-profiles/ui-qa.config.yaml` -> `/srv/multica-zar/hermes-native-agent-homes/ui-qa/profiles/ui-qa/config.yaml`
- `docker_forward_env` is role-specific and explicit. Harness Engineer, Engineer and independently admitted MCP Engineer forward native task identity plus their DIFFERENT scoped `GH_TOKEN` values; UI QA forwards only `MULTICA_AGENT_ID`, `MULTICA_TASK_ID`, `MULTICA_TOKEN`, and `MULTICA_WORKSPACE_ID` (never `GH_TOKEN`). The MCP Engineer grant is `implementer-mcp-product` (Product only, no workflows/admin/deployments); it must not reuse Engineer's grant or be enabled before verified isolation. The YAML has no token values.
- `docker_env` contains the static Multica CLI path and public HTTPS API URL. **Writer roles only** (Harness Engineer, Engineer and gated MCP Engineer) also pin non-secret `GIT_AUTHOR_*` and `GIT_COMMITTER_*` identity and Git's environment-based `credential.helper` configuration (`GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0="!gh auth git-credential"`). This invokes the task's existing scoped GH_TOKEN through `gh`; it does not store a token. Read-only roles receive none of these settings or GH_TOKEN. Hermes profile `terminal:` settings override launcher `TERMINAL_DOCKER_ENV`, so configure the effective task Docker profile. Keep `docker_volumes: []`, ephemeral task containers, pinned image, and rootless host Docker.
- **Telemetry parity:** The installed, working Harness Engineer and Engineer profiles use `hermes_otel` (34 active hooks and Opik connectivity verified on 2026-11-30). These two verified profiles must retain this exact plugin name when changing Git identity. MCP Engineer keeps its existing `traceverse_hermes_otel` plugin unchanged during the scoped Git grant rollout. UI QA remains read-only and unchanged.
- Existing GitHub App installation roles are limited to their **one** respective repository. A role token must be current and never shared with the other role.
- Harness Engineer and Engineer must prove native MAT issue read, their own GitHub App token authentication, forbidden-repository write denial, native feature-branch push/PR, CI, and service-specific production provenance. BEFORE its Product-only token is installed, MCP Engineer must separately prove rootless task Docker, `HostConfig.Privileged=false`, no Docker socket/foreign role mounts, Product read and foreign Harness deny, with exact task container correlation. AFTER independently reviewed source/CI and native profile + allowlist application, it must prove `git var` identities, fresh unique Product-only GitHub token, positive own-branch push/PR and negative authenticated Harness write denial. UI QA stays read-only and gets no token. A public repository GET is not a valid forbidden-write test. Merely having these YAML files is NOT acceptance.
- ZARI-213 security HOLD was independently cleared after acceptance on 2026-11-28. Before any mutation, reread the current persisted root/target-specific HOLD; a newer or unknown HOLD fails closed. Never merge an unreviewed PR or bypass security admission.

## One-shot supported profile application, not a new service
1. Check protected GitHub `main` and exact trusted CI of this file version, document reviewed SHA. Never apply from a mutable PR head.
2. Ensure no active task uses the affected role profile; compare its current installed config to the recorded pre-change baseline, and stop on drift. For MCP Engineer, first verify independent ZARI-380/381 isolation evidence; do not activate the root token projector on an unreviewed role.
3. Back up the affected role's current config privately (mode 0600, same UID), stage the reviewed `main` bytes into the same directory and atomically replace the single `config.yaml` file. Preserve owner, group and mode 0600. Do not replace the profile root, `auth.json`, `.env`, skills or memories. For MCP Engineer only, use native `agent env get/set --custom-env-stdin` to add `GH_TOKEN` to the exact `TERMINAL_DOCKER_FORWARD_ENV` allowlist BEFORE activating the reviewed rotator; preserve all other env values with secret-safe stdin and independent pre/post readback, never print the actual grant. Without that native change, the rotator deliberately fails closed with `Agent role token not forwarded exclusively to own task`. No direct token injection is permitted.
4. Rerun a new Multica task session for the affected role. Inspect **effective terminal environment**, not static settings. Writer-role acceptance requires `git var GIT_AUTHOR_IDENT` and `git var GIT_COMMITTER_IDENT` to return exit 0 inside `/workspace` (do not print identity values or secrets); readonly roles must still lack Git writer credentials. Validate each approved implementer identity and its allowed/denied GitHub repository write access without logging token values; for UI QA, verify the exact four-variable forward allowlist and absence of GitHub credentials. For MCP Engineer, only after this source-managed profile and native allowlist are verified may the existing root-owned 15-minute rotator install its unique scoped grant.
5. Retain the private backup. On failure, restore the exact prior profile bytes and the prior native forward allowlist atomically, roll back the approved root rotator to its pre-change source SHA if activated, and retest the affected role; maintain the release HOLD. Never restart the daemon with running tasks.

## Temporary token validity
GitHub App installation tokens expire. Native agent `GH_TOKEN` must be refreshed through an approved scoped integration with the **existing** rotation service before this may be called a reliable autonomous delivery pipeline. Do not create a second cron/controller or persist an App private key in the agent environment.

## One-shot source installer

`install_role_profile.py` is a small root-operator utility, not a controller, scheduler, or agent-sandbox privilege. The native Multica workflow remains responsible for review, required CI, COO authorization and HOLD. Invoke only after that workflow has accepted the exact protected-main change. The utility checks the supplied commit and profile blob against the clean local checkout and remote `main`, checks the README-owned source→destination mapping, and reads native Multica agent-task state for the selected role. It refuses active/queued/waiting runs, unknown role mappings, symlinked paths, changed installed baselines, and unexpected owner/mode. It rechecks role tasks immediately before mutation.

Dry-run is the default. Only the authorized root operator can pass `--apply`; no agent sandbox can write the installed profile. The operation creates a private 0600 exact-byte backup, atomically replaces just the mapped `config.yaml`, fsyncs and verifies bytes/owner/group/mode, and restores the old bytes if post-write verification fails. Retain the backup for later operator-authorized rollback and verify rollback readback independently. Do not replace `auth.json`, `.env`, profile roots, skills, or memories, and do not restart Hermes while tasks are active.

Example preflight (use exact reviewed commit/blob IDs and installed baseline):

```sh
python3 ops/harness/runtime/hermes-profiles/install_role_profile.py \
  --role harness-engineer \
  --source-sha <merged-main-sha> \
  --source-blob-sha <git-blob-sha> \
  --expected-before-sha256 <installed-profile-sha256>
```

Add `--apply` only in the owner-authorized host root release operation, after native review/CI/COO/HOLD admission and role task drain are confirmed. Source merge alone does not install or prove the effective profile; a fresh task and independent QA remain required.

For a later operator-authorized rollback, rerun the same reviewed `main`/blob and drain preflight, pass the recorded private backup with `--rollback-backup <backup-file>`, set `--expected-before-sha256` to the profile currently installed, and use `--apply`. The utility verifies the backup is a root-owned, private regular file under the fixed backup directory, then atomically restores it and retains a backup of the replaced bytes.
