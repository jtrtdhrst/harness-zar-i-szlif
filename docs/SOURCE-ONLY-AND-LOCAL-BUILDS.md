# Source-only folders and production image builds

Policy (2026-11-09): retain non-MCP sources in this repository for agent context and historical reference. Source presence does **not** authorize a Docker build, deployment, or Cloudify/Coolify service creation.

## Two distinct operations

1. **Validation**: lint and unit tests may run on scoped source changes; no Docker image build for source-only folders.
2. **Promotion**: for an actively deployed application, build an immutable image **on the self-hosted build runner** after the reviewed source SHA passes CI. Push the immutable image to a registry, then configure Coolify to pull **that exact digest**. Production must not git-clone and build source independently. Confirm running digest, health, endpoint and rollback before success.

Until a registered, online self-hosted runner and registry publication are verified, **do not** change the live production application's source mode to an image mode: that would interrupt existing releases. No claim that the runner or image release is currently operational.

## Classification

Source-only (no automatic image builds solely because they are in Git): `comfy/`, `plasmic/`, `supabase/`, `mautic/`, `opik/`, `paperclip/`, `cloudflare-ingress/`, `shared-ingress/`, `_archive/`, `kod-aplikacji/`, `kod-mcp/`, `docs/`.

Standalone MCP sources (`*-mcp/`) are independently eligible for narrowly scoped CI builds **only after** deployed-resource source binding and release policy verification. `integrations/hermes-paperclip/gateway/`, `integrations/*-overlay/`, `opik-run-enricher/` and `mcp-edge/` are explicit non-MCP or infrastructure exceptions: build only for a specifically approved active runtime, not on every repository push. Never classify by string matching alone when a manifest declares a special case.

Coolify Git-backed source references kept for bootstrap or navigation tooling are not application release targets; automatic deployment must be disabled for them. Retired RepoWise bootstrap references are not active policy and must not be reintroduced.

## Production acceptance criteria

Reviewed commit SHA -> runner-built image digest -> immutable registry artifact -> image-only Coolify deployment -> verified runtime image digest, health/readback, rollback image retained. An image built directly by Coolify from Git **fails** this new local-build-only target even if it serves traffic.

No unrelated source-only path change may trigger an image build, nor can an MCP-only change rebuild non-MCP sources. Tests may still run without building images.

## Native image-only Coolify service promotion (ZARI-551)

For image-only Coolify **service** resources, the runtime definition is the
service's `docker_compose_raw`, not only the sub-application image field.
Coolify 4.7.5 re-renders from that raw Compose on start. Patching only the
image leaves raw stale, and a stale `pull_policy: never` prevents fetching the
pinned image - the demonstrated production outage cause. The operator has
reconciled the live configuration.

Non-secret templates for the six existing services are in `ops/coolify/`,
mapped by `ops/coolify/image-services.json` to their exact UUIDs (also in
`ops/release-lanes.json`). The reviewed procedure is `ops/coolify/README.md`:
resolve one authorized UUID, keep the previous raw Compose and running digest
as rollback identity, render `__APPROVED_IMAGE__` with the exact approved
`127.0.0.1:5000/harness-<service>@sha256:...`, PATCH `docker_compose_raw`,
read back raw/rendered agreement (`pull_policy: missing`, image, networks,
volumes, ports, environment reference names), and only then start and verify
the running digest, health and authenticated MCP positive/negative behavior.
Never commit secret values; environment entries stay Coolify variable
references.

This is the existing native release path, not a new controller: no new token,
scheduler, workflow, migration or blanket deployment. A green OCI build, a
successful PATCH or HTTP 200 is not release acceptance. The existing ZARI-382
gate, per-target authorization, HOLDs, independent review and Production QA
still apply, and unaffected services are not deployed.

## Authorized native Git migration of the six image-only MCP services (ZARI-562)

Owner authorization on 2026-12-17 approves moving the six image-only MCP
services to their named native Git-backed Coolify applications on canonical
`jtrtdhrst/harness-zar-i-szlif@main`. All six cutovers are verified live:
`ops/release-lanes.json` records exactly one `native_git_migrations` row per
service with the live Git-backed application UUID as production, the original
image service UUID preserved as rollback, the exact source root, Dockerfile and
watch path, the reviewed non-secret template that records the per-service
configuration, volumes, ingress and authentication references to preserve, and
the verified cutover evidence (source SHA, running image ID, deployment ID,
rollback image ID where recorded, authenticated-positive and anonymous-negative
results, and COO/QA acceptance).

