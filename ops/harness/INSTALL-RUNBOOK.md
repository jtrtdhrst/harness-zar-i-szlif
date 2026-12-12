# Harness delivery gate — OPERATOR-ONLY installation runbook

Status: **source-side contract, not installed.** This document describes the one
privileged step that is deliberately outside agent authority: replacing the
hold-blind controller that `harness-image-delivery.timer` runs every 120 s with
the reviewed admission-gated delivery path, and pointing the unit's `ExecStart`
at it. No agent may perform any step here (no sudo, no `systemctl`, no root file
writes, no hold changes, no deploy).

## Retire the legacy MCP autodeploy timer (operator-only)

The source-managed desired state is declared in
`ops/systemd/mcp-autodeploy-retirement.json`; this runbook is the operator
installation root for `/etc/systemd/system`. The owner-provided host readback
identified `/etc/systemd/system/mcp-autodeploy.timer`, triggering the static
`mcp-autodeploy.service`, whose `ExecStart` runs
`/usr/local/libexec/mcp-autodeploy.py`. No canonical source file for that host
script or timer was established. This declaration retires only the timer; it
does not claim ownership of or replace the script/service.

This is a source contract, **not an installation or release receipt**. An
authorized operator must re-read the live unit immediately before applying it,
confirm the target still matches, and retain the per-UUID release HOLD. Do not
perform these steps as part of a source PR. They do not stop MCP services, alter
Compose/Coolify, or affect the static service unit.

Before applying, preserve the existing timer bytes and digest. The target and
staging paths below are fixed; do not generalize this procedure into deletion
of arbitrary unit files. Run as root only after re-reading the exact source,
confirming `/etc/systemd/system` is the expected directory (not a symlink), and
confirming the target is a regular, non-symlink file. Stop on any mismatch or if
the staging path already exists:

```sh
install -o root -g root -m 0700 -d /var/lib/mcp-autodeploy-retirement/backups
test -d /etc/systemd/system && test ! -L /etc/systemd/system
test -f /etc/systemd/system/mcp-autodeploy.timer && test ! -L /etc/systemd/system/mcp-autodeploy.timer
test ! -e /etc/systemd/system/.mcp-autodeploy.timer.retirement && test ! -L /etc/systemd/system/.mcp-autodeploy.timer.retirement
install -o root -g root -m 0600 /etc/systemd/system/mcp-autodeploy.timer /var/lib/mcp-autodeploy-retirement/backups/timer.before
cmp -- /etc/systemd/system/mcp-autodeploy.timer /var/lib/mcp-autodeploy-retirement/backups/timer.before
sha256sum /var/lib/mcp-autodeploy-retirement/backups/timer.before
systemctl show mcp-autodeploy.timer -p LoadState -p UnitFileState -p ActiveState -p SubState
systemctl show mcp-autodeploy.service -p LoadState -p UnitFileState -p ActiveState -p SubState -p ExecStart
```

Stop if the unit path/state or service trigger differs from the confirmed
readback. Record the backup digest. Because `systemctl mask --force` will not
replace a regular local unit file, atomically rename only this verified file to
a fixed sibling staging path on the same filesystem, then mask the exact timer.
Do not use `rm`, wildcard paths, or a path supplied by external input. The
staging rename preserves the original bytes and permissions for recovery.

```sh
systemctl disable --now mcp-autodeploy.timer
mv /etc/systemd/system/mcp-autodeploy.timer /etc/systemd/system/.mcp-autodeploy.timer.retirement
systemctl mask --force mcp-autodeploy.timer
systemctl daemon-reload
```

