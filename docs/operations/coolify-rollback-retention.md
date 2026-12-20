# Coolify rollback retention for native Compose releases

Scope: what Coolify 4.7.5 actually retains for a multi-component Git-backed
Compose application, why a tag in the rollback list is not a rollback set, and
the source-managed contract Harness uses to record and verify one. Applies to
the native Git migration lanes in `ops/release-lanes.json`; today the only
multi-component lane is Opik MCP (`mpmmvldtd18vko7ipxyapb6g`).

## Upstream evidence

- Coolify 4.7.5, commit `378ce3735c4522ebb6b68e93b909b0511f278763`.
- `app/Actions/Server/CleanupDocker.php` (`cleanupApplicationImages`, generic prune).
- `app/Jobs/ApplicationDeploymentJob.php` (Compose project and image naming).
- The rollback-images action behind `GET /api/v1/applications/{uuid}/rollback-images`.
- Later 4.7.13 readback: the rollback list gained `repo@digest` entries and short
  image-ID matching, and stopped showing preview `pr-` tags. 4.7.5 lacks that
  matching, which makes its list even weaker evidence.

No upstream file is modified by Harness.

## What 4.7.5 does

1. Compose build images are named `{application_uuid}-{service}:{commit}`:
   Compose v2 uses `-` as separator and the project name is the application
   UUID. Coolify's own code and rollback endpoint use
   `{application_uuid}_{service}` (underscore) - a Coolify-side assumption,
   not the Docker repository name.
2. Per-application cleanup uses the application repository
   (`docker_registry_image_name` when set, otherwise the UUID), groups local
   images by repository and keeps `docker_images_to_keep` (default 2; 0 when the
   server setting `disable_application_image_retention` is on) newest non-current
   images per repository, plus images referenced by any container.
3. Generic prune removes dangling images and then every unused image except
   repositories matching the application repositories, the current helper image
   and images labeled `coolify.managed=true`. `docker rmi` without `-f` keeps
   images used by containers.
