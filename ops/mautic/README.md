# Mautic 7.3.0 source candidate

This directory contains a local-only build contract and a fail-closed queue lifecycle policy for Coolify service `8byf8qjxdixpwp7lsnr8zpto`. It does not change or replace the live Coolify service definition, its six existing volumes, credentials, database, or gateway configuration.

## Reproducible image candidate

`build.json` pins the official `mautic/docker-mautic` recipe to commit `78ddcb1463d61e431202c651a3f316786de95d16`, sets the upstream-supported `MAUTIC_VERSION=7.3.0` and Apache flavour, and pins the PHP 8.3 Bookworm base to the recorded OCI index digest and linux/amd64 child digest. The recipe at that commit accepts `BASE_TAG`, `MAUTIC_VERSION`, and `FLAVOUR` build arguments; it uses Composer's `mautic/recommended-project` package and its own upstream build steps. No upstream source is copied or modified here.

Run `bash ops/mautic/build-image.sh` from the repository root (or run the script by path). It performs a local `buildx --load`, never pushes an image, then starts the built image with no network, a read-only root filesystem, no added capabilities, and no environment/credential files to check `bin/console --version` for exactly 7.3.0. Building requires network access to the pinned public Git and package/base registries; the post-build version check is egress-disabled. A successful local build is not release or deployment authorization.

## Queue-safe lifecycle policy

- Keep MariaDB, worker, and cron available. HTTP inactivity is never a reason to stop them; queued messages, campaign jobs, scheduled work, and webhook ingress require independent liveness.
- Preserve all six existing persistent volume mounts and current configuration. Do not apply a fresh stack definition or migration to production from this source candidate.
- Web-only Sablier sleep is **not activated** here. The repository's Sablier runbook documents that `sablier.enable=true` is an active stop opt-in and that no Mautic-specific authenticated cold-wake path/private-caller proof is recorded. Enable it only after the owning gateway work is independently reviewed and the real user-facing/private ingress, auth, concurrent cold requests, session duration, and in-flight calls pass the service-specific gate. Shared gateway paths are outside this issue's `ops/mautic/**` authorization.

## Safe validation boundary

`python3 -m unittest ops.mautic.test_contract -v` checks the lock, build command and lifecycle invariants without contacting production. The optional image smoke test is designed to make no SMTP/webhook calls: it has no network, production credentials, campaign activation, webhook delivery, or customer mutation. Do not point these tests at production data or the live Coolify service. Database migration/restore, queue durability, authenticated cold wake, rollback, deployment and live functionality remain separate gated acceptance work; none is claimed by this source-only candidate.

The current `PR baseline` required workflow does not select this new root for an image build or execute this directory's unit tests. Run the focused test command above for source review; do not treat a green baseline check as proof that this candidate image built. Any change to shared build-root inventory or CI selectors is outside this issue's `ops/mautic/**` source authorization and must go through its canonical owner before promotion.