Treat any nonzero `mv`, `mask`, or `daemon-reload` result as a failure. If mask
or reload fails, do not retry unchanged and do not activate the timer. If the
target is absent or is exactly a symlink to `/dev/null`, remove only that
verified mask symlink with `unlink /etc/systemd/system/mcp-autodeploy.timer`; if
it is anything else, stop for operator investigation. Recheck the staging path
does not exist before each move; never let `mv` replace an existing path.
Require the staging path to be a regular non-symlink file whose SHA-256 matches
the recorded backup, then atomically move it back and verify the restored digest
and `cmp` against the backup. Run `systemctl daemon-reload` and verify the timer
remains disabled and inactive. Preserve the backup. This recovers the exact
pre-mask unit even when mask or reload failed partway through.

Read back `LoadState=masked`, `UnitFileState=masked`, and
`ActiveState=inactive` for the timer; verify
`/etc/systemd/system/mcp-autodeploy.timer` is a symlink to `/dev/null`. Also
verify `mcp-autodeploy.service` remains installed and unchanged. Once the mask
readback succeeds, verify the staged file still matches the backup before
removing that exact staged file; retain the backup. No other timer
(including backup, Opik, and RepoWise timers) is targeted. Record the exact
unit readback and backup digest on this issue. No MCP service or deployment
should change.

Rollback only by an authorized operator. Confirm the backup is a regular
non-symlink file and its digest matches the recorded original. Run
`systemctl unmask mcp-autodeploy.timer`. Refuse to proceed if either fixed
staging path exists or is a symlink. Stage the backup in the same directory,
verify it, then rename it into the absent target path:

```sh
test ! -e /etc/systemd/system/mcp-autodeploy.timer && test ! -L /etc/systemd/system/mcp-autodeploy.timer
test ! -e /etc/systemd/system/.mcp-autodeploy.timer.restore && test ! -L /etc/systemd/system/.mcp-autodeploy.timer.restore
install -o root -g root -m 0644 /var/lib/mcp-autodeploy-retirement/backups/timer.before /etc/systemd/system/.mcp-autodeploy.timer.restore
cmp /var/lib/mcp-autodeploy-retirement/backups/timer.before /etc/systemd/system/.mcp-autodeploy.timer.restore
mv /etc/systemd/system/.mcp-autodeploy.timer.restore /etc/systemd/system/mcp-autodeploy.timer
systemctl daemon-reload
cmp /var/lib/mcp-autodeploy-retirement/backups/timer.before /etc/systemd/system/mcp-autodeploy.timer
sha256sum /var/lib/mcp-autodeploy-retirement/backups/timer.before /etc/systemd/system/mcp-autodeploy.timer
```

Keep the timer disabled and inactive during rollback; re-enabling it requires
separate explicit authorization and is not part of recovery. Rollback is not
permission to bypass the COO release gate or per-UUID HOLD.

Until steps 1-9 are completed and read back, the live behaviour is unchanged and
the release lane stays `BLOCKED`: the installed controller still promotes a
merged `main` SHA without consulting `ops/release-lanes.json`, the per-UUID
grant, the independent exact-SHA approval or the root-owned local-CI attestation.

## What gets installed

| source (from the exact approved SHA) | installed path | mode |
|---|---|---|
| `scripts/harness_release_admission.py` | `/usr/local/libexec/harness_release_admission.py` | `0644 root:root` |
| `scripts/harness_local_ci_attest.py` | `/usr/local/libexec/harness_local_ci_attest.py` | `0644 root:root` |
| `scripts/harness_delivery_controller.py` | `/usr/local/libexec/harness_delivery_controller.py` | `0644 root:root` |
| `scripts/harness_native_delivery.py` | `/usr/local/libexec/harness_native_delivery.py` | `0644 root:root` |
| `scripts/harness_release_parity.py` | `/usr/local/libexec/harness_release_parity.py` | `0644 root:root` |
| `scripts/harness_legacy_disabled.py` | `/usr/local/libexec/harness_image_delivery.py` (REPLACES old entrypoint) | `0755 root:root` |
| `ops/systemd/harness-image-delivery.service` | `/etc/systemd/system/harness-image-delivery.service` | `0644 root:root` |
| operator-written source range | `/var/lib/harness-image-delivery/source-range.env` | `0600 root:root` |
| operator-authored policy | `/etc/paperclip-gitops/harness-ci-policy.json` | `0600 root:root` |
| operator-authored HMAC key | `/etc/paperclip-gitops/harness-attestation.key` | `0600 root:root` |