`check-release-lanes.py` pins that evidence per target and refuses a missing or
duplicated production target, a production/rollback UUID swap, source, digest,
deployment or rollback-image drift, stale evidence, source or branch drift,
widened watch paths, an unapproved state flip, or an `auto_main_authorized`
flag without exact positive evidence and COO plus QA acceptance.

The original image services are now held as `rollback_only` with
`promotion_state: hold` and `auto_deploy_expected: false`, so the legacy image
lane can never promote onto the rollback identity. The migration row is the
single record of the active Git target: `auto_main_authorized` records the
COO's per-target authorization and `promotion_state` is the activation state.
The 2026-12-17 per-target QA evidence review marks all six targets eligible
(Supabase accepted on the independently confirmed HS256 middleware contract;
Playwright internal-only), so all six are authorized. After the operator
enabled each native push trigger through the native Coolify API and read back
`true` for all six (container identities unchanged), the six rows are
reconciled to `auto_main` / `auto_deploy_expected: true`; the checker still
accepts a return to `hold` with the trigger expectation off, so a safe
rollback is never rejected. The original production services, their
configuration, volumes, ingress, authentication and rollback identity stay
preserved. No token is created or moved; Coolify's native GitHub integration
and the per-service watch path are the execution path.

### Runtime identity readback (2026-12-17T19:36Z)

The per-target runtime identity is an observation, not a permanent fact.
emailens and ubuntu were rebuilt manually after their earlier acceptance
(source `1462d09c…`), and mantic received a real webhook deployment at
`00ea5071…`. Those three records are reconciled to the live readback while
every rollback image ID is preserved. `deployment_trigger` distinguishes a
manual rebuild from a webhook deployment, and
`post_activation_webhook_verified` is true only for mantic: a manual build is
never webhook proof. The other three targets' latest recorded deployments
predate activation, so they are marked `pre_activation` and not
webhook-verified. Authenticated E2E for the rebuilt images remains outstanding
and is a QA decision; updating a record cannot claim it.

### Owner-authorized auto-main for the existing Git-backed applications

The existing Git-backed Coolify applications `github-ops-mcp`
(`t09dqe2eppn2eiqmhzlf8xzp`) and `multica-mcp`
(`5o4edyfjo0wftfg08mtkknir`) are separately owner-authorized for auto-main in
`ops/release-lanes.json` (ZARI-580: `auto_main_authorized: true`,
`promotion_state: auto_main`, `auto_deploy_expected: true`, exact source root
and watch path). The owner lifted the HOLD conditional on fresh independent
review, required CI, COO release and preserved rollback. The last live readback
while they were held showed both native push triggers disabled; source
authorization is not live enablement. After the protected merge the COO
verifies the running and rollback identities, then enables only those two
native Coolify push triggers through the native API and reads them back. All
other HOLDs remain, and the independent ZARI-213 security HOLD is unaffected.

Once the native Git applications own production, the shared OCI publisher has
no active main-push consumer for these six services. `select_mcp_builds.py`
therefore excludes them from automatic main publication (including the shared
recipe fan-out); explicit `workflow_dispatch` remains available for rollback
recovery, and the required PR baseline still builds changed source roots.

### ComfyUI MCP native Git cutover (ZARI-575)

The ComfyUI MCP was cut over on 2026-12-17 from its image-only service
`kkhfw0napmeaqewgdirwhc1h` to the native Git-backed Coolify application
`5mumw6f62yi5dc9sfap52bvc` on `jtrtdhrst/harness-zar-i-szlif@main`, watch path
`mcp/comfy-mcp/**`. The candidate runs reviewed main `93365b0a…`, image
`sha256:4851d7ea…`, and the COO accepted the cutover and an exercised rollback
to the stopped service image `sha256:b50bb75a…`. The old service is recorded as
`rollback_only`, held, with auto-deploy off. The native main trigger remains
**disabled**: the deployment was manual, so there is no post-enable webhook
proof, and the operator enables the trigger only after the release contract is
reviewed and merged. No non-secret Compose raw was captured for the rollback
service; it stays live in Coolify. The upstream ComfyUI outage is an external
dependency of the `comfy` engine service, not a ZARI-575 regression, and the
existing public anonymous MCP authentication model and rollback identity are
preserved.

