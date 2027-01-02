# Native Multica / OpenCode production runtime status

Updated: 2027-01-02 (ZARI-1026). This supersedes the 2026-11-27 Hermes task-runtime operational decision, which remains in Git history.

- The native Multica daemon runs OpenCode 2.5.1 from `/opt/opencode/2.5.1` for task execution with `MULTICA_HERMES_PATH=/nonexistent-hermes`.
- The old Hermes task launcher, role profile installer and `.hermes` env projector were retired and removed from source; they targeted the disabled Hermes task binary.
- The separately running Hermes Gateway image and its scoped read-only Wiki remain active under `integrations/hermes-paperclip/gateway/` and `integrations/hermes-paperclip/wiki/`. Do not confuse the live Gateway with the retired task runtime.
- Preserve the existing security, independent-review, trusted CI, immutable-digest, release HOLD and rollback gates.
