# ZARI-213 — provider-scoped Hermes model .env projection

Security scope: keep shared OpenCode environment credentials and role-local Codex OAuth separate. This source candidate does not clear the parent isolation HOLD or authorize host installation.

## Causal native evidence
Historical 2026-11-19 evidence: a real CHO native TOOL_USE/TOOL_RESULT one-shot observed own CHO profile ALLOWED, CTO profile and shared repo DENIED (errno 13), global auth.json and global .env BOTH ALLOWED. No credential bytes were read. These observations are not current-state verification.

The 2026-12-13 task audit reports the active workspace agents selecting `openai-codex/gpt-6-luna`. The source candidate binds the 12 active agent IDs to the corresponding role names; CEO/CPO are not in the current active inventory and are not admitted by the candidate. CTO alone retains an explicit OpenCode fallback. Live profile/config/credential ownership and entitlements remain unverified.

## Source change
`role_env_projector.py` retains the non-root execution guard. It preflights the static role/provider map and all role profiles before mutation. Codex-only projection does not read the global OpenCode key; it writes private marker-only `.env` files. The explicit CTO fallback reads the key only when CTO's provider config selects OpenCode. It never prints credential values.

The Landlock launcher validates the task role against the static role/agent-ID map, validates the selected provider against the static allowlist, grants access only to that role's private OAuth `auth.json` or OpenCode `.env`, and denies global/foreign credential paths. Task-writable provider YAML is not authorization. The provider canary uses open/close probes only; it never reads credential content. All current synthetic results must be collected from the exact PR HEAD before delivery.

## Tests
Historical 2026-11-19 counts above referred to the prior provider design. Current-source focused synthetic tests are pending; no live `.env`, launcher, or service was changed by this task.

## Controlled rollout and rollback
1. Independent exact-HEAD source review and current required CI.
2. A later authorized operator must verify exact source SHA/blob, host ownership/mode, active binary, backups, drain, install/verify/rollback capability, current HOLD and all native source-to-host consumers before any install.
3. Only after those gates, exercise same-role positive and foreign/global negative file access, fresh/resume, restart recovery, and the original native canaries; confirm rollback. This task does not perform these host operations.

No raw tokens or secret content is included in this repository. Installation, credential projection, daemon restart, and production E2E are NOT_RUN and remain separate gates.
