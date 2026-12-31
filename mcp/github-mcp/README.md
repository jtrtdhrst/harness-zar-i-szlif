# Unified GitHub MCP

One HTTP MCP service combines the existing GitHub Ops tools with GitHub's official MCP server as a read-only child process. Coolify build context: `mcp/github-mcp/`.

## Authentication and boundaries

Two credentials have different jobs:

- `GITHUB_TOKEN`: one fine-grained GitHub PAT stored as a **Coolify secret**. It is used for direct GitHub API calls and passed only to the official child as `GITHUB_PERSONAL_ACCESS_TOKEN`. Never put it in chat, source, logs, image layers, or agent environments.
- `GITHUB_OPS_CALLER_TOKEN`: inbound bearer for clients of this MCP. It is not a GitHub credential. Alternatively, the service can validate Cloudflare Access JWTs using `CF_ACCESS_ISSUER`, `CF_ACCESS_AUD`, and `CF_ACCESS_OWNER_EMAIL`.

No reader/writer/reviewer token files are read. No BGH token projector, shared Multica token volume, or BGH credential refresh timer is part of this service. Multica's native GitHub credentials remain separately managed by Multica. Do not assign this BGH MCP to Multica agents that already use Multica's native GitHub integration.

`GITHUB_OPS_WRITES_ENABLED` defaults to `false`. Keep it false until the PAT's effective repository permissions have been confirmed with `github_diagnose_access`. The inbound `GITHUB_OPS_CALLER_TOKEN` or Cloudflare Access policy must remain owner-only; when writes are enabled, that authenticated caller can use the same PAT-backed write gates. The token is user-managed: a PAT does not use GitHub App installation-token refresh. When GitHub expires/revokes it, replace the Coolify secret and restart/redeploy the service. The MCP never prints or returns the token.

## Tool surface

The service exposes 38 scoped custom tools, including repository/branch/PR/CI reads, atomic file commits, guarded branch deletion, PR creation/update/close and protected squash merge, failed-job rerun, and access diagnosis. It also exposes the upstream read-only tools from pinned `ghcr.io/github/github-mcp-server` toolsets `repos,issues,pull_requests,actions,governance`; unscoped repository tools such as the global `search_repositories` and `list_starred_repositories` are filtered out, every admitted upstream tool must be repository-bound (or an allowlisted search-query shape), and repository arguments/search queries are restricted to the allowlist:

- `jtrtdhrst/harness-zar-i-szlif`
- `jtrtdhrst/zar-i-szlif`

`list_issue_fields` and `list_issue_types` also require both an allowlisted `owner` and `repo`; calls omitting `repo` to reach organization-level endpoints are rejected. Native search rejects `OR`/`NOT`, grouping parentheses, duplicate repository qualifiers, and negated repository filters. Any explicit `repo:` qualifier must be a single positive exact allowlisted repository and begin at the query start or after whitespace; punctuation-prefixed, quoted, and word-prefixed variants are rejected. Otherwise structured `owner`/`repo` arguments must provide the scope.

New PRs default to draft. An explicit `draft:false` creates a new ready PR only when the branch has no previous PR; an existing draft or HOLD cannot be promoted. `github_merge_pull_request` accepts only an open, ready, same-repository PR at the expected head and verifies the effective GitHub rules and required checks before a squash merge. It never submits reviews. For Harness only, an explicit `use_repository_bypass:true` may use GitHub's verified pull-request-only repository bypass. The service still checks required CI, base freshness, resolved review threads and the absence of requested changes, and refuses unknown or classic protections. Product merges retain normal review requirements. Multica keeps its separate native GitHub integration. `workflow_dispatch` is also absent because GitHub's dispatch API accepts a mutable branch/tag ref, not the expected immutable SHA used by this service's write gates.

`github_diagnose_access` reports the authenticated GitHub identity and read probes for repository metadata, main protection/rulesets, Actions permissions, artifacts, environments, webhooks, releases, and tags. It reports status/codes only and never returns the credential. A successful identity probe does not prove every write permission; actual writes remain disabled by default.

## Coolify configuration

For the existing service, use these runtime variables:

| Variable | Value |
| --- | --- |
| `GITHUB_TOKEN` | Fine-grained PAT secret entered directly in Coolify |
| `GITHUB_OPS_CALLER_TOKEN` | Existing MCP client bearer secret, kept separate from the GitHub PAT |
| `GITHUB_OPS_WRITES_ENABLED` | `false` until permission diagnostics are reviewed; then `true` only if authorized |
| `PORT` | `3000` |
| `CF_ACCESS_ISSUER` / `CF_ACCESS_AUD` / `CF_ACCESS_OWNER_EMAIL` | Keep current values if inbound Cloudflare Access is used |

Remove old `GITHUB_OPS_TOKEN_FILE`, `GITHUB_OPS_WRITER_TOKEN_FILE`, reviewer-token variables, and BGH reader-volume mounts from this service. Do not mount Multica role-token files here. Do not place a PAT in a Docker build arg.

`/health` reports whether `GITHUB_TOKEN` and at least one inbound auth path are configured (owner bearer or complete Cloudflare Access settings); it does not validate the PAT or prove GitHub write permissions. Call `github_diagnose_access` after configuration to read back the real GitHub identity and effective read access.

## Build and tests

The Dockerfile pins the upstream GitHub MCP OCI image by digest and copies its binary into both the test and runtime stages. The image build runs the Node regression suite and an actual upstream child-process `initialize` + `tools/list` smoke test without needing a GitHub token.

```sh
npm test
node --check server.mjs
node --check extended-tools.mjs
node --check native-mcp-client.mjs
```

A local unit suite can pass without a PAT; authenticated GitHub API behavior cannot be called complete until the user adds the PAT in Coolify and the deployed consumer reads back successful diagnostics.

## Release boundary

Source changes do not deploy themselves. The existing release HOLD, protected-branch review/merge gates, Coolify release authorization, live consumer readback, and rollback gate remain mandatory. Do not push/merge/deploy to production as part of this change without the separate release authorization.

## Owner-only Harness merge bypass

The explicit `use_repository_bypass` capability on `github_merge_pull_request` belongs only to the trusted owner-facing GitHub Ops MCP connection. Multica agents and agent-facing MCP routes must not expose or invoke it: the broker strips the parameter from `tools/list` and rejects bypass requests before GitHub, while agent merges continue through protected native squash merge with independent current-head approval, required checks and resolved review threads. No owner or BGH credential is projected into agent contexts.