`harness-image-delivery.timer` is **not** replaced: the cadence (120 s, oneshot)
is unchanged. Only the service unit's `ExecStart` changes, and it must run:

```
/usr/bin/python3 /usr/local/libexec/harness_native_delivery.py --mode deploy --auto \
  --artifact-dir /var/lib/harness-image-delivery/gates \
  --attestation-key /etc/paperclip-gitops/harness-attestation.key \
  --state-dir /var/lib/harness-image-delivery/delivery
```

with `WorkingDirectory=/var/lib/harness-image-delivery/checkout`.

`scripts/harness_install_preflight.py --sha <approved-sha> --plan` prints the
same list with the immutable expected `sha256` of each module and of the unit
computed from git at that SHA, refuses to emit a plan while a precondition fails,
and reports `delivery_unit_wired` / `delivery_unit_matches_approved_sha` for the
*installed* unit: it re-parses that unit's `ExecStart` with the adapter's own
argparse, so an invocation the adapter would reject (the previous
`harness_image_delivery.py --auto` did exactly that and exited 2) can never be
reported ready.

## Why `--auto`, and what it does not do

A 120-second timer cannot know a merge SHA in advance. The adapter therefore
takes the exact pair from the unit's `EnvironmentFile`,
`/var/lib/harness-image-delivery/source-range.env` (`0600 root:root`):

```
HARNESS_BASE_SHA=<previous delivered main SHA>
HARNESS_SOURCE_SHA=<approved main SHA>
```

The operator (or the existing mechanism that advances the checkout) refreshes
that file when `main` moves. The adapter **does not reconstruct** the range: an
absent, partial or malformed file denies the cycle with `auto_source_range_missing`
or `invalid_base_sha`/`invalid_source_sha`, zero docker calls and zero Coolify
calls. There is no delivery baseline, no scheduler and no extra state store —
`--auto` only says where to read the two SHAs, and every service still needs its
own request, per-UUID grant, independent exact-SHA review and HMAC-verified
attestation bound to that exact SHA.

## Preconditions (all must be green before step 1)

- `harness-image-delivery.timer` and `harness-image-delivery.service` **inactive**
  (stopping the timer is the separately owned emergency task; coordinate, do not
  race it).
- The exact approved SHA is known and its CTO approval names that SHA.
- `/usr/local/libexec/harness_image_delivery.py` still exists and its `sha256` is
  recorded in the backup step (currently
  `3bc7234cd05139d9c3654b8976264eaf123de855a57e485435160d6745336ef5`).
- No delivery run in flight (`/var/lib/harness-image-delivery/delivery.lock`
  unheld) and no Coolify deployment running.
- `scripts/harness_install_preflight.py --sha <sha> --plan` exits 0 when its
  actual safety blockers are clear. Before installation, missing policy, key,
  runtime directory, source-range file and old unit replacement appear under
  `pending` (the plan creates or installs them). Any existing insecure file,
  running service, unauthorized principal or mismatched partially installed
  module is a hard `blocker` and suppresses the plan. After step 6, including
  source-range setup, require `ready: true` with empty `blockers` and `pending`. 
- `/var/lib/harness-image-delivery/checkout` is a clean git checkout of this
  repository that the operator advances to `main` before each cycle (or an
  existing scheduler does); `verify_source` refuses a dirty worktree or a
  foreign HEAD, so the build can only ever run on the reviewed tree.
- `/var/lib/harness-image-delivery/source-range.env` holds the exact
  `HARNESS_BASE_SHA` / `HARNESS_SOURCE_SHA` pair for the cycle to run. Without it
  the unit fails closed; it is operator input, not something this code derives.

