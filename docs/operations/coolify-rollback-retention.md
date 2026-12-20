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
  every recorded `component_runtime_image_ids` entry.
- `coolify_native` pins the audited Coolify version/commit and requires
  `docker_images_to_keep_min >= 2`, application image retention enabled, no
  registry image name that displaces Compose repositories, and cleanup skipped
  during deployments.
- `native_rollback_list` and `retained_component_set` are `not_verified` or
  `verified`; a verified list needs an observed tag, timestamp and verifier, and
  a verified retained set additionally needs an idle deployment at verification
  and the exact recorded component IDs.
- `immutable_retrieval` is `not_verified` or `published`; published requires an
  existing publisher route and one immutable `@sha256` reference per component.
  A new publisher is not authorized.
- `git_rebuild_is_rollback` must be false, with a named owner and a measurable
  re-entry condition.

Current Opik state: `not_verified` for the native list, the retained set and
immutable retrieval. The recorded component and legacy rollback identities are
operator evidence from 2026-12-17; the 2026-12-20 operator readback reports them
absent from the production image store. They are history, not current proof.

## Read-only verification procedure

1. Confirm the application has no queued or running deployment.
2. With a COO/QA-scoped Coolify credential, `GET
   /api/v1/applications/mpmmvldtd18vko7ipxyapb6g/rollback-images`; record
   `current` and every tag. A tag alone is not a complete set.
3. On the production host, without pruning:

   ```bash
   docker images --no-trunc --format '{{.Repository}}#{{.Tag}}#{{.Digest}}#{{.ID}}' > /tmp/opik-inventory.txt
   python3 scripts/verify_rollback_components.py --inventory /tmp/opik-inventory.txt
   ```

   Add `--active-deployment <uuid>` if a deployment is running; the script then
   returns `deferred_active_deployment` instead of guessing. Compose creates
   `{uuid}-{service}` repositories; the verifier also accepts Coolify's
   `{uuid}_{service}` form, but always matches the exact recorded image ID.

4. Verdicts: `complete_exact` (all recorded IDs present), `git_rebuild` (a
   repository exists with another ID: rebuilt, not the artifact), `incomplete`
   (at least one repository missing), `deferred_active_deployment`.
5. If incomplete, restore the exact set from an existing immutable publication
   when one exists; otherwise rebuild from the recorded source SHA
   `061866f8fcb42ef4396c8e29e7fa12e751733ea4`, label it a rebuild and rerun
   positive and negative E2E before any rollback claim. Record the outcome in
   the lane contract.
6. Update only the evidence fields (`state`, `observed_tag`, `observed_at`,
   `verifier`, `deployment_state_at_verification`, `component_image_ids`) after
   an actual readback.

## Opik component identities (2026-12-17 readback)

| Component | Coolify service | Native image ID |
| --- | --- | --- |
| proxy | `proxy-candidate` | `sha256:4cbcf9cbe5bb481e87441ebdd0ba66da5d1655c32c7a00e46f2bc6f8cf73f3b5` |
| backend | `opik-mcp-candidate` | `sha256:ca32f91375d4343b9e259ef20d6400ee792b77804600827a89f4681248227b28` |
| access guard | `access-guard-candidate` | `sha256:2a9ec6860bac2bfafbca031b57b938559de9d99438b7c900278ce185769987d0` |

Legacy rollback service `egasedqaofxnzcqppuxi805h`: proxy
`sha256:7fc0fb4a...`, backend `sha256:e00739ac...`, access guard
`sha256:06725960...` (full values in `ops/release-lanes.json`).

## Not claimed

Live retention settings, the actual current image store and native rollback
availability. Reading them needs the production Coolify credential and the
production Docker socket, neither of which is scoped to this source task. The
contract records that as `not_verified`; a release or QA stage with those
credentials owns the readback.
