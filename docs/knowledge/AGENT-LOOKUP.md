# Agent lookup contract

Repository code, service configuration and live runtime readback are the source of truth. Use the authorized native GitHub integration and current checked-out repository source for file inspection, review and evidence collection. Retired RepoWise lookup services and archived Paperclip instructions are not active policy or an authorized source of truth.

## Backend architecture reference - historical snapshot

- Historical dated snapshot (9 Nov 2026): `docs/architecture/BACKEND-ARCHITECTURE-2026-11-09.md` in `harness`. It covers the original backend, MCP, Multica and release design, but cannot prove the current implementation or production state. Use current code and exact runtime readback for any changed component.
- Verify any cross-repo claim against the exact authorized GitHub SHA, implementation, tests, service configuration and Coolify readback. Never assume an open PR equals indexed or deployed main.
- Preserve repository boundaries: app code is owned by `product`, platform and infrastructure by `harness`; the central document lives in `harness` to avoid duplicating conflicting versions. Never use archived Paperclip instructions as active Multica policy.