### Ubuntu native Git-backed Docker Compose candidate (ZARI-564)

`ubuntu-mcp` is delivered as a native Git-backed Docker Compose candidate in
`mcp/ubuntu-mcp/compose.candidate.yml`, recorded as the ubuntu
`native_compose_candidate` in `ops/release-lanes.json`. It builds from the
service-local `Dockerfile`, preserves the read-only host bind
`/home/opencode/server/config/ubuntu-mcp:/bridge-config` (bridge bearer token,
URL key, known_hosts), the existing external `ubuntu-mcp-audit` volume and the
same runtime variable names as the production template. Docker Compose
registers the service name as a network alias, so the candidate service is
named `ubuntu-mcp-candidate`, never `ubuntu-mcp`, and both explicit aliases are
configurable with candidate-only defaults: `UBUNTU_MCP_NETWORK_ALIAS`
(`ubuntu-mcp-bridge-mq7dlbs5kdrytj81tmqth984`) and
`UBUNTU_MCP_SERVICE_ALIAS` (`ubuntu-mcp-candidate`). An authorized cutover may
restore the production names through Coolify's native environment
configuration; the held candidate never answers on them by default. The
existing production service `lcnjb3vreec7saihkhan6akh` and its rollback stay
intact; the file contains no credential and performs no deployment.

### Opik MCP native Git-backed Compose source (ZARI-576)

`opik-mcp` is a multi-component Coolify service (`egasedqaofxnzcqppuxi805h`):
Opik MCP backend, Cloudflare Access JWT guard and private Nginx origin proxy.
A backend-only Git deployment would drop the existing OAuth/JWT boundary, so
`mcp/opik-mcp/compose.native.yml` builds all three required owned components
from their in-repository Dockerfiles and keeps the legacy unconfigured `mcp`
duplicate out of the definition. The shared edge network is joined only under
candidate-only names and the origin stack has its own private network, so the
held production service's DNS aliases are never claimed by default; production
names are restored through Coolify configuration at cutover. Python health
checks use `urllib.request` instead of `curl`/`wget` (absent from the slim
images). `CF_ACCESS_ISSUER`/`CF_ACCESS_AUD` and every other runtime value stay
environment references; the proxy keeps the Access `auth_request`, the
allow/deny restrictions, the header scrubbing and the internal upstream. The
image-based `compose.candidate.yml` and its release contract remain the held
rollback identity. Source-only: no deployment, no HOLD clearance.

### Service-local startup/auth regression suites (ZARI-564)

Each of the six authorized Git-backed MCP candidates keeps a dependency-free
suite inside its own root and watch path: `tests/startup-auth.test.mjs`
(emailens, mantic, supabase), `tests/startup-config.test.mjs` (plasmic,
playwright) and `tests/compose-candidate.test.mjs` (ubuntu). They encode the
observed startup/auth requirements - fatal missing startup inputs, anonymous
401, a public health endpoint, runtime-reference-only credentials, constant-time
token comparison, no token forwarding to child processes, complete tool relay
and the preserved Ubuntu mounts/alias - and each embeds negative controls that
must reject an unsafe mutation. Emailens also keeps
`tests/queue-lifecycle.test.mjs` (ZARI-598): it drives the real bridge against a
local fake stdio backend and proves that an expired queued request is never
dispatched, that an in-flight timeout or child exit fails pending and queued
work, that a late response cannot satisfy a later request, and that ordering
and healthy reads recover - without a credential or a real Emailens server.
`scripts/test_mcp_service_startup_auth.py` runs them in the required PR
baseline. They are configuration/queue regressions, not live authenticated
E2E; the latter remains part of the COO cutover and independent production QA.

## Native Git cutover of Coolify MCP (ZARI-577)

