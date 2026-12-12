# MCP source-to-image build contract — Harness (2026-11-23)

**Owner and source of truth:** `jtrtdhrst/harness-zar-i-szlif`, protected `main`. This is a **source/build contract**, not an assertion that any particular release was promoted. RepoWise must answer questions about MCP build sources from the versioned mappings below, not from inferred names, stale wiki pages or Coolify Git metadata.

## Mandatory rule for every source-owned MCP

1. MCP-specific source, Dockerfile and tests live under the canonical `mcp/<service>/` root. **RepoWise MCP** uses a reviewed, SHA-bound BuildKit/Buildah named context `repowise-source=apps/repowise` for its immutable upstream application package and applies owned MCP overrides from `mcp/repowise-mcp/`, with no second upstream fork or PyPI Repowise wheel. Every source is checked out from the same exact GitHub commit. All other Docker `COPY` inputs stay inside the service root; no repo-root Docker context, ghost folders or unreviewed binaries.
2. An exact, reviewed GitHub `main` SHA builds through its assigned workflow (table below). PR validation uses the exact PR SHA and must not run untrusted PR workflow code on a production-adjacent self-hosted runner.
3. OCI image must include `org.opencontainers.image.source` and `org.opencontainers.image.revision`, be published to GHCR with an exact `sha-<40-char-commit>` tag, and its **registry manifest digest** must be recorded. An image ID or floating tag is not a release digest.
4. Publishing is not deployment. Production Coolify uses only the authorized immutable `image@sha256:...`; do not auto-promote on push or alter persistent volumes/OAuth state. Preserve CTO exact-SHA review, COO release authorization, CI verification, approved per-service UUID, production digest readback, positive/negative MCP E2E and rollback.
5. RepoWise indexes Git source facts and reviewed docs; running image SHA/digest, deployment state and ChatGPT MCP behavior require independent runtime evidence. Answer **UNKNOWN / NOT VERIFIED** when missing.

## Current 13 source-owned MCPs

Every row below is derived from `ops/coolify-service-registry.json` and `ops/service-build-roots.json` and enforced by `scripts/test_mcp_build_contract.py`. All paths are relative to this repository. `mcp-images-ghcr` publishes `ghcr.io/jtrtdhrst/harness-<service>:sha-<SHA>`; `owned-runtime-images-ghcr` uses that naming rule for GitHub Ops and Multica; `coolify-mcp-ci` publishes `ghcr.io/jtrtdhrst/coolify-mcp:sha-<SHA>`.

