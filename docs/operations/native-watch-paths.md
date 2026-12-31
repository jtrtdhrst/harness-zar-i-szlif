# Native Coolify watch paths for Harness Git applications

Status: source contract and audit only. This document and the linked files do
not change any live Coolify setting, clear a HOLD or authorize a release.

## Scope

The 12 owned Harness Git-backed Coolify applications: `github-ops-mcp`,
`hermes-gateway`, `multica-mcp`, `emailens-mcp`, `plasmic-mcp`,
`supabase-mcp`, `ubuntu-mcp`, `mantic-mcp`, `playwright-mcp`, `coolify-mcp`,
`comfy-mcp` and `opik-mcp`. Held, rollback-only, retired and external Coolify
resources are out of scope.

- Per-application audit: `ops/native-watch-paths.json`
- Reviewed pattern list (single source for the settings): `ops/release-lanes.json`
- Contract validation scripts were retired with the top-level `scripts/`
  directory (ZARI-954); this document and the linked JSON files remain the
  reviewed source contract and audit.

## Installed matcher semantics (Coolify 4.7.5)

`watch_paths` is a newline-separated ordered list. `!` negates a pattern and
the **last matching pattern wins**; a list with only exclusions includes every
other path by default. `*` matches anything except `/`, `**` matches across
directories (a following `/` is folded in, so `a/**/b` also matches `a/b`),
`?` is one non-`/` character, `[abc]` and `[!abc]` are classes, and the whole
path is anchored.

For a GitHub App push, Coolify compares `before...after` through the GitHub
compare API and matches **both** `filename` and `previous_filename`, so a
rename contributes both names. Without a commit list it falls back to
`commits[].added/removed/modified`. Watch paths never block a deployment when
the changed-file list is unknown: no commit list, a compare API failure, or a
truncated compare (the API caps at 300 files). Deleted files are matched by
their removed path.

## Narrowing rule

Each application keeps its exact root as the first pattern and only adds
exclusions of proven non-inputs:

```
<root>/**
!<root>/<proven non-input>
...
```

Because the root inclusion stays first and a new path under it triggers by
default, the contract can only miss a build after an explicit reviewed
exclusion. Only one inclusion is allowed, exclusions must stay inside the
root, and the audit must classify every tracked file under the root exactly
once as input or non-input.

A path is a **non-input** only when it cannot change the built image, the
runtime behavior or an executed verification step. Typical evidence: the
Dockerfile never copies it, the executed build/test commands never read it, or
`.dockerignore` removes it. A file merely copied into an intermediate stage but
never read is still a non-input, exactly like a root `README.md` that the
Dockerfile does not copy into the runtime image.

A path stays an **input** when it is the deployed Dockerfile or Compose
definition, a dependency manifest or lockfile, copied/executed source, a
verification suite that the service contract runs (the service-local
startup/auth suites), or anything a build script reads.

## Per-application summary

