# ZARI-213 — Hermes task Landlock role ACL

This directory holds the reviewed source candidate for the root-owned Hermes task launcher. It is **not** a stand-alone MCP service. Host installation is a separate, explicitly authorized operation; this PR does not install, activate, or restart the launcher.

## Current observed host state (2026-11-18)

- Host executable: `/usr/local/libexec/zari213-hermes-task-landlock`.
- Deployed SHA-256: `59c1f62570b8de4d28c57b32fcdd100a8ab0c52853330d01c1e35b31cd9dcfca`.
- Exact Git blob: `15e19075072b0b1bde6130583386a4db32f59e13`.
- Previous SHA-256: `6e3f40be426b184771f08e6e0b86030e6a4e9833f34221877570e9a57de1040d`.
- Previous root-only backup: `/usr/local/libexec/zari213-hermes-task-landlock.backup-20261118-role-acl`.

The urgent host policy patch was installed by the owner-authorized operator **before independent source review**. This PR captures immutable source for review and reproducibility; it does **not** claim full ZARI-213 completion or authorize other release lanes to bypass HOLD.

## Why

Prior runtime Landlock granted `READ` to **all** of `/srv/multica-zar/.hermes`. Real unprivileged CTO task canary proved this accidentally allowed reading CHO's role profile (same Unix uid), while checkout/mirror isolation otherwise denied access. The patch limits `READ` to the role obtained from verified `HERMES_HOME` session scope, exact bootstrap files and installs. It denies global `state.db` and foreign profiles.

## Actual operator canaries

Run under the same `multica-zar` Unix principal and task Landlock rules, not as root:

| Probe | Expected | Observed |
|---|---|---|
| Own CTO profile | read allowed | PASS |
| Foreign CHO profile | EACCES | PASS |
| Own CHO profile | read allowed | PASS |
| Foreign CTO profile | EACCES | PASS |
| Global shared Hermes state DB | EACCES | PASS |
| Shared Git bare mirror | EACCES | PASS |
| Other task root | EACCES | PASS |
| Task-owned disposable file write/read/delete | allowed | PASS |
| DNS and public unauthenticated HTTPS TLS | reachable (HTTP 404 is expected) | PASS |
| `python3 -m py_compile` | exit 0 | PASS |

No paid render, agent code changes, credential values, or model inference were used in these canaries. Production daemon remained active and was not restarted; last `systemctl --failed` count was zero.

## Rollback / safety

Only if new evidence shows a regression, the authorized root operator can restore the saved prior version with:

```sh
sudo install -m 0755 -o root -g root \
  /usr/local/libexec/zari213-hermes-task-landlock.backup-20261118-role-acl \
  /usr/local/libexec/zari213-hermes-task-landlock
```

Verify SHA, run the same positive/negative Landlock canaries and collect subsequent native run output. Do not broaden `chmod`, disable Landlock, edit shared agent profiles or restart other services to work around a failed test.

## Current candidate contract — source only, not installed

The candidate pins the built-in Hermes 1.0.3 executable at `/srv/multica-zar/hermes-stage-v1.0.3/data/hermes-agent/.hermes/bin/hermes`, verifies the root-owned launcher and target against an install manifest, then executes the verified open descriptor. The role/agent-ID map selects private role-local Codex `auth.json`; only the explicit CTO fallback may select OpenCode and receive its provider `.env`. The mapping is static source policy, not task-writable configuration.

`install_zari213_hermes_task_launcher.py` supplies source-managed `install`, `verify`, and `rollback` operations for the launcher, generated target manifest, and `70-zari213-hermes-task-landlock.conf` user-service drop-in. Install/verify require an exact clean `main` SHA and an independently recorded Hermes target hash/uid/gid/mode; the helper rejects alternate origins, modified checkouts, symlink destinations, mismatched target receipts, and unexpected ownership. It makes a rollback snapshot before replacement and refuses rollback if an installed asset changed after installation. The helper never reloads or restarts systemd.

These commands are documentation for a later, separately authorized host stage, not permission to execute them in this source task. After exact independent review, COO must still authorize the accepted SHA and host target, validate the fresh target receipt and HOLD, drain active tasks, preserve backups, then explicitly reload/restart only under the service release procedure. Replace placeholders only with independently verified values:

```sh
sudo python3 ops/harness/landlock/install_zari213_hermes_task_launcher.py install --source-sha "$ACCEPTED_MAIN_SHA" --target-sha256 "$VERIFIED_HERMES_SHA256" --target-uid "$VERIFIED_HERMES_UID" --target-gid "$VERIFIED_HERMES_GID" --target-mode "$VERIFIED_HERMES_MODE" --service-uid "$DAEMON_UID" --service-gid "$DAEMON_GID"
sudo python3 ops/harness/landlock/install_zari213_hermes_task_launcher.py verify --source-sha "$ACCEPTED_MAIN_SHA" --target-sha256 "$VERIFIED_HERMES_SHA256" --target-uid "$VERIFIED_HERMES_UID" --target-gid "$VERIFIED_HERMES_GID" --target-mode "$VERIFIED_HERMES_MODE" --service-uid "$DAEMON_UID" --service-gid "$DAEMON_GID"
```

Only the independently authorized release owner may run rollback, and only after reconciling the exact installed bytes and the saved snapshot:

```sh
sudo python3 ops/harness/landlock/install_zari213_hermes_task_launcher.py rollback
```

Rollback restores only files recorded by the installer and refuses to overwrite any asset modified since installation. Follow the release owner's separate service reload/restart and post-rollback verification instructions; this helper performs neither. Synthetic tests prove fixture behavior only—not live host ownership, provider entitlement, install authority, daemon drain, or runtime E2E. The historical host-state and canary notes above must be revalidated before any release decision.