The owner authorized on 2026-12-17 moving `coolify-mcp` from its image-only
Coolify service `f7smgdueq8frlex9lfhp9iji` to the existing Git-backed Coolify
application `gmhjl0et6iq9jqcwyatpmbbb` on
`jtrtdhrst/harness-zar-i-szlif@main`. The cutover was executed by the operator
and accepted by the COO on 2026-12-17; `ops/release-lanes.json` records it as
one `native_git_migrations` row: production `gmhjl0et6iq9jqcwyatpmbbb`,
rollback `f7smgdueq8frlex9lfhp9iji`, exact source root, Dockerfile and watch
path, `state: cutover_complete`, `promotion_state: auto_main`,
`auto_deploy_expected: true` and `auto_main_authorized: true`. The operator
enables the native main trigger only after this contract merges.

Evidence provenance is explicit. Independently verified: the deployed runtime
source equals the reviewed source (the `mcp/coolify-mcp` delta is README
only), public health/OAuth metadata/anonymous and invalid 401, the candidate
`running:healthy` and old service `exited` (COO Coolify readback), and the
rollback image digest. Owner-attested, not independently read back:
deployment `vf0igwz1h5ptj815gr0mzubt`, running digest `sha256:a4c975f4…`, the
authenticated PKCE positive, `/data` equality, principal scopes and ingress.
The row therefore pins `authenticated_positive: pass_owner_attested`; it never
claims an independently reproduced authenticated E2E.

The old image service is now `rollback_only`, held with auto deploy off and
its real rollback image
`127.0.0.1:5000/harness-coolify-mcp@sha256:46c9b8d6…`. No non-secret Compose
template was captured for it, so `preserved_template` is null and the live
configuration plus OAuth `/data` stay in Coolify and the operator snapshot.
`check-release-lanes.py` pins every value and rejects a retargeted
production/rollback pair, stale SHA/digest/deployment, a broadened
owner-attested positive, a dropped COO/QA acceptance, a promotion mismatch or a
reactivated rollback lane.

`coolify-mcp-ci.yml` no longer publishes automatically on main: the native Git
application builds from the same source, so the OCI publisher is explicit
`workflow_dispatch` only for rollback recovery. Credentials, OAuth state,
machine-principal scopes and Cloudflare ingress are unchanged; no new grant is
created.

## Native auto-main migration of Hermes Gateway (ZARI-578)

The owner authorized on 2026-12-17 moving the existing production Hermes
Gateway application `2sganhxhhnioiqh4an9g2f4k` to a native
`jtrtdhrst/harness-zar-i-szlif@main` auto-deploy contract. The application was
already Git-backed with the exact gateway source root
`integrations/hermes-paperclip/gateway`, Dockerfile
`integrations/hermes-paperclip/gateway/Dockerfile` and the scoped
`integrations/hermes-paperclip/gateway/**` watch, but native auto-deploy was
disabled. The operator preflight read back the running healthy image
`sha256:67e3bd539c684ee5306c7d672218aed81897e4cc006ea9faf189c17bf495a0b1`, the
preserved rollback image
`sha256:73d618590367d0cce8e37f86dbdcd441ddd1807dddbfedee573985a8c49d53dd`
and the persistent volume
`2sganhxhhnioiqh4an9g2f4k-hermes-gateway-poc-v2-data` mounted at `/opt/data`.

`ops/release-lanes.json` records the lane as `git_main` with
`promotion_state: auto_main`, the exact source and watch path, the gateway CI
workflow and the running/rollback/volume evidence. The running image's source
revision is NOT attested (`runtime_source_verified: false`); a source merge
does not enable the live trigger. `check-release-lanes.py` rejects UUID, source
root, watch path, branch, promotion-ref, CI workflow, running image, rollback
image or volume drift, an invented source-to-image attestation, a hold/trigger
mismatch and a missing release ticket or gated contract.

After independent current-head review, required CI and COO authorization of a
protected main merge, the operator enables the native push trigger only for
this UUID and verifies readback, runtime/volume, scoped gateway path behavior,
authorized QA and rollback. `/opt/data`, profiles, API auth, health, network and
the rollback image stay preserved. No new credential, permission, privilege,
unrelated hold change or Paperclip activation is part of this migration.

## Observed local-image canary (2026-11-09)