| Coolify service | UUID | Build context | Dockerfile (inside context) | SHA-bound publisher |
| --- | --- | --- | --- | --- |
| github-ops-mcp | `t09dqe2eppn2eiqmhzlf8xzp` | `mcp/github-mcp` | `Dockerfile` | `owned-runtime-images-ghcr.yml` |
| multica-mcp | `5o4edyfjo0wftfg08mtkknir` | `mcp/multica-mcp` | `Dockerfile` | `owned-runtime-images-ghcr.yml` |
| coolify-mcp | `f7smgdueq8frlex9lfhp9iji` | `mcp/coolify-mcp` | `Dockerfile` | `coolify-mcp-ci.yml` |
| comfy-mcp | `kkhfw0napmeaqewgdirwhc1h` | `mcp/comfy-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| emailens-mcp | `16qnapdkj0qqqmeokepdechk` | `mcp/emailens-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| hindsight-mcp | `aglen8ervlo2lpi30oz8iii9` | `mcp/hindsight-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| mantic-mcp | `bioufw4uxwuhmr51ueyahf0u` | `mcp/mantic-mcp` | `Dockerfile.http` | `mcp-images-ghcr.yml` |
| opik-mcp | `egasedqaofxnzcqppuxi805h` | `mcp/opik-mcp` | `backend/Dockerfile` | `mcp-images-ghcr.yml` |
| plasmic-mcp | `a6ci2beifbinzckfnneiqnjd` | `mcp/plasmic-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| playwright-mcp | `9e4fzsodixl4qzzap4zg0ntp` | `mcp/playwright-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| supabase-mcp | `tjit4c8m0kjh8brkmdhyvkde` | `mcp/supabase-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |
| ubuntu-mcp | `lcnjb3vreec7saihkhan6akh` | `mcp/ubuntu-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |

| repowise-mcp-runtime | `lecwi3emh9hjxir7gphmalie` | `mcp/repowise-mcp` | `Dockerfile` | `mcp-images-ghcr.yml` |

Additional owned non-MCP runtime image roots (Hermes Gateway and RepoWise deployment publisher staging) use `owned-runtime-images-ghcr.yml`; this table excludes them because their service identifiers are not MCPs.


## Exceptions, not evidence of source ownership

- `cloudflared-mcp` and `mcp-activation`: vendor-image network/activation services, **not** a compiled MCP source checkout. If custom implementation is introduced, it must first be committed in an owned root and added to the source catalog and guarded publisher.
- `repowise-mcp-runtime`: reviewed candidate uses **two explicitly mapped, same-SHA GitHub contexts**: MCP patch code in `mcp/repowise-mcp/` and the byte-pinned, immutable vendored upstream RepoWise 0.60.1 source in `apps/repowise/`. The Dockerfile installs that owned source using `pip install .` and applies the reviewed patch; no network PyPI wheel or duplicate fork. The production Coolify service **still runs local** `fciqzgceop7mqtqickkfomd7:HEAD`, UNKNOWN SHA/digest, **NOT DEPLOYED / NOT E2E VERIFIED**. Final GHCR and Coolify authentication/rollback gates remain.
- `zar-i-szlif-mcp-host` and `zar-i-szlif-mcp-host-image`: **other repository** `jtrtdhrst/zar-i-szlif`. Validate/build them under their owning repo's own CI; do not copy product code into Harness.

## Observed build and release status — 2026-11-27

- GitHub main was `e44952c97397f78fc47e8062793b4f8fc9ece1bc` at inspection. All 12 primary MCP image builds published exact-source release artifacts at `2c69fb89ed9b94068e729d5bc94fc278325d81db`: [nine general images](https://github.com/jtrtdhrst/harness-zar-i-szlif/actions/runs/45209712853), [GitHub Ops and Multica](https://github.com/jtrtdhrst/harness-zar-i-szlif/actions/runs/45209712269), [Coolify](https://github.com/jtrtdhrst/harness-zar-i-szlif/actions/runs/45209712644).
- The Opik service has an additional owned component in `mcp/opik-mcp/access-guard/`. [PR #241](https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/241) proposes publishing it as `ghcr.io/jtrtdhrst/harness-opik-access-guard:sha-<SHA>` alongside the backend. Exact-head CI at `39c9d960225d1db3248265b078057a07827c7a67` passed; do not report this publisher as present on main until the merge and main build are independently verified.
- Live Docker readback on 2026-11-27 still showed local/older images for Comfy, Opik, Hindsight, Playwright and other MCPs. Successful GitHub builds do not establish current production deployment. Do not recreate the retired Qdrant MCP; the separate vector database remains intact.
- Branch cleanup must verify merged PR head SHA and preserve any unique unmerged work. At inspection GitHub listed 41 branches including main and 25 open PRs. These counts are observations, not permanent architecture facts.

## Verification commands and ownership boundaries

```sh
python3 -m unittest discover -s scripts -p 'test_mcp_build_contract.py' -v
python3 -m unittest discover -s scripts -p 'test_select_mcp_builds.py' -v
python3 -m unittest discover -s scripts -p 'test_select_owned_runtime_builds.py' -v
python3 -m unittest discover -s scripts -p 'test_service_build_roots.py' -v
```

`source-build-roots-pr.yml` validates declared real Docker contexts at PR SHA. Publishing workflows run only from trusted `main`; **no publishing workflow is allowed to bypass an independent release gate**. For runtime truth inspect Coolify UUID, exact running container image, OCI digest, revision label and authenticated MCP positive/negative E2E; update evidence separately and only from actual observations.

Indexing: `ops/repowise/repowise_github_sync.sh` is the existing GitHub-to-RepoWise ingest path. After merging this document to `main`, sync, verify `indexed_commit == live_head == GitHub main`, and query this exact document; until then it is a PR proposal and not indexed authoritative truth.

## All-14 source-owned root build canary — 2026-11-29

This documentation-only change deliberately triggers the existing native `source-build-roots-pr.yml` pull-request workflow. Its `verify-owned-source`, `detect-ready-roots`, and `build-all-15-owned-sources` jobs must test all **14** `source_build_ready` GitHub-owned Docker build roots from `ops/service-build-roots.json` with a source-revision label on GitHub-hosted runners. `apps/plasmic` is explicitly `source_build_ready=false` and must remain excluded. Any failed/skipped root is a failed source-build coverage claim, not proof of production delivery. Record exact PR head SHA, individual service/job conclusions, and artifact evidence in existing ZARI-298. The source compilation test is independent of, and cannot replace, protected merge, per-service native Coolify webhook, live digest, functional E2E, or retained rollback checks. Do not mutate vendor or product application sources, credentials, release HOLDS, or production deployments for this canary.
