# ZARI-240 — native GitHub-to-Coolify delivery reliability audit

Date: 2026-11-28. Evidence: public GitHub Actions runs, live production-host
systemd inventory, Coolify PostgreSQL read-only queries, Docker runtime/image
inspection, HTTPS production release endpoint. This document records observations,
not retroactive approval of releases.

## Observed working path

* GitHub App webhooks reach native Coolify Git-backed applications. The
  `application_deployment_queues` entries have `is_webhook=true` for
  `zar-i-szlif-web`, `github-ops-mcp`, `multica-mcp`, and Git-backed
  candidates. GitHub `main` pushes therefore can trigger real deploys.
* `zar-i-szlif-web` has native auto-deploy enabled and successfully served
  `/__release.json` with commit
  `1072c128bed610816ca4c32296002b4a2425d759`, matching
  `jtrtdhrst/zar-i-szlif/main`. GitHub run 46149508674 passed the production
  exact-SHA and `/healthz` E2E job.
* Harness `Native GitHub delivery E2E` only validates repository checkout and
  files. A successful run is NOT a Coolify production deployment receipt.
* `mcp-images-ghcr.yml` and `owned-runtime-images-ghcr.yml` build/attest
  exact-main OCI artifacts and explicitly emit
  `release_authorized=false`/`production_verified=false`. They do NOT
  promote those artifacts into image-only Coolify Compose services.

## Proven failure modes

1. **Stale controller contract.** `harness-image-delivery.timer`,
   `harness-image-delivery.service` and
   `/usr/local/libexec/harness_native_delivery.py` do not exist on the
   current VPS. The 2026-11-20 runbook describes historical design; there is
   no timer-triggered release to rely on. Do not add another controller.
2. **Failed native candidate health gates.** Coolify webhook deployments
   677 (`coolify-mcp`), 670 (`emailens-mcp`), 668
   (`ubuntu-mcp`), 666 (`supabase-mcp`) ended `failed`;
   the rollout logs include `New container is not healthy, rolling back`.
   Docker image inspection proved the candidate `emailens-mcp` and
   `ubuntu-mcp` runtime stages did not contain either `curl` or `wget`;
   Coolify's configured native health checks require an HTTP client.
   This PR installs `curl` in those two owned images and adds an image-level
   CI regression. It does NOT claim to repair the independent Coolify-MCP
   or Supabase candidates.
3. **Source-to-production gap for Compose images.** The running Compose MCP
   instances may use local registry tags/third-party images, independently
   of the GHCR artifacts built after merge. There is no observed automatic
   exact-digest promotion for all such services. Do not infer release success
   from an available image, a healthy old container, or an unused candidate.
4. **Partial service routing.** Native Coolify `is_auto_deploy_enabled`
   varies by application. For example, production `hermes-gateway` was
   disabled, while `github-ops-mcp`, `multica-mcp`,
   `zar-i-szlif-mcp-host` and `zar-i-szlif-web` were enabled.
   This may reflect service-specific policy; do not blanket-enable resources
   without source identity, authorization and a functional E2E contract.

## Post-merge execution evidence (same-day retest)

* Squash merge of PR #277 produced Harness main SHA
  `d197db4f5af0ea6a80a8efee63de57740f5daa11`.
* Native GitHub main workflow 46160789712 passed and published/attested
  both Emailens and Ubuntu MCP OCI images. That success did not promote the
  image-only Compose production instances.
* Native Coolify GitHub webhook **did** trigger the relevant Git-backed
  candidates at the same exact SHA: deployment #678 Ubuntu and #679 Emailens.
  Both rolled back, proving the trigger works while readiness is still blocked.
* Ubuntu #678: startup `ENOENT` opening
  `/bridge-config/bridge-bearer-token`. Its Coolify candidate has zero
  persisted storages; the candidate must receive an independent, protected
  file mount before it can start. Do not copy a production token into staging.
* Emailens #679: startup refuses to serve without
  `EMAILENS_BRIDGE_TOKEN`. Configure a dedicated protected candidate
  environment value. Do not replace it with an empty token or disable auth.
* Trusted-main `Release Lanes Policy` run 46160789645 failed because the
  newly introduced PR-only health image workflow was absent from the narrow
  `test_non_mcp_build_guard.py` inventory. Correct this in the owned guard
  and execute it at required PR baseline rather than weakening the policy.
* These are distinct lifecycle states: image build **PASS**;
  webhook dispatch **PASS**; authenticated candidate startup **FAIL**;
  service promotion and production MCP functional E2E **NOT VERIFIED**.

## Acceptance contract

* PR/head: changed service root selected, validations green, merge to trusted
  `main` with exact reviewed source revision.
* Build: only changed source-owned roots; image provenance and immutable digest
  bound to the exact merged `main` SHA.
* Deploy: native Coolify webhook on the intended Git-backed application,
  or authorized image digest promotion for image-only Compose resources.
  No independent custom timer/controller.
* Verify: Coolify deployment reaches `finished`, the live container
  serves the expected SHA or is inspected for the expected OCI digest;
  health endpoint and MCP initialize/tools-list/authorized action/unauthorized
  denial tests succeed. Retain rollback revision/digest.
* Final task state: `Done` only after the production evidence above. On
  failure, retain previous production and report the exact failed stage.

## Directly traceable evidence

* Product production E2E: https://github.com/jtrtdhrst/zar-i-szlif/actions/runs/46149508674
* Harness native checkout E2E: `.github/workflows/native-git-delivery-e2e.yml`
* OCI publisher: `.github/workflows/mcp-images-ghcr.yml`
* RepoWise candidate decision:
  `3a133d60d98e9c68e5d1a8f5100b1cbf`
* Next verification: merge this source change through required checks,
  independently observe new Coolify webhook deployments for emailens/ubuntu,
  verify both become healthy AND pass functional MCP E2E; do not promote the
  candidates to production routing on health checks alone.
