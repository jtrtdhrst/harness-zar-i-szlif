# Harness main auto-build and Coolify promotion: observed E2E and runbook

Date: 2026-11-28. Source repository: `jtrtdhrst/harness-zar-i-szlif`. This document separates **observed** actions from **requirements**, to avoid equating a green workflow with a production release. Runtime observations must be rechecked after each merge.

## Acceptance contract

1. Merge a reviewed branch to protected `main`; record the exact 40-character GitHub commit SHA.
2. Match changed *owned* roots against the versioned source registry and run their targeted CI. The 12 MCP roots and publisher workflows are enumerated in `ops/repowise/MCP_SOURCE_BUILDS.md` and enforced by `scripts/test_mcp_build_contract.py`.
3. From trusted `main`, successfully build the **actual** root Dockerfile, push an exact-SHA OCI image and capture its registry manifest `sha256` digest and attestation. A skipped job, release JSON marked `release_authorized=false`, or green source tests alone cannot pass release.
4. Use a native Coolify Git webhook for a SHA-bound candidate, or an explicitly authorized, immutable OCI digest for production. Verify deployment event, exact source SHA, final running image digest, container health, and service HTTP/MCP positive *and negative* tests. Preserve secrets, persistent volumes and a known rollback digest.
5. Explicit production promotion must satisfy the repository's independent Multica release gate. Never remove or bypass existing safety and release policies just to make the dashboard green.
6. Re-run after further `main` changes; document the actual last deployed source SHA, not a prior successful candidate.

## Independently observed evidence prior to this change

- GitHub `main` SHA `ab649972b716d2705bc6ffb8c8e50785d6d328b8` at 2026-11-28 12:54 UTC: five workflows succeeded, including `owned-runtime-images-ghcr` run 46146960893. Its `publish (github-ops-mcp,...)` job succeeded and emitted a digest and immutable image record.
- Coolify recorded a native webhook for application `dnyp0dbldofwwrqpmabkkm2i`, commit `ab649972b716d2705bc6ffb8c8e50785d6d328b8`, started 12:54:29 UTC, finished 12:55:50 UTC; the SHA-tagged candidate container was healthy. This proves **candidate auto-deployment for GitHub Ops MCP**, not a production rollout for the fleet.
- A distinct GitHub Ops production immutable application `sf67p2qio3qf31dwvkp5gcfw` was running an earlier digest whose source was `d17e135fa4cce2ce20025f24d810d961cb29eb8a`. Therefore the latest candidate and production were not yet proven equal.
- At this audit most other MCP candidate applications were stopped or were not set to auto-deploy; the two OCI workflows deliberately publish artifacts without promoting to production. The application registry has heterogeneous ownership including service/Compose deployments; do not assume every MCP has a matching Git-backed Coolify application.
- The legacy Qdrant **MCP** source root is absent from `mcp/` and publisher selectors, and no Qdrant MCP container was observed. The separate Qdrant database container is running and must not be removed as part of MCP retirement.
- The security-hold record `ops/harness/release/security-hold.json` declares `active=false` with owner/CTO/COO evidence; this source-level assertion is not a substitute for fresh live gate validation per release.
- RepoWise index had `last_commit_at_index=6660746a6114ea8a1a71813d6eaa47aaca917bef` while GitHub had advanced, so an index refresh and independent query are mandatory.

## Operator verification

```sh
python3 -m unittest discover -s scripts -p 'test_mcp_build_contract.py' -v
python3 -m unittest discover -s scripts -p 'test_service_build_roots.py' -v
python3 -m unittest discover -s scripts -p 'test_select_owned_runtime_builds.py' -v
python3 -m unittest discover -s scripts -p 'test_select_mcp_builds.py' -v
python3 scripts/check-release-lanes.py --self-test
```

Use GitHub Actions runs for the **exact** merged `main` SHA, inspect each published digest and attestation, and compare `application_deployment_queues.commit`, `is_webhook`, final status and Docker runtime image references against the intended Coolify application UUID. The latest `main` changes unrelated to a service root need not rebuild that service; this is intentional path filtering.

RepoWise ingest: execute the supported sync path `ops/repowise/repowise_github_sync.sh` or `repowise update` in the RepoWise harness workspace, then verify the indexed commit is GitHub `main` and query this document from RepoWise. An unindexed document or a commit in a branch is not knowledge-base completion.

## Release state

**No blanket fleet E2E pass is asserted by this document.** An operator may mark an individual service PASS only with the commit, build run, immutable image digest, live Coolify runtime, authenticated MCP behavior and rollback evidence. Services with missing items are NOT VERIFIED; they must not inherit a successful status from another service.