## Steps

1. **Stop the timer and the oneshot service.**
   `systemctl stop harness-image-delivery.timer && systemctl stop harness-image-delivery.service`
   Read back `systemctl is-active` for both = `inactive`.
2. **Back up the hold-blind controller and the current unit.**
   First create the root-private backup directory:
   `install -o root -g root -m 0700 -d /var/lib/harness-image-delivery/backups`.
   Then run `install -o root -g root -m 0600 /usr/local/libexec/harness_image_delivery.py /var/lib/harness-image-delivery/backups/harness_image_delivery-<sha12>.py`
   `install -o root -g root -m 0600 /etc/systemd/system/harness-image-delivery.service /var/lib/harness-image-delivery/backups/harness-image-delivery.service-<sha12>.bak`
   `sha256sum` every file and record the digests in the issue.
3. **Stage the five reviewed modules and permanently disable the old executable path** from the exact approved SHA (after step 2 backups):
   `git -C <approved checkout> show <sha>:scripts/<module> | install -o root -g root -m 0644 /dev/stdin /usr/local/libexec/<module>`
   `git -C <approved checkout> show <sha>:scripts/harness_legacy_disabled.py | install -o root -g root -m 0755 /dev/stdin /usr/local/libexec/harness_image_delivery.py`
   Direct calls of the **old** controller must now exit 78 without Docker/Coolify, even if the old systemd unit is accidentally restored.
4. **Verify the five staged modules plus the old-path denial shim** against the expected digests printed by
   preflight (step 0). Do not verify the replacement systemd unit yet: it is
   deliberately installed in step 6. Any mismatch = stop and roll back.
5. **Install the policy and key** you authored: per-service fixed argv commands,
   `repo_root`, `out_dir`, `run_as_uid`/`run_as_gid` (never 0), key path. The
   attester refuses uid 0 test execution and any non-root-owned policy/key.
6. **Install the reviewed unit and reload systemd.**
   `git -C <approved checkout> show <sha>:ops/systemd/harness-image-delivery.service | install -o root -g root -m 0644 /dev/stdin /etc/systemd/system/harness-image-delivery.service`
   Verify the installed unit's SHA-256 against the digest from preflight,
   **before** `systemctl daemon-reload` or any future timer activation.
   `systemctl daemon-reload`
   `systemctl cat harness-image-delivery.service | sed -n '/^ExecStart=/p'` —
   verify `harness_native_delivery.py --mode deploy --auto`. Create the
   runtime directories it references:
   `install -o root -g root -m 0700 -d /var/lib/harness-image-delivery/checkout /var/lib/harness-image-delivery/gates /var/lib/harness-image-delivery/delivery`
   Then write the first cycle's source range (operator input, never generated by
   the controller or an agent):
   `printf 'HARNESS_BASE_SHA=%s\nHARNESS_SOURCE_SHA=%s\n' <previous-main> <approved-main> > /var/lib/harness-image-delivery/source-range.env`
   `chown root:root /var/lib/harness-image-delivery/source-range.env && chmod 0600 /var/lib/harness-image-delivery/source-range.env`.
   Only **now**, once the unit, policy, key, directories, range and old-path
   denial shim exist, rerun `scripts/harness_install_preflight.py --sha <sha>`
   and require `ready: true` with no `blockers` and no `pending`, especially
   `legacy_controller_disabled=true` and `delivery_unit_wired=true`.
