# Hermes 1.0.3 upgrade — gated operations runbook

This is a preparation/checklist artifact, not authorization to install, restart,
merge, deploy, or change credentials. The source candidate pins the official
linux/amd64 Hermes v1.0.3 image digest
`sha256:e9dd9c02a6545a48f0f3d2c8540dfd5f84d1b2666bb14072adafacbaeaf4149d`
and upstream source commit `0d1146454c1f98757ec420f14ab480c29dc8367e`. The official v1.0.3 receiver source
`gateway/platforms/api_server_runs.py` has SHA-256
`2d354c3df231c5063ed234ec284861809df817046a72b67cd924aed480d0d940`.

Current issue-record baseline (not live readback): Multica backend/web/CLI and
daemon v0.15.0 need no redeploy; host Hermes 0.23.4 and Coolify Gateway 0.22.5
are reported behind. The Coolify target is application UUID
`2sganhxhhnioiqh4an9g2f4k`. Read live source, runtime, service, release-lane,
HOLD, and operator authorization before each action. Unknown is not clearance.

## Non-negotiable preservation boundary

- Never delete, recreate, prune, rename, detach, or replace any persistent
  volume, bind mount, database, upload store, or Hermes data directory.
- Never copy credentials, session databases, or profile state into Git, issue
  comments, CI artifacts, or a different role's home.
- Do not use a mutable image tag for activation. Preserve the current exact
  image/source digest and all mount identities for rollback.
- Do not run a host command, restart a gateway/daemon, or alter a service until
  the current native drain predicate, exact reviewed source, applicable HOLD,
  exact target UUID, and role-scoped operator authorization have been read back.

## Preflight — read-only, before any staged or production mutation

1. Record UTC time, repo/main SHA, approved source SHA, Hermes release/tag,
   image manifest and platform-specific digest, installed binary/version/hash,
   active runtime/service identity, Coolify app UUID, configured image reference,
   and current running image ID/digest. Do not treat the version string alone
   as provenance.
2. Inventory every consumer of the host Hermes binary, Coolify Gateway, image
   tag/digest, MCP/API endpoint, and profile. Include systemd units, container
   definitions, native runtime/profile bindings, CI builds, webhooks, timers,
   and indirect tag consumers. Unknown consumers or trigger paths stop release.
3. Read-only enumerate every persistent mount for the target service and host
   Hermes data: stable volume/bind source identity, destination, filesystem,
   owner/mode, and a non-secret inventory of databases, uploads, profiles,
   session stores, skills, and memory. Do not traverse or emit credential
   contents. Confirm Multica, gateway, and host Hermes data stores are distinct
   where intended and have not been remapped.
4. Produce encrypted, access-controlled backups of PostgreSQL, uploads, Hermes
   `/opt/data`, and host `HERMES_HOME`, using each store's supported consistent
   backup procedure. Record backup IDs, checksums, encryption/retention metadata,
   and restore-test evidence in the authorized operational record; never attach
   the backup or print secrets. If any data class is absent, inconsistent, or
   untested for restore, stop before activation.
5. Record the previous exact image digest, host binary and unit/config hashes,
   service settings, and mount identities as rollback baseline. Obtain the
   independent reviewer decision, current protected-branch/required-check
   evidence, and exact COO release authorization for this source SHA and target
   UUID. Keep the production HOLD in force unless its authorized owner clears
   it for this exact target and operation.

## Staged compatibility gate — isolated copies only

1. Build the candidate from the reviewed source and exact pinned base digest.
   Verify the upstream source checksum before applying the owned receiver
   integration. Do not weaken or remove checksum/anchor failures.
2. Run the exact gateway image build, Python compilation, health/readiness,
   authenticated API, unauthenticated and malformed-grant denial, run-scoped
   MCP positive/negative/concurrency/cleanup tests, and all affected CI roots.
   Use synthetic identities and tokens. A container health response is not a
   successful ACP session or real Paperclip grant test.
3. On an isolated scratch home with no production credentials or network,
   verify ACP initialize, session/new, session/load, and resume of an existing
   synthetic session. Verify role/profile config hydration, tool discovery,
   permission denials, and that restart/resume retains the same synthetic
   session and data. Exercise native consumers of `run_mcp`, `api_server_runs`,
   API authentication, MCP registry, and health endpoints; do not assume
   compatibility from the source patch applying alone.
4. For host Hermes, stage the exact official v1.0.3 release in a separate
   isolated directory. Verify binary signature/checksum against official
   release metadata, executable architecture, ACP initialize/new/load/resume,
   actual permitted role-local Codex inference and scoped tool canary, and
   foreign-role/profile/workspace denial. No provider/model change or credential
   projection is part of this upgrade.
5. Require an independent exact-HEAD review and all current required CI checks.
   A missing native capability or failed compatibility test is a release stop,
   not permission to patch upstream Hermes, bypass checks, or substitute a
   different model/provider.

## Activation — only after all gates and explicit native handoff

- Drain only the exact target role/service through its supported native
  mechanism. Read back zero active/queued work and preserve every unrelated
  healthy run. Do not force-cancel work to satisfy a drain check.
- Activate only through the reviewed source-managed install/release path and
  exact authorized scope. Keep every existing volume/bind mount attached to the
  same identity and destination. No `docker rm -v`, volume pruning, recreation,
  or data migration is permitted.
- For the Coolify Gateway, deploy only application UUID
  `2sganhxhhnioiqh4an9g2f4k` after current path-selection, release-lane,
  protection, HOLD, and COO authorization readback. Do not infer deployment
  authority from a successful image build or a historical selector.
- Read back the actual running revision and immutable digest, health, API/MCP
  behavior, auth-positive and auth-denied-negative behavior, session resume,
  and mount identities. Confirm no unrelated application/service redeployed.
- Independent QA must verify fresh and resumed real native task sessions,
  scoped role tools and denials, active-task continuity, and zero volume/data
  loss. Preserve exact run IDs, issue/PR/SHA, image digest, test results, and
  rollback evidence in the original issue without secrets.

## Rollback

If any health, auth, compatibility, session, mount, data, or isolation check
fails, stop further rollout. Use only the separately authorized, reviewed
rollback path to restore the recorded previous binary/image digest and prior
configuration while preserving the same persistent mount identities. Verify
actual running revision, service health, session/data readback, and the backup
restore path. Do not restore over live data or replace volumes as a shortcut.
If the supported rollback mechanism or an exact pre-upgrade backup is not
available, do not begin activation.