| Application | Root | Audited inputs include | Excluded (proven non-inputs) |
| --- | --- | --- | --- |
| github-ops-mcp | `mcp/github-mcp` | Dockerfile, `server.mjs`, executed tests | docs, `e2e/`, unused `package.json` |
| hermes-gateway | `integrations/hermes-paperclip/gateway` | Dockerfile, `run_mcp.py`, `install_run_mcp.py`, `plugin-compat/` | docs, `adapter-runmcp.patch`, `tests/` |
| multica-mcp | `mcp/multica-mcp` | Dockerfile, `.dockerignore`, `package.json`, `catalog.mjs`, `server.mjs`, `docs/paperclip-tool-baseline.json` | docs catalogs, parity matrix, `scripts/`, `tests/`, Compose |
| emailens-mcp | `mcp/emailens-mcp` | Dockerfile, manifests, `bridge.mjs`, startup-auth suite | tooling scripts, Compose, `volumes/` |
| plasmic-mcp | `mcp/plasmic-mcp` | Dockerfile, workspace manifests/lockfile, `libs/`, `services/`, `design-sync/`, `workflows/`, startup-config suite | `tests/` others, `scripts/`, `studio-overrides/`, `tsconfig.json`, `volumes/` |
| supabase-mcp | `mcp/supabase-mcp` | Dockerfile, `package.json`, `bun.lock`, `src/`, runtime and startup-auth suites | `CHANGELOG.md`, `tsconfig.json`, Compose, `volumes/` |
| ubuntu-mcp | `mcp/ubuntu-mcp` | Dockerfile, `.dockerignore`, manifests, `server.mjs`, `compose.candidate.yml`, compose regression | host scripts, `test-auth.mjs`, `volumes/` |
| mantic-mcp | `mcp/mantic-mcp` | `Dockerfile.http`, `.dockerignore`, manifests, `tsconfig.json`, `src/`, bridge files, startup-auth suite | stdio `Dockerfile`, `worker/`, `tests/` others, `volumes/` |
| playwright-mcp | `mcp/playwright-mcp` | Dockerfile, manifests, `idle-proxy.cjs`, image smoke and startup-config suites | other tests/fixtures, Compose, `volumes/` |
| coolify-mcp | `mcp/coolify-mcp` | Dockerfile, `.dockerignore`, manifests, `tsconfig.json`, `src/`, bundled `config/` scope inventory | docs, tests, evals, site, scripts, skills, CI config, image-only metadata, `volumes/` |
| comfy-mcp | `mcp/comfy-mcp` | Dockerfile, the exact patches it applies, runtime JS, `healthcheck.mjs` | unused patches, `Dockerfile.mcp`, `Dockerfile.comfyui`, Compose, tests, brand/canvas/workflows, `volumes/` |
| opik-mcp | `mcp/opik-mcp` | `compose.native.yml`, backend/access-guard/proxy Dockerfiles and their exact sources | rollback Compose, production-only proxy conf, contract JSON, tests, `volumes/` |

The audit records the exact per-file classification, the build components and
the evidence for every exclusion.

## Shared inputs and fan-out

The audit found no cross-application shared build input: every build context
stays inside its own root and no root contains a symlink. The regression
asserts this isolation, so a changed input of one application never triggers
another.

Two Coolify applications point at `mcp/opik-mcp`: the production Compose
application (`mpmmvldtd18vko7ipxyapb6g`, all components) and the
backend-watch candidate (`hpezz8jvsjqfwm6u4s3swohu`, observed
`mcp/opik-mcp/backend/**`). Every backend input must match both; proxy and
access-guard inputs only match the production application. The candidate's
setting is observed, not changed by ZARI-596.

## Rollback record

`ops/native-watch-paths.json` keeps `prior_watch_paths` per application - the
broad `<root>/**` contract/readback in force before this change - and its
source. The broad pattern still matches every reviewed input, so rollback can
rebuild more but never misses a build.

## Applying the settings (release stage, not this PR)

1. Re-read the live application (UUID, repository, branch, base directory,
   Dockerfile/Compose location and the current watch string) and keep that exact
   prior string for rollback. The readbacks in the inventories are dated; do not
   assume they are still current.
2. Apply the exact reviewed pattern list from `ops/release-lanes.json` through
   the existing scoped native Coolify authorization, one application UUID at a
   time. Do not mint or broaden a credential; if the role cannot perform it,
   record the precise permission gap.
3. Read back every application and compare the stored newline-separated watch
   string with the reviewed list. Configuration readback is not webhook
   evidence.
4. Observe a real eligible main-push webhook/build/QA only when a genuine
   change occurs; never commit test-only changes to force a build. Distinguish
   verified configuration from unobserved future webhooks.
5. Keep auto-deploy state and every HOLD unchanged: this issue narrows watch
   paths, it does not promote an application.

Coordinate the Opik change after ZARI-594 finishes its currently required
native webhook verification, and respect ZARI-590's active work.

## Not claimed

No live Coolify setting was changed or read for this contract, no webhook has
been observed for the narrowed patterns, and no application is promoted,
released or accepted by this document.