- Production `zar-i-szlif-web` (Coolify UUID `k0vwdsjazxguvgmh4qixjgxn`) still uses Dockerfile source mode. Git webhook auto-deploy was switched **off**; existing production remains on `98cd058155dbf4c268777246fc510324f98f7dc5`.
- Local Docker build of the approved commit from the Product RepoWise mirror completed; Dockerfile tests and runtime build passed.
- Private registry: Coolify project `local-build-image-registry`, Docker Image app `g0xdkztpmjnhgwms7qelzxqd`, persistent registry volume, listening **only** at `127.0.0.1:5000`. No public FQDN. Repository `127.0.0.1:5000/zar-i-szlif-web`.
- Immutable OCI manifest digest of the tested version: `sha256:478ab8d0fd10fbbb4f6162e05f41ae4d82f3e75745be10cacf48d6833847fdfe`. SHA-specific tag `98cd058155dbf4c268777246fc510324f98f7dc5`. Registry HEAD request returned matching digest.
- Image-only Coolify canary: project `zis-prebuilt-web-canary`, app `cs847jiwtuq5rlm8ntjeohgf`, no public FQDN. Successful deploy `jhhdy5nprjhpxrt5lzkxmbew` verified exact runtime release SHA and HTTP /healthz.
- **Failure injection:** setting the canary's runtime `SOURCE_COMMIT` to an invalid value caused the expected startup refusal and failed deploy `rbdqadkkkfl7fd1yrnbhjcum`. Coolify reported rollback, but the preserved container briefly returned **connection refused** despite a `healthy` health status. Therefore Docker's nominal health state is NOT sufficient rollback proof. After restoring the valid SHA, deploy `jpdf2phu5xc3hk0aocrlei1r` and HTTP readback passed.
- GHCR push was attempted and refused with `permission_denied`; the private loopback registry works instead.
- The installed Coolify GitHub App reports repository permission `administration:read` and **not** `administration:write`; GitHub requires Administration (write) to register repository self-hosted runners. Neither Product nor Harness repository has an online runner. No GitHub Actions runner E2E or automated production cutover is claimed.
- The native product promotion timer currently denies new main promotions with `non_merge_commit_on_main`. That issue is separate from image build delivery and must not be bypassed by promoting unreviewed commits.
- A disabled, nonpublic `image-mode-conversion-probe` application remains in Coolify pending manual deletion; native Coolify API rejected in-place change from Git-backed Dockerfile app to Docker Image mode. Production changeover therefore requires a staged image-app cutover, not an untested in-place build_pack mutation.

**Acceptance:** before cutover, require a registered runner or approved equivalent local scheduler, reviewed source and exact SHA, successful build and immutable image publication, an image-only production route with synchronized `SOURCE_COMMIT`, HTTP readback, and demonstrated rollback with real HTTP availability. Test-workspace success alone is not a production release.

## Harness MCP release admission (ZARI-240, source only)

The Harness delivery controller must not treat a merged pull request as permission to build or deploy. Three repository-owned modules define the fail-closed contract; the privileged controller is expected to call them, and all three are **not installed** on any host by this repository change.