7. **Negative canaries before re-enabling anything** (root, no secrets printed):
   - `python3 /usr/local/libexec/harness_image_delivery.py --auto` MUST exit 78 with
     `legacy_hold_blind_controller_disabled` and **zero** Docker/Coolify calls.
     If not, leave the timer disabled and mark installation FAIL.
   - `harness_delivery_controller.py --plan` on a **held** lane → `denied`,
     `release_lane_on_hold`, and **zero** docker build/push and zero Coolify
     PATCH/POST in the log.
   - unattested merge → `local_ci_attestation_missing`; wrong UUID →
     `coolify_uuid_mismatch`; stale attestation → `attestation_stale_source_sha`;
     expired/revoked grant → `grant_expired` / `grant_revoked`; a request for
     SHA A presented while promoting SHA B → `admission_source_sha_mismatch`.
   - a **forged** attestation that merely claims `signature_verified: true`, or a
     deploy run without `--attestation-key` → `attestation_signature_invalid` /
     `attestation_key_missing`, with zero docker and zero Coolify calls.
   - `harness_native_delivery.py --mode plan --auto` with the EnvironmentFile
     present → the intended range and decisions, with zero docker/Coolify calls;
     with the file removed → denied `auto_source_range_missing`, still zero calls.
   - Confirm the service that is currently running still runs its previous image
     digest (nothing was promoted by the denied attempts).
8. **Re-enable only after every negative canary denies**: start the timer, watch
   one cycle, confirm `--mode deploy` refuses an unapproved `main` change and
   that an authorized lane (approved SHA + attestation + per-UUID grant) promotes
   with digest/health readback recorded. Attested `local_ci` must appear in
   `multica-release-status --sha <sha>`.
9. **Rollback** if any of the above fails: stop the timer and service, restore
   the backed-up **unit only**, retaining the denial shim at the legacy executable
   path, then `systemctl daemon-reload`. **Leave the timer stopped**. Do NOT
   restore the old hold-blind executable to its old callable path. Record restored digests and verify
   `systemctl is-active harness-image-delivery.timer` remains `inactive`.
   A new production activation requires a separately approved safe controller.

## Rollback

1. `systemctl stop harness-image-delivery.timer`
2. `python3 /usr/local/libexec/harness_image_delivery.py --auto` MUST still deny with exit 78 (do **not** restore the unsafe backup to this path).
3. `install -o root -g root -m 0644 /var/lib/harness-image-delivery/backups/harness-image-delivery.service-<sha12>.bak /etc/systemd/system/harness-image-delivery.service`
4. `systemctl daemon-reload`
5. `systemctl is-active harness-image-delivery.timer` must report `inactive`.
6. Record restored digests and disabled timer state; keep the release lane `BLOCKED`.

The old controller is retained only in a **root-private, non-executable backup**
for forensics. Its original entrypoint remains the reviewed fail-closed shim,
including after restoring the old unit. A disabled timer alone is insufficient
protection against accidental manual invocation; the shim must remain in place.

## Explicit scoped release of an independently admitted MCP lane

When a reviewed main SHA changes several unrelated manifest resources, the
unattended timer MUST continue to deny a global batch that contains an
unimplemented transport (for example `apps/plasmic/` or `qdrant/`). Do not
silently skip those resources, forge a wider approval or mark the whole SHA
delivered.

An authorized root operator can instead invoke the existing controller with
`--service plasmic-mcp` and an **explicit** exact base/source SHA pair, after
the existing per-UUID request, independent head review, grant, root-owned HMAC
attestation and image digest are verified. Run `--mode plan` first and record
the `scope` and `pending_paths` fields. The result marker is
`ok_scoped`, **not** the global `ok`: downstream automation must never treat
this as a complete-main release. The pending paths are **not deployed** and
must remain open in the release ledger. Then use `--mode prepare` and
`--mode deploy` only under separately approved build/release grants.

This switch is intentionally incompatible with `--auto`; systemd is not
permitted to guess which of several held services was authorized. A missing
scoped service in the exact diff, or a missing/stale grant, fails closed before
any Docker or Coolify mutation.

## Immutable image and rollback acceptance

The transport MUST patch the Coolify Compose image using an exact immutable
`127.0.0.1:5000/harness-<service>@sha256:<64-hex>` reference, NEVER the
mutable `harness-<service>:<sha12>` tag. A pushed tag is only a build locator.
The root-owned local-CI attestation must bind to the **same digest** found in
the running image. A tag-only Compose deployment is an E2E FAIL even when its
repository SHA label happens to match.

