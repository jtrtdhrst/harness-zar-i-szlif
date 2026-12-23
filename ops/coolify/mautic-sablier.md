# Mautic Sablier on-demand activation (ZARI-721)

Source-controlled contract for putting the **Mautic web** container behind the
existing Sablier instance. This repository does not own the Mautic Compose: it
lives on the Coolify host at
`/data/coolify/services/8byf8qjxdixpwp7lsnr8zpto/docker-compose.yml`. The
contract therefore validates and patches the live definition instead of
reconstructing it.

**Status: source contract ready, live activation NOT performed.** The live
write needs the Coolify operator path and is verified by QA afterwards.

## Verified live structure (operator readback)

| Item | Value |
| --- | --- |
| Coolify service | `8byf8qjxdixpwp7lsnr8zpto` (`mautic`) |
| Services | `web`, `db`, `worker`, `cron` (only `web` and `db` running) |
| Sablier labels | none |
| Volumes | six external `mautic-prod-{config,db,logs,media,media-files,media-images}` under the retired `tknr3lq7m6qhgdak6tqzmawg_` prefix |
| Network | existing `8byf8qjxdixpwp7lsnr8zpto` |
| Sablier | `sablier-ra0iy2xs7abgms1r0phx4iqg`, `--provider.auto-stop-externally-started=true` |

## Activation values

- Labels on `web` only: `sablier.enable=true`, `sablier.group=mautic-on-demand`.
- Wake route (`ops/caddy/mautic-sablier-on-demand.caddyfile`): Sablier blocking
  strategy, same group, `session_duration=30m`, `timeout=45s`. 30m exceeds
  Mautic's PHP `max_execution_time` (300s default) plus margin.

## Queue safety

- `db`, `worker` and `cron` are never labeled. Sablier must never stop queue
  processing or scheduled work because HTTP was idle.
- `web` must be a pure HTTP role: the contract refuses a web service whose
  `DOCKER_MAUTIC_ROLE` is not `mautic_web`, whose command runs a messenger
  consumer or Mautic cron/campaign command, or which lacks a readiness
  healthcheck.
- Do not start `worker`/`cron` as part of this change: with pending campaigns
  they could process queued marketing mail. No campaign activation and no email
  sends. The existing worker/cron state stays as found.
- The database and its volume stay always on; Mautic data cannot be lost by a
  web-container sleep.

## Order of operations (mandatory)

Sablier's `auto-stop-externally-started=true` means `sablier.enable=true` is an
active stop opt-in. **The wake route must exist and be verified before the
labels are enabled**, otherwise the web container stops after the session and
nothing wakes it.

1. Read the live Compose (operator, Coolify host).
2. `python3 scripts/mautic_sablier_activation.py <live-compose> --check` - must
   print `ready for activation`.
3. Merge the route snippet into the Mautic site block of the live Caddyfile
   (replace `<sablier-upstream>` and `<mautic-web-upstream>` with the live
   values), validate with the running Caddy image and reload. Verify an
   authenticated Mautic request while the container is running.
4. With the route verified:
   `python3 scripts/mautic_sablier_activation.py <live-compose> --wake-route-verified --diff`
   and confirm the only change is the two `web` label lines.
5. Back up the live Compose, apply the activated file as the Coolify
   `docker_compose_raw`, restart the `web` container only.
6. Verify: cold start (request while stopped wakes and returns), warm request,
   concurrent first requests, idle stop after the session, second wake,
   `worker`/`cron`/`db` state unchanged, no outbound mail.
7. Rollback: restore the backed-up Compose, restart `web`, verify an
   authenticated request. Do not patch live containers by hand.

## Remaining operator inputs

- Coolify write authority for the Mautic service (currently not available to
  Harness Engineer; `harness-scoped-mcp` is scoped to Product UUIDs only).
- The live Mautic site address and Sablier Docker upstream for the Caddy route.

## Tests

`python3 -m unittest discover -s scripts -p 'test_mautic_sablier_activation.py' -v`

The tests use a synthetic definition with the verified structure; they prove
web-only labeling, idempotency, preservation of every other field, and
fail-closed rejection on service, volume, network, label, queue-role and
healthcheck drift. No secret is read or written.
