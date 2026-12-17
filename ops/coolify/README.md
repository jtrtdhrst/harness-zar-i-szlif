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

## Intake from the trusted-main publisher

`.github/workflows/mcp-images-ghcr.yml` builds only the changed source-owned MCP
roots on trusted `main`, pushes the immutable image to GHCR and the loopback
registry, and emits `release.json` with `release_authorized: false`. That
artifact is evidence, never permission.

`scripts/mcp_image_release_intake.py` is the reviewed bridge between that
publication and this promotion procedure. For one service it:

- accepts only an entry whose release route is `coolify_auto_main_digest`,
  whose state is `auto_main`, whose UUID matches this file's mapping and whose
  reviewed template exists;
- requires the publisher evidence to name this repository, this service, the
  exact merged main SHA and source root, and one immutable digest shared by the
  GHCR and loopback consumers;
- binds the independent CHO approval to the reviewed PR head, refuses
  self-review, renders only the reviewed template and emits the exact per-UUID
  Coolify `GET`/`PATCH`/`POST` operations plus the rollback identity to capture;
- writes the per-UUID admission request consumed by
  `scripts/harness_release_admission.py`, and can check it against a supplied
  root-owned grant and signed attestation.

It never deploys, reads no credential and issues no grant or attestation. The
plan it writes is `release_authorized: false` until the existing gate admits it
with a live per-UUID grant and an HMAC-verified root-owned attestation.

Current execution-identity state (2026-12-17 audit): the Coolify API on the
production host accepts only a credential; the only copies are root-owned
(`/root/coolify-secrets/coolify_api_token` for the delivery unit) or held by
the COO's scoped runtime. The Harness GitHub Actions runner runs as the
unprivileged `actions-zis` user and has no Coolify credential, and the
reviewed `harness-image-delivery` unit/timer is not installed
(`/var/lib/harness-image-delivery` does not exist). An unattended promotion is
therefore NOT claimed: it requires the operator to install the reviewed unit
with its root-owned policy/key, and the COO to issue the per-UUID grant for the
exact merged SHA. Moving the Coolify token into GitHub Actions would be a
credential transfer and is not an acceptable substitute.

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
2. Read the current service: `GET /api/v1/services/{uuid}`. The existing scoped
   COO credential has no `read:sensitive`, so this response can omit
   `docker_compose_raw`. An omitted raw Compose is an expected credential
   limitation, not an empty definition, and must never be patched over.
   Record the visible live shape that the response does expose (service name,
   current running image digest, `pull_policy`, networks, ports, published
   environment reference names) and abort on any drift from the reviewed
   template for that UUID. The rollback record is the prior actual running
   image digest plus the versioned non-secret template from this repository
   rendered with that digest.
3. Replace `__APPROVED_IMAGE__` with the exact approved local-registry
   `image@sha256:...`. Never use a floating tag, `latest` or a GHCR reference
   the Coolify host cannot pull.
4. `PATCH /api/v1/services/{uuid}` with the rendered `docker_compose_raw`.
   Preserve all other settings, source type and environment references. Send
   only the reviewed template for the exact target.
5. Read back `GET /api/v1/services/{uuid}` and compare the visible live shape
   with the rendered template: same service name, image digest,
   `pull_policy: missing`, networks, volumes, ports and environment reference
   names. If the credential can read `docker_compose_raw`, verify raw/rendered
   agreement too; otherwise record raw readback as NOT_VERIFIED and abort on
   any visible mismatch.
6. Only then start the native service and verify the actual running image
   digest, health and authenticated MCP positive/negative behavior. A green
   build or HTTP 200 alone is not acceptance.
7. On any failure, restore the rollback record: PATCH the versioned template
   rendered with the previous running digest (the saved `docker_compose_raw`
   is not available to this credential) and abort if the visible live shape
   drifted instead of overwriting it. Then verify real availability - not only
   Docker's health flag.

Do not add a new token, controller, scheduler, workflow or blanket deployment
for this path. The existing native Coolify API and the existing scoped COO
credential are the mechanism.