4. Cleanup is skipped for an application with a queued or running deployment.
5. The rollback list for a Compose application queries the exact
   `{application_uuid}_{service}` repositories (Coolify's underscore form) from
   its Compose file and deduplicates by tag. Registry-deployment fallback does
   not apply to Compose.

## Why the ZARI-576 receipt was not rollback proof

- Retention is per component repository, not per deployment set. A component
  rebuilt more often than its siblings leaves skewed tags, so even N=2 does not
  guarantee that one complete previous set survives.
- The rollback endpoint lists tags. One surviving component makes a tag appear;
  a missing sibling is invisible.
- Setting `docker_registry_image_name` would make retention and prune protect a
  different repository name while the Compose images stay `{uuid}-{service}`.
- Legacy Coolify *service* images are not application images and fall outside
  application retention. They survive only through container references or the
  `coolify.managed` label.
- Rebuilding the same commit re-tags the same `{uuid}-{service}:{commit}`; the
  displaced image becomes dangling and `docker image prune -f` removes it. A
  Git rebuild is a new artifact with a new digest, never the original immutable
  artifact, even from the same source SHA.
- Mutable base tags (`python:3.13-slim-bookworm`, `python:3.12-slim`,
  `nginx:alpine`) make rebuilds non-reproducible. They are digest-pinned in the
  Opik source roots for that reason.

## Canonical contract

Each multi-component migration row in `ops/release-lanes.json` carries
`rollback_artifact_contract`, validated fail-closed by
`scripts/check-release-lanes.py`:

- `complete_component_set` and `component_coolify_service_names` must cover
  every component of both the recorded current runtime
  (`component_runtime_image_ids`) and the previous release.
- `previous_release` is the only rollback target: its `native_tag`,
  `deployment_id` and `component_image_ids` are complete and valid, every
  component ID differs from the current runtime ID, the tag is not the current
  source SHA and the deployment is not the current deployment.
- `coolify_native` pins the audited Coolify version/commit and requires
  `docker_images_to_keep_min >= 2`, application image retention enabled, no
  registry image name that displaces Compose repositories, and cleanup skipped
  during deployments.
- `native_rollback_list` and `retained_component_set` are `not_verified` or
  `verified`. A verified list records the native `current_tag`, the
  `observed_tag` (which must be `previous_release.native_tag`, never
  `current_tag`), the observation time and verifier. A verified retained set
  additionally requires an idle deployment at verification and exactly
  `previous_release.component_image_ids`; the current runtime identities are
  never accepted as the retained set.
- `immutable_retrieval` is `not_verified` or `published`; published requires an
  existing publisher route and one immutable `@sha256` reference per component.
  A new publisher is not authorized.
- `git_rebuild_is_rollback` must be false, with a named owner and a measurable
  re-entry condition. The legacy image service stays a separate rollback
  identity (`legacy_rollback_service_uuid`, `legacy_rollback_state` and the
  row's `component_rollback_image_ids`), never merged into the native previous
  set.

Current Opik state (2026-12-20T14:21Z readback, application idle): the running
release is `4aca2e36236e33a7d629bd42126ce0946f81d824` /
`xu7espoiqfekjeexkjzewas7`; the previous native tag
`2f2939276cb149220a1bdad866959cc9e7eca47d`
(`vioceun55l55ri8eziwidlvs`) still has all three components, so the native list
and retained set are `verified`. The authorized connector read passed via Caddy
and an anonymous `initialize` returned 401. The 061866 component set and the
legacy proxy artifacts remain unavailable and are not restored:
`legacy_rollback_state` and `immutable_retrieval` stay `not_verified`, and the
legacy service lane stays on HOLD.

## Read-only verification procedure

1. Confirm the application has no queued or running deployment.
2. With a COO/QA-scoped Coolify credential, `GET
   /api/v1/applications/mpmmvldtd18vko7ipxyapb6g/rollback-images`; record
   `current` and every tag. The previous tag must be a non-current entry equal
   to `previous_release.native_tag`; a list showing only the current tag is not
   rollback proof.
3. On the production host, without pruning:

   ```bash
   docker images --no-trunc --format '{{.Repository}}#{{.Tag}}#{{.Digest}}#{{.ID}}' > /tmp/opik-inventory.txt
   python3 scripts/verify_rollback_components.py --inventory /tmp/opik-inventory.txt \
     --native-rollback-tag <previous tag from step 2>
   ```

   Add `--active-deployment <uuid>` if a deployment is running; the script then
   returns `deferred_active_deployment` instead of guessing. Compose creates
   `{uuid}-{service}` repositories; the verifier also accepts Coolify's
   `{uuid}_{service}` form, but matches each component independently against
   `previous_release.component_image_ids` and requires the native previous tag
   on every one.

4. Verdicts: `complete_previous_exact` (all previous IDs present under the
   native previous tag), `stale_evidence` (a previous ID exists only under
   another tag), `mixed_tags` (some components at the previous tag, others at
   the current one), `current_only` (the inventory only shows the current
   release), `wrong_ids` (the native tag carries other IDs), `git_rebuild` (a
   repository exists with another ID: rebuilt, not the artifact), `incomplete`
   (at least one repository missing), `missing_native_previous_tag` (no tag
   supplied or it does not match the contract) and
   `deferred_active_deployment`.
5. If incomplete, restore the exact set from an existing immutable publication
   when one exists; otherwise rebuild from the recorded source, label it a
   rebuild and rerun positive and negative E2E before any rollback claim.
   Record the outcome in the lane contract.
6. Update only the evidence fields (`state`, `current_tag`, `observed_tag`,
   `observed_at`, `verifier`, `deployment_state_at_verification`,
   `component_image_ids`) after an actual readback.

## Opik component identities (2026-12-20 readback)

| Set | Component | Coolify service | Native image ID |
| --- | --- | --- | --- |
| current `4aca2e36...` | proxy | `proxy-candidate` | `sha256:d43051a1803966964cf86d749413f3f6f1c39c3eadf31fa27befac0c75ad31cd` |
| current | backend | `opik-mcp-candidate` | `sha256:2e9e38cc288dacc263df915bd1fca47552da455abffe4ad94a2f8e67937fcde7` |
| current | access guard | `access-guard-candidate` | `sha256:0db86e34a67a4f330552edd48ebee59012c974608ec7a7cdf45df845c68fa0ad` |
| previous `2f2939...` | proxy | `proxy-candidate` | `sha256:70e4e5f9ef5cd1bf7a30d0ce0abe7bfc0ccea88893caa9126db096e65637e0e0` |
| previous | backend | `opik-mcp-candidate` | `sha256:d8dc529283d50165f55ea572c06d1ac40baa0efbf25c204bbf18b631e78133df` |
| previous | access guard | `access-guard-candidate` | `sha256:b6ea28ed5bc647ad7e68a31d1f552012cfeab1ef5af6db2afeaae0250e807b3c` |
| legacy `egasedqa...` | proxy/backend/guard | separate service | `7fc0fb4a...` / `e00739ac...` / `06725960...` (unavailable) |

The legacy image service is not the native previous deployment; its identities
stay in the row's `component_rollback_image_ids`.

## Not claimed

This source task did not re-read live retention settings, the image store or
native rollback availability. The recorded receipt is owner-authorized
operator evidence; the release or QA stage with the production Coolify
credential and Docker socket owns independent re-verification.