Live image health MUST also be attributed to the actual Coolify Service UUID
using `docker ps --filter label=coolify.serviceUuid=<uuid>` together with the
expected image ancestor. A healthy container from another service, even if it
uses the identical image, is not evidence that this service was deployed.
Older unlabeled containers fail closed; confirm UUID labels on the approved
redeployment rather than guessing a healthy container from the whole host.

Rollback acceptance is likewise not a Coolify API POST 200/201: the controller
must read back the exact previous Compose bytes and independently verify live
healthy service state. On timeout, `rollback_failed` is the required verdict,
not a PASS, and the timer must remain disabled pending manual remediation.
Independent authenticated MCP positive/negative QA and safe recovery evidence
are additional requirements before a delivery issue becomes Done.

## Not claimed by the source change

- Nothing here is installed, started, or verified by an agent.
- The absence of `local_ci` in release status is expected until step 7 passes.
- A merged PR, green tests or an approved SHA are not production evidence; only
  the step 8 readback is.
- The checkout this unit builds from, and the `source-range.env` SHA pair, must
  be maintained by an operator or an existing scheduler; this change installs no
  fetcher, no new timer, no baseline state and no SHA reconstruction.

## Isolated CI Docker image retention (operator only)

The host already has the zis-ci-image-retention.service and timer, but they
were not tracked in this repository. Install these source files only from an
independently reviewed, approved SHA. This bounded cleanup targets isolated CI
daemons; it is not a production deployment or part of the release controller.

The service skips while any Runner.Worker process is active. It targets only
/run/zis-rootless-docker/docker.sock and /run/zis-ci-guest/docker.sock, pruning
images unused for at least 72 hours. The rootful production Docker socket,
application rollback images, containers and persistent volumes are outside
its command scope.

Before installing, record the current unit hashes and save root-owned backups:

    install -o root -g root -m 0700 -d /var/lib/zis-ci-image-retention/backups
    install -o root -g root -m 0600 /etc/systemd/system/zis-ci-image-retention.service /var/lib/zis-ci-image-retention/backups/service.before
    install -o root -g root -m 0600 /etc/systemd/system/zis-ci-image-retention.timer /var/lib/zis-ci-image-retention/backups/timer.before
    sha256sum /var/lib/zis-ci-image-retention/backups/service.before /var/lib/zis-ci-image-retention/backups/timer.before

Install from the approved checkout at the reviewed SHA, verify both installed
file hashes against that SHA, then reload and read back systemd:

    CHECKOUT=/var/lib/harness-image-delivery/checkout
    APPROVED_SHA=replace-with-reviewed-40-character-sha
    git -C "$CHECKOUT" show "$APPROVED_SHA:ops/systemd/zis-ci-image-retention.service" | install -o root -g root -m 0644 /dev/stdin /etc/systemd/system/zis-ci-image-retention.service
    git -C "$CHECKOUT" show "$APPROVED_SHA:ops/systemd/zis-ci-image-retention.timer" | install -o root -g root -m 0644 /dev/stdin /etc/systemd/system/zis-ci-image-retention.timer
    sha256sum /etc/systemd/system/zis-ci-image-retention.service /etc/systemd/system/zis-ci-image-retention.timer
    systemd-analyze verify /etc/systemd/system/zis-ci-image-retention.service /etc/systemd/system/zis-ci-image-retention.timer
    systemctl daemon-reload
    systemctl enable --now zis-ci-image-retention.timer
    systemctl cat zis-ci-image-retention.service zis-ci-image-retention.timer
    systemctl list-timers zis-ci-image-retention.timer

Rollback: stop and disable the timer, restore the two backups to their original
paths with owner root:root and mode 0644, run systemctl daemon-reload, then
verify the restored unit and timer. Do not invoke cleanup during rollback.