1. `scripts/harness_release_admission.py` — `evaluate(manifest, request, grant, attestation, now, expected_source_sha=...)` returns an admission record or raises `Denied` with a stable audit reason. It denies when any of the following is true:
   - the service is unknown, ambiguous, not harness-owned, or its Coolify UUID/kind differs from `ops/release-lanes.json`;
   - the resource is on `hold` (a missing `promotion_state` counts as hold) and no per-UUID grant exists;
   - there is no revocable, unexpired, audited per-UUID grant bound to that exact Coolify UUID and source SHA — a manifest edit is never a substitute;
   - the independent reviewer equals the producer, holds the wrong reviewer role for the lane, or approved a different PR head than the one being released;
   - the source SHA is not the merged main squash SHA, or the base ref is not `main`;
   - the source SHA in the request/grant is not the exact SHA the caller is building or deploying (`admission_source_sha_mismatch`). That SHA is a keyword-only argument with no default on `evaluate`/`evaluate_build` and on `run_promotion`, so a caller cannot omit the binding: evidence for SHA A can never admit a build or deploy of SHA B;
   - the root-owned local-CI attestation is missing, **not a `VerifiedAttestation` produced by `verified_attestation()` after a real HMAC check**, unsigned, not produced as uid 0, **produced by a root-executed test run**, missing a policy digest, stale, failing, empty, or covers paths outside the service root. A JSON artifact can never be an instance of that type, so a forged `signature_verified: true` is refused;
   - the immutable image digest is absent or differs from the attested digest.

   Hold is evaluated before any artifact, so satisfying later evidence checks can never promote a held lane. The module is read-only and exposes no force/skip/override switch. Artifacts **and** the attestation key are read `O_NOFOLLOW` with `fstat` on the descriptor that is actually read (re-stat'ed after the read), so a path swapped between a check and a read can never be the bytes that are trusted — the CTO finding on `e52f74f`, whose regression harness observed 35 attacker-controlled reads in 20 000 attempts before the fix and 0 after.

2. `scripts/harness_local_ci_attest.py` — root-invoked attester with **no caller-supplied execution surface and no alternate policy path**: it accepts only `--service`, `--source-sha`, `--base-sha`, `--image-digest`, `--dry-run`. Commands, repository root, output directory, key file and runner uid/gid all come from the root-owned policy `/etc/paperclip-gitops/harness-ci-policy.json` (`0600`, non-symlink, absolute paths). Tests run as the policy's unprivileged `run_as_uid`/`run_as_gid` with `PR_SET_NO_NEW_PRIVS`, an empty supplementary group set, a fresh session and a sanitized environment (no inherited credential, token or proxy variable); **uid 0 execution is refused and never attestable**. The checkout must sit at exactly the requested source SHA with a clean worktree, and policy/key files are opened `O_NOFOLLOW` with `fstat` on the descriptor, closing the symlink-swap/TOCTOU window. The attestation records the policy digest and runner uid, is HMAC-signed, written `0600` under `/var/lib/paperclip-gitops/harness-attestations/<service>-<sha>.json` with an exclusive lock and idempotent reuse. No network credential, no GitHub Actions billing dependency.

3. `scripts/harness_delivery_controller.py` — the reviewed promotion path that *calls* the gate. `run_promotion(manifest, changed_paths, artifacts, transport, ..., source_sha=...)` attributes every changed path to a manifest service (a path outside every service root promotes nothing), loads the three root-owned gate artifacts with the same `O_NOFOLLOW`/`fstat` descriptor read as the attester (`load_artifacts` requires the root-owned key and returns a `VerifiedAttestation`, never a raw JSON attestation), and calls `evaluate` with the bound `source_sha`. On any `Denied` it records the reason and calls **no transport at all** — no build, no deploy, no rollback — so a held, unreviewed, stale or unattributable merge cannot reach Coolify and the running image stays intact. On admission it snapshots the running digest, builds, refuses to deploy when the built digest differs from the attested immutable digest, deploys, requires `health` to report `ok` with the same digest **and** the exact source SHA it was promoted from (a readback that omits either field is refused, never treated as passing), and performs exactly one rollback on any failure; a rollback that itself fails is reported as `rollback_failed` with the error class and an `audit_id` rather than raised, and an unrecordable promotion state also restores the previous image, so every outcome is an auditable report and no failure escapes as an exception. Successful promotions are recorded atomically in `/var/lib/paperclip-gitops/harness-delivery.json` under an exclusive lock, with an `audit_id` over the whole report. The host unit supplies its existing docker/Coolify transport (`current`/`build`/`deploy`/`health`/`rollback`); the module itself never contacts a provider. `--plan` reports the decisions without a transport and mutates nothing.

4. `scripts/harness_native_delivery.py` — the reviewed replacement for the root-owned `harness_image_delivery.py`, mirroring its audited transport (docker build/push to the loopback registry, Coolify compose image-line patch with a compose backup, deploy, health/stability polling, compose rollback) and adding the admission the installed controller lacks. It is two-stage and neither stage can mutate without its gate: `--mode prepare` requires `harness_release_admission.evaluate_build(..., expected_source_sha=<the SHA it is about to build>)` (manifest allowlist, Coolify UUID/kind, merged-PR head, `main` base, lane hold answered by a live per-UUID grant, independent exact-SHA review, and that SHA binding) and only then runs `docker build`/`push`, labelling the image with `org.opencontainers.image.revision=<source_sha>`; `--mode deploy` goes through `harness_delivery_controller.run_promotion`, i.e. the full `evaluate` with the root-owned local-CI attestation and the immutable digest, and its transport `build` only **resolves** the already-prepared digest (verified against that revision label) and never rebuilds, so a deploy can never ship source the attester did not see. Before any docker call `--mode prepare` verifies the checkout is at exactly the approved source SHA with a clean worktree, so a build can never run on uncommitted content; a changed path belonging to a manifest service the transport does not model stops the whole run with `service_not_in_transport` instead of being skipped. `health` reads back the running image's repository digest and revision label, `rollback` restores the newest compose backup. Coolify UUIDs are not duplicated here: they come from `ops/release-lanes.json`, which the gate cross-checks. The attestation is read through `load_artifacts`, so the HMAC is verified inside the delivery path with the root-owned key (`--attestation-key` is now used, not merely parsed); a missing key, a wrong key or an artifact that asserts `signature_verified` without a valid signature is denied before any host call. Nothing an artifact contains is ever executed: only the adapter's own fixed `docker`/`curl`/`git` invocations run. The CLI has exactly one surface, `build_parser()`, which also accepts `--auto`: the invocation a 120-second timer needs, because a unit cannot know a merge SHA in advance. `--auto` takes the exact `HARNESS_BASE_SHA`/`HARNESS_SOURCE_SHA` pair from the unit's `EnvironmentFile` (operator input, written when the checkout advances). It deliberately does **not** reconstruct a range from repository or host state — no delivery baseline, no scheduler, no extra state store: an absent, partial or malformed range denies the cycle (`auto_source_range_missing`, `invalid_base_sha`, `invalid_source_sha`) with zero docker and zero Coolify calls, and explicit `--base-sha`/`--source-sha` always win. Auto mode only selects which commits to consider; each service still needs its own admitted evidence for that exact SHA.

5. `scripts/harness_install_preflight.py` + `ops/systemd/harness-image-delivery.service` + `ops/harness/INSTALL-RUNBOOK.md` — the read-only half of the privileged installation, plus the reviewed unit it installs. The preflight never writes a host file, never stops or starts a unit and reads no secret: it verifies that the timer and oneshot service are inactive, that each staged module matches the `sha256` of that file at the exact approved SHA, that installed files and the policy/key are root-owned with the right modes, and it refuses to print an install plan while a precondition fails. It also parses the *installed* unit's `ExecStart` and runs it through the adapter's own argparse (`delivery_unit_wired`), so the invocation the timer really executes and the adapter's CLI cannot drift apart again - the previous state was a timer running `harness_image_delivery.py --auto`, an invocation the reviewed adapter rejected with CLI exit 2. Assertions the install itself satisfies are reported as `pending` (they keep the host from being `ready` but do not suppress the plan that fixes them); a unit that already names the adapter but fails to match it is a blocker. The runbook lists the operator-only ordered steps (stop timer → back up the hold-blind controller → stage modules from the exact SHA → verify digests → install policy/key → negative canaries while still disabled → re-enable → rollback), including the exact rollback that restores the previous controller.

**Not claimed here:** nothing is deployed or installed by this change, and namespace-level network isolation for the test run is *not* implemented by these modules. The remaining owner/operator step is to install the modules above, the reviewed unit, the policy file and the attestation key on the approved host (stop timer → back up controller and unit → stage → verify digests → policy/key → install unit and `daemon-reload` → negative canaries → re-enable), then read back that a held lane produces no build and no deploy and that a forged attestation or a mismatched SHA is denied. Network isolation of the test runner, the checkout the timer builds from, and the exact policy contents are part of that audited host activation, not of this source change. Until it is installed and read back, the installed controller behaviour is unchanged and no hold is enforced at runtime.

**Known same-defect sibling path (not owned by ZARI-240):** `paperclip-mcp/gitops/paperclip-mcp-auto-release.py` verifies merged PR, CI and native review but never consults `ops/release-lanes.json`, so it can auto-release `paperclip-mcp` while the manifest holds it. That path belongs to the `paperclip-mcp` owner and needs its own bounded change and review.
