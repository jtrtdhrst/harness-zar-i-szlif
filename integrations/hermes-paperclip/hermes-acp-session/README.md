# Per-run Hermes ACP adapter experiment (HOLD)

This **owned** Paperclip adapter uses the pinned official `@paperclipai/adapter-utils/acpx-engine` implementation to launch **Hermes ACP** as a new child process per turn. The model remains `gpt-6-luna` through the existing `harness-engineer` Hermes profile. No Codex or OpenCode model/runtime is selected. There is no shared Hermes Gateway and the adapter itself does not mint, store, or print a GitHub token. The Paperclip server remains responsible for resolving native `secret_ref` values per run.

Only one existing company/agent identity is admitted. Unknown profiles, arbitrary executable overrides, remote targets and local low-trust review are rejected. The adapter does **not** declare sandbox support or `runtimeToolDelivery: native_mcp`. Both remain blocked until an independently reviewed, sandbox-qualified Hermes transport exists; the plugin cannot turn a local execution environment into a Paperclip sandbox.

The existing PR #342 solves a **different** remote Gateway MCP transport problem and must not be installed as a substitute for this adapter. Both must respect required GitHub review and production HOLD.

## Verification

1. `npm ci --ignore-scripts --no-audit --no-fund && npm test`
2. Check `hermes -p harness-engineer acp --check` as the `paperclip` operating-system user.
3. Independent review of the exact PR head, followed by a *staging-only* Paperclip adapter installation and a real agent run with `gh api user` and both repository permission checks. Record tool-call traces, not just model text or successful process exit.
4. Verify that a different agent cannot execute the adapter, stale run IDs fail, and low-trust reviewer cannot access local tokens.
5. The adapter is **not** ready for a production deployment or independent review requirement until a genuinely supported isolation boundary and formal GitHub approval are evidenced. No review/CI/HOLD bypass is allowed.

Rollback: restore the original `hermes_local` adapter configuration and uninstall the external adapter through Paperclip's native Adapter Manager. Never edit vendor modules or production containers.
