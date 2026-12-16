# Native image-only Coolify service promotion

Owner: Harness Engineer (source templates). Release authority: COO under the
existing ZARI-382 gate. These files are **templates and a procedure**, not a
release authorization, a deployment receipt or a controller.

## Why the raw Compose matters

Coolify 4.7.5 service resources parse their runtime definition from
`docker_compose_raw`. Patching only a sub-application image leaves the raw
Compose stale, and the next service start rebuilds from that stale raw text.
A `pull_policy: never` on the stale definition also prevents the pinned image
from being fetched, which caused a production outage. The operator has already
reconciled the live configuration; these templates preserve that reconciled,
non-secret shape with `pull_policy: missing`.

## Templates

| Service | Coolify service UUID | Template |
| --- | --- | --- |
| `emailens-mcp` | `16qnapdkj0qqqmeokepdechk` | `ops/coolify/emailens-mcp.compose.yaml` |
| `plasmic-mcp` | `a6ci2beifbinzckfnneiqnjd` | `ops/coolify/plasmic-mcp.compose.yaml` |
| `supabase-mcp` | `tjit4c8m0kjh8brkmdhyvkde` | `ops/coolify/supabase-mcp.compose.yaml` |
| `ubuntu-mcp` | `lcnjb3vreec7saihkhan6akh` | `ops/coolify/ubuntu-mcp.compose.yaml` |
| `mantic-mcp` | `bioufw4uxwuhmr51ueyahf0u` | `ops/coolify/mantic-mcp.compose.yaml` |
| `playwright-mcp` | `9e4fzsodixl4qzzap4zg0ntp` | `ops/coolify/playwright-mcp.compose.yaml` |

The machine-readable mapping is `ops/coolify/image-services.json`. UUIDs also
appear in `ops/release-lanes.json`; that file remains the release contract.

`labels:` is empty in the live definitions for emailens, plasmic and mantic
(YAML null) and is preserved verbatim. The Docker Compose CLI rejects a null
`labels` value, while Coolify accepted this live raw. If Coolify's readback
rejects it, use `labels: {}` - semantically identical - and re-read
raw/rendered agreement before starting.

## Secret handling

Every environment value is either a Coolify variable reference (`${NAME}`) or a
non-secret literal already present in the live definition. **Never** commit a
secret value, token or password to these files. Coolify resolves the references
from the service environment at runtime. If a new secret is needed, add it in
Coolify, not here.

## Promotion procedure (COO, one exact target at a time)

Prerequisite: the existing release gate is satisfied for the exact target and
image - approved PR head, trusted required CI, independent fresh review,
COO-scoped authorization, current HOLD clearance, immutable local-registry
digest, rollback identity. Missing evidence fails closed; do not start.

1. Resolve the target UUID from `ops/release-lanes.json` and the template from
   `ops/coolify/image-services.json`. Do not promote an unrelated service.
2. Read the current service: `GET /api/v1/services/{uuid}`. Save the previous
   `docker_compose_raw` and running image digest as the rollback record.
3. Replace `__APPROVED_IMAGE__` with the exact approved local-registry
   `image@sha256:...`. Never use a floating tag, `latest` or a GHCR reference
   the Coolify host cannot pull.
4. `PATCH /api/v1/services/{uuid}` with the rendered `docker_compose_raw`.
   Preserve all other settings, source type and environment references.
5. Read back `GET /api/v1/services/{uuid}` and verify raw/rendered agreement:
   same service name, image digest, `pull_policy: missing`, networks, volumes,
   ports and environment reference names.
6. Only then start the native service and verify the actual running image
   digest, health and authenticated MCP positive/negative behavior. A green
   build or HTTP 200 alone is not acceptance.
7. On any failure, restore the saved `docker_compose_raw` and previous image,
   then verify real availability - not only Docker's health flag.

Do not add a new token, controller, scheduler, workflow or blanket deployment
for this path. The existing native Coolify API and the existing scoped COO
credential are the mechanism.
