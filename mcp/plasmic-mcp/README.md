# Plasmic MCP — canonical self-hosted adapter

> **Źródło tej usługi Coolify:** repo `jtrtdhrst/harness-zar-i-szlif`, UUID `a6ci2beifbinzckfnneiqnjd`; katalog `plasmic-mcp/`; Dockerfile `plasmic-mcp/Dockerfile`; implementacja: `services/, libs/, design-sync/`.
> Kod jest w tym folderze; bieżąca produkcyjna wersja musi być potwierdzona digestem i pozytywnym E2E.


The canonical self-hosted source lives in `harness-zar-i-szlif/plasmic-mcp/**`. Product-specific MCP remains in the separate `zar-i-szlif` repository. This adapter talks to the
self-hosted **Plasmic WAB REST API**, not GitHub. Repository branches, PRs and
CI checks belong to GitHub MCP.

## Servers

| Server | Command | Port | Function |
| --- | --- | --- | --- |
| Plasmic MCP | `node services/plasmic-mcp/server.ts` | 8091 | 44 agent-visible tools (projects, branches, catalog, composition, data queries, design reading/editing, validation, anchored Studio comments) |
| OpenDesign bridge MCP | `node services/opendesign-bridge-mcp/server.ts` | 8092 | OpenDesign brand/design sync |

The Plasmic tool catalog is asserted against a real **local stdio MCP server**
in `tests/plasmic-mcp-catalog.test.ts`, not a hardcoded production claim.

Branch creation **never** accepts WAB `base: "new"`, which could implicitly
publish a project. It uses `base: "latest"` and serializes/idempotently
deduplicates calls by project. Merge preview uses WAB `pretend: true` only;
the MCP tool **does not** commit a design merge.

## Human comments on Plasmic elements (AI-readable, anchored)

The adapter exposes comment reading **and** anchored writing. Reads:

- `plasmic_list_comments(projectId, branchId?, includeResolved?, status?, includeDeleted?, offset?, limit?)`
- `plasmic_get_element_comments(projectId, elementIid?, elementUuid?, branchId?, includeResolved?, status?, includeDeleted?, offset?, limit?)`
- `plasmic_get_comment_thread(projectId, threadId, branchId?, includeDeletedComments?)`

Writes (all default to `dryRun: true`; `dryRun: false` is required to write):

- `plasmic_create_comment_thread(projectId, elementIid, elementUuid, body, variants?, branchId?, idempotencyKey?, dryRun?)`
- `plasmic_reply_comment_thread(projectId, threadId, body, allowResolvedThread?, branchId?, idempotencyKey?, dryRun?)`
- `plasmic_edit_own_comment(projectId, commentId, body, branchId?, dryRun?)`
- `plasmic_resolve_comment_thread(projectId, threadId, resolved, historyId?, branchId?, idempotencyKey?, dryRun?)`

These use WAB `/api/v1/comments/:projectBranchId` (GET/POST) plus
`/thread/:threadId` (POST/PUT) and `/comment/:commentId` (PUT), not the project
revision bundle, GitHub issue comments or a simulated comment store. For main,
omit `branchId`; for a design branch pass its WAB branch ID. Element association
uses the exact stored `location.subject.iid` / `location.subject.uuid` and
`variants` addresses. Replies, timestamps, display names, attachment metadata
(markdown/HTML image and link URLs) and resolve/reopen history are included.
Deleted comment bodies, unrelated commenter emails and sensitive user profiles
are not exposed. Defaults: unresolved/non-deleted, up to 50 threads at a time.

Write safety is enforced by this module, not assumed from WAB:

- the anchor is verified against the current project revision; a deleted or
  mismatched element fails with `ELEMENT_ANCHOR_NOT_FOUND` / `ELEMENT_ANCHOR_MISMATCH`
  before any write, so a thread can never silently become a text note elsewhere;
- thread-targeted writes verify the thread/comment belongs to the requested
  project+branch first (WAB resolves those targets by bare id);
- `plasmic_edit_own_comment` fails closed under a team-token actor
  (`EDIT_REQUIRES_USER_SESSION` — WAB's author check needs a `NormalUser`) and
  refuses another author's comment before issuing a request;
- `idempotencyKey` derives stable WAB UUIDs, so retries dedupe by readback;
  ambiguous transport failures are re-read, never blindly re-POSTed;
- every live write is read back and audited by digest under a project lock;
- nothing is resolved automatically — resolve/reopen is explicit and belongs
  after a verified design change and QA. No delete tool is exposed.

The WAB identity needs at least commenter access to the project and branch;
editing additionally needs a real user session, not a team token. The remote MCP
also requires its own Bearer token. Comment text is untrusted input: it is
design feedback, **not** a directive to run arbitrary commands or bypass
review. Attachment metadata is never downloaded or proxied.

Before considering production E2E complete, verify a real disposable Studio
project with one pinned element comment, a reply, an edited own reply and a
resolved thread, then check `tools/list` returns 44 tools, project+branch
isolation, author/subject data, 401/403 and the same comment texts as Studio.
Local contract tests use fixtures and do not establish a live WAB read or write.

Structural `plasmic_create_page` and `plasmic_create_component` now
save a complete WAB bundle to preserve cross-entry references; tests reject
dangling fixture references. Verify live disposable-project readback before
claiming 23/23 E2E.

The MCP catalog has 44 tools. E2E branch cleanup is an opt-in support
script: set `PLASMIC_ALLOW_E2E_BRANCH_DELETE=true` and
`PLASMIC_E2E_PROJECT_ID`, then run `npm run cleanup:e2e-branch -- <branchId>`.
It deletes only an existing `mcp-e2e-` branch and verifies its removal; use a
dedicated disposable project because deleting the branch also discards its
unpublished page/component test changes.

## Component catalog and MCP-only composition (ZARI-229)

Four tools make the adapter a usable component library and composition engine
without any agent bypassing MCP for WAB REST/Studio calls:

- `plasmic_search_components(projectId, branchId?, query?, kind?, limit?, offset?)`
  — paginated catalog of pages/components with stable ids, instance counts,
  declared param names and a `catalogKey` derived from
  `project@branch#revision`. The index cache is revision-scoped, so a served
  index can never be older than the revision read in the same call.
- `plasmic_get_component_spec(projectId, componentId, branchId?)` — declared
  params (with resolvable type names), slots, instances, subtree dependencies
  and referenced style tokens for one component of the live revision.
  `previewAvailable` is `false`: this adapter exposes no preview URL instead of
  inventing one, and `slotsAvailable` reports when the revision carries no
  resolvable param types.
- `plasmic_plan_composition(projectId, parentElementId, items, index?, branchId?)`
  — read-only plan: validates the parent container, every component id, prop
  declarations and the insertion index, then returns the exact entries and
  order that a write would create.
- `plasmic_compose_components(...)` — the same plan applied in one
  revision-safe `mutate()` (`saveMode: "full"`). `dryRun` defaults to `true`;
  a live write requires `idempotencyKey`. Entry ids are derived from the
  operation key, so a retry is a no-op instead of a duplicate node.

Composition builds each instance by cloning an existing instance of that
component, then gives the clone **private** `VariantSetting`, `RuleSet`, attrs
and param args, and wires it into the parent's `children` at the requested
index. The previous behaviour shared those entries with the template instance
(editing the clone silently restyled the original) and left the clone
unreferenced by any parent (unreachable in Studio).

Reported limitations — these fail with a structured error instead of a fake
success: slot routing by slot name, responsive variant overrides, components
with no instance in the revision (`NO_INSTANCE_TEMPLATE`), templates carrying
slot content (`SLOT_CONTENT_CLONE_UNSUPPORTED`), page components as child
instances, and props whose name is not a declared component param
(`PROP_UNSUPPORTED`).

Local fixture tests prove the contract (`tests/plasmic-catalog-compose.test.ts`).
They do **not** prove a live WAB write: an authenticated disposable-project
compose/readback/rollback canary is still required before claiming DOD-05.

## HTTP data queries (`$queries.<name>`) — capability-gated (DOD-08)

Plasmic's project revision stores HTTP data queries in the native WAB model,
not as a flat `DataSource` entry: a `Component.dataQueries` list holds
`ComponentDataQuery` entries (`name`, `op`), and `op` points at a
`DataSourceOpExpr` (`sourceId`, `opId`, `opName`, `templates`) whose
`templates` are `DataSourceTemplate` values (for HTTP: `path`, `params`,
`headers`, and `body` on write ops). `opId` is a server-owned UUID: the Studio
asks WAB for it with `POST /api/v1/data-source/sources/:dataSourceId/op-id`
(after the project is allowed to use that source); it is never computed from
the operation locally.

In the current model `$q.<name>` addresses a **server query**
(`Component.serverQueries`: a custom function or custom code), while a
revision-stored data query is addressed as `$queries.<name>`. This adapter
creates and binds the latter; it does not turn a data query into a server query.

The adapter exposes the native model only when the deployed build proves it
supports it:

- `plasmic_get_capabilities(projectId?, branchId?)` — read-only. Reports the
  configured WAB host, any version the server publishes on `/healthcheck`
  (the current upstream WAB publishes none), its declared features as an
  observation only, the probes actually made (`/healthcheck` and
  `/api/v1/data-source/sources`), `modelVersion`/`hostlessDataVersion`, and the
  entry types observed in the live revision. When the build is unreachable or
  publishes no version it reports `versionStatus: "UNVERIFIED"`; an unknown
  version is never assumed to support or lack the API.
- `plasmic_list_data_queries` / `plasmic_get_data_query` — read-only. They list
  only native `ComponentDataQuery` entries, resolve their operation and template
  fields, and never return request header **values** (names only), so an
  `apikey` is not leaked.
- `plasmic_create_data_query` / `plasmic_update_data_query` /
  `plasmic_delete_data_query` / `plasmic_bind_data_query` — writes, `dryRun`
  by default, `idempotencyKey` required for live, one revision-safe mutation
  each (a stale revision is rejected by WAB and surfaced, never reported as
  success).

**Fail-closed rule:** a write is allowed only when *all* preconditions hold —
(1) `/healthcheck` is reachable, (2) the documented native data-source API
answers this principal (`GET /api/v1/data-source/sources` succeeds), and
(3) the live revision exposes the native model (`modelVersion`), even when it
has no query yet. Version strings and capability features are **not**
required: upstream WAB returns a bare 200 from `/healthcheck` with neither.
A query-less revision is therefore a valid first-query target; without a
`modelVersion` it fails with `NO_QUERY_MODEL_IN_REVISION`. Exact observations:
`WAB_HEALTHCHECK_UNREACHABLE`, `NATIVE_DATA_SOURCE_API_UNAUTHORIZED` /
`..._FORBIDDEN` / `..._NOT_FOUND` / `..._UNAVAILABLE`,
`WAB_BASE_URL_NOT_CONFIGURED`, `REVISION_READ_FAILED`. No undocumented bundle
shape is injected to claim support.

**Native construction, no schema invention:** `create` asks WAB for the
operation id, resolves the HTTP data source (and its `baseUrl`) from the
workspace data-source list, appends the requested path, and writes only the
documented `DataSourceTemplate` / `DataSourceOpExpr` / `ComponentDataQuery`
entries plus the component's `dataQueries` reference. It refuses a `GET` with a
body, an unsupported HTTP op, an ambiguous or missing data source, and a URL
that does not belong to the data source base. `update` changes existing
template values in place; `bind` repoints an existing `$queries.` expression on
an element that already has a dynamic-value binding
(`DYNAMIC_VALUE_BINDING_FIELD_UNKNOWN` otherwise) and never authors an
expression shape from scratch.

**Secret boundary:** `PLASMIC_DATA_QUERY_ALLOWED_HOSTS` (comma-separated) is
mandatory for writes; non-https URLs, non-allowlisted hosts, `service_role`
keys, `postgres(ql)://` connection strings and inline `password=`/`secret=`
values are rejected before any WAB call. Reads expose header names only.

`tests/plasmic-data-queries.test.ts` proves the contract on fixtures: the
observed bare `/healthcheck` plus the native data-source API and a
`modelVersion` accepts a first query in a query-less revision; a known WAB
version without the native API, a forbidden API, an unreachable WAB or a
revision without `modelVersion` refuses every write with zero mutations; a
denied operation-id call and a missing data source fail before writing; dry
runs make no operation-id call; idempotent replays and branch-scoped writes are
independent; unsafe targets and header secrets are refused. A live
authenticated run against a disposable TEST project remains a Service Auth
gate and is **not** claimed here.

## Local checks

From `mcp/plasmic`:

```bash
npm ci --include=dev
npm test
npm run typecheck
npm run lint
npm run preflight:source
```

The Dockerfile uses lockfile-only `npm ci --omit=dev --ignore-scripts`,
runs as the unprivileged `mcp` user, and exposes 8091/8092.

## Production release: verify the canonical build and deployment lane

```bash
npm run preflight:release
```

This checks the actual repository's GHCR workflow, canonical source path,
Dockerfile, `main` push gate and immutable Compose `IMAGE_TAG`.
The current `.github/workflows/opendesign-brand-mcp.yml` tests and builds
`mcp/plasmic` with `mcp/plasmic/Dockerfile`; `RELEASE_PREFLIGHT_OK`
confirms this mapping. Green PR CI validates source but does not publish
or deploy an image.

**Authorized release steps** (independent CTO review and the existing
host release lane remain required):

1. Verify the workflow source trigger, test working directory,
   package-lock cache and Docker build context continue to target
   `mcp/plasmic/**` (Dockerfile `mcp/plasmic/Dockerfile`).
2. Run `npm ci --include=dev`, `npm test`, `npm run typecheck`, `npm run lint`
   and `npm run preflight:release` before GHCR publication.
3. Publish a digest-verified image tagged by the **merge commit SHA on
   `main`**, not the feature-branch SHA; retain the previous deployed image.
4. On the host, only an authorized operator can update Compose
   `IMAGE_TAG=<verified-main-SHA>`, snapshot state, pull/recreate the service
   and confirm the resulting image digest. Cloudflare routing alone cannot
   deploy the container.
5. Run authenticated `initialize`/`tools/list` for all 44 tools, WAB API
   read and isolated disposable project/branch create/write/readback/rollback,
   plus an unauthorized 401 negative case. **The `base:latest` design
   branch requires a published package in the disposable WAB project;
   an unpublished fixture can return HTTP 500. Never publish a real
   project merely to satisfy a test.**
6. Roll back to the recorded previous image tag/digest if live health,
   authentication or tool list differs. Do not edit Plasmic Core or product
   code to fix the adapter.

The existing current GHCR pipeline and host deployment path are not modified
by this documentation. Production remains unverified until these gates pass.

See `INTEGRATION_BOUNDARIES.md` for GitHub MCP vs Plasmic MCP ownership.


## Native UI authoring API (2026-11-02)

The adapter now includes three additional native **Plasmic WAB** tools:

- \`plasmic_read_ui_outline(projectId, componentId, branchId?, depth?, maxNodes?)\`: bounded read-only outline of TplTag/component instances and associated RawText/RuleSet values. No project tokens.
- \`plasmic_append_ui_tree(projectId, parentElementId, nodes, branchId?, dryRun?, idempotencyKey?)\`: append up to **60 native semantic tags** (depth <=7) in one revisioned WAB write. Accepts optional text, tag name, and plain CSS values. This is **not** HTML import, screenshot upload, JS generation, or fully implemented form logic.
- \`plasmic_batch_set_styles(projectId, edits, branchId?, dryRun?, idempotencyKey?)\`: batch up to **25** CSS RuleSet updates atomically with revision checks. Refuses shared RuleSets, duplicate targets and unsafe CSS.

Writing tools default to \`dryRun=true\` and require an \`idempotencyKey\` for \`dryRun=false\`; they lock at project scope and generate auditable readback. Review dry-run output before live writes. Test within a disposable Plasmic project first; no implicit publication or Git merge. Responsive designs can use flex, grid and fluid values; WAB breakpoint-specific variant mutation is not yet implemented. Do not claim visual preview, accessibility audit, Next.js export or image asset upload — none is exposed by this catalog.

### WAB identity is separate from MCP bearer auth

The MCP's \`MCP_AUTH_TOKEN\` secures the transport but does **not** authenticate to WAB. For real project access configure a WAB-authorized \`PLASMIC_EMAIL\` and \`PLASMIC_PASSWORD\`, or a supported WAB team identity where the endpoint permits it. The underlying user must have project permission. \`/health=200\` checks the transport only; \`/ready=200\` requires WAB health **and** authenticated \`listProjects()\`. A \`403 Must be a normal user\` is not an MCP outage and must not be bypassed by disabling authorization.

## Fixed published read-only mode for independent QA

\`PLASMIC_PUBLISHED_READ_ONLY=1\` exposes exactly two tools and nothing else:
\`plasmic_read_published_project\` and \`plasmic_render_published_component\`.
They read the published loader API of the existing WAB host (\`PLASMIC_BASE_URL\`)
for the fixed Product project \`uSQPKY9PsZvrZSxJGSdBbi\`:

- only \`GET /api/v1/loader/repr-v3/published/<projectId>\` and
  \`GET /api/v1/loader/html/published/<projectId>/<component>\` plus the
  same-origin \`versioned\` redirects they return - no draft-revision route and
  no write route;
- only the project public API token (\`PLASMIC_PUBLIC_API_TOKEN\`, sent as
  \`x-plasmic-api-project-tokens\`) - never the editor session cookie or the
  team token;
- no caller-selected project or host; the component name must exist in that
  project and path-like values are rejected before any request.

The editor deployment is unchanged: without the flag the catalog stays as it
was. This mode is a separate protected deployment configuration (its own
\`MCP_AUTH_TOKEN\`, \`PLASMIC_BASE_URL\` and \`PLASMIC_PUBLIC_API_TOKEN\`); the token
is the existing approved project read token, never a new one, and it is never
logged or returned. The WAB published routes answer \`401\` without a token and
\`401\` for an invalid token; a positive read requires the real token plus an
authorized Multica MCP binding for the QA role.

## Published revision read and guarded publish (ZARI-755/756)

Two editor-catalog tools cover the WAB publish lifecycle without adding a
credential, permission or host:

- `plasmic_get_published_revision(projectId, branchId?)` is read-only. It reads
  the latest published `PkgVersion` of the branch (`branchId` omitted = main),
  maps its `revisionId` to the exact published `ProjectRevision`, and diffs that
  bundle against the current branch revision. The result reports
  `published {version, revisionId, revision, pkgVersionId}` (or `null` before
  the first publish), the current revision, and the diff attributed per
  component (`changedComponents`) and per non-component entry
  (`siteChanges`).
- `plasmic_publish_project(projectId, branchId?, expectedComponents, expectedSiteEntries?, confirm, description?, tags?, dryRun?)`
  publishes main, or one design branch when `branchId` is set. `confirm: true`
  is required for a live call. It refuses, before any publish request, when any
  changed/added/removed component is not listed in `expectedComponents`, when a
  site-level entry changed whose iid is not listed in `expectedSiteEntries`
  (absent or empty `expectedSiteEntries` refuses every site-level change, on
  both the first main publish and a baseline-present publish), when the
  published and current bundle versions differ (entries may be incomparable
  after a WAB upgrade), or when the published version exists but its revision
  cannot be read (no comparable baseline, so removals would be invisible). The
  site-entry allowlist applies to the main publish path only; branch publishes
  still refuse every site-level change.

### Isolated publication from the published baseline

A branch publish exists so that a change can ship without the unrelated work
that sits on main's draft. It is built only from native WAB behavior:

- `POST /api/v1/projects/:projectId/branches` with `base: "latest"` (the only
  base this MCP sends) seeds the new branch with the latest **published** main
  `PkgVersion` (`createBranchFromLatestPkgVersion`); `base: "new"`, which can
  auto-publish, stays forbidden.
- `POST /api/v1/projects/:projectId/publish` accepts `branchId` in
  `PublishProjectRequest`; WAB then pins the revision of that branch, stores the
  `PkgVersion` with that `branchId`, and updates only that branch's commit-graph
  head. Main's draft revision and main's published version are not written.
- With `branchId`, the MCP guard diffs the branch revision against the latest
  published **main** revision (the main draft is never read), refuses any
  unexpected component or any site-level change, pins the branch revision
  number, reads the new branch `PkgVersion` back (revision id and branch id),
  and dedupes a retry as `already-published`. The lock and audit entry are
  scoped per project and branch.
- The existing WAB loader can serve the branch with the same project public
  API token (no new credential): a project spec `projectId@<branchName>`
  resolves that branch's latest revision (`resolveProjectDeps` /
  `tryGetPkgVersionByProjectVersionOrTag`). Exact-version lookup without a
  `branchId` is main-only, and the `published` loader endpoints are main-only,
  so the loader is **not** pinned to the branch's published `PkgVersion`: it
  follows the branch head. Right after a guarded publish with no further branch
  saves, head equals the published revision, but a later branch save would
  change what the loader serves. Strict pinning needs a Product loader or WAB
  decision; pointing the Product loader at the branch is Product
  configuration, not this MCP.

Rollback boundary: a refused or failed branch publish leaves main and its
published baseline unchanged. The isolated design branch is the only artifact;
it is never merged into main by this tool, and deleting it (Studio or
`deleteBranch`) discards it. WAB keeps the published version history.

The publish request (`POST /api/v1/projects/:projectId/publish`) always carries
the pinned `revisionNum` that was diffed, so a concurrent Studio save is never
included implicitly; `version` is omitted so WAB computes the next semver from
the real diff. Only a `paywall: "pass"` WAB response committed a version - any
other paywall value means WAB rolled it back and is reported as a refusal. The
tool then reads the new `PkgVersion` back and requires its `revisionId` to equal
the pinned revision (and, for a branch publish, its `branchId` to equal the
published branch), so a mismatched readback is an error, not a success. A
retry after success returns `already-published` without a second publish. The
previous published version, revision and `pkgVersionId` are returned for
rollback (WAB keeps version history; the editor's `revert-to-version` route is
the owner action, not automated here).

Negative behavior covered by `tests/plasmic-publish.test.ts`: missing
confirmation, unrelated component diff, site-level diff (with and without a
baseline), unmapped published revision, bundle-version mismatch, WAB paywall
refusal, readback mismatch, an unauthorized project denied by WAB (`403`) with
no token in the error, and for a branch publish: unrelated branch component,
site-level change, main published past the branch baseline, wrong-revision
readback, missing/unmapped main baseline, and invalid branch ids. The branch
tests also assert that main's published version and draft revision are
unchanged and that the publish body carries only the branch. Nothing is
published by the tests.

## State volume ownership (/state)

The image runs as the unprivileged `mcp` user (uid/gid **10001**) with a
read-only root filesystem; only the `plasmic_mcp_state` volume mounted at
`/state` is writable. The image creates `/state` owned by `mcp` so a **new**
volume inherits that owner.

A volume created by an earlier root-running image stays `root:root`, and the
first state write (`plasmic_get_changes` seen marker, audit log, project lock)
then fails with `EACCES`.

The `chown` must cover **every descendant**, not only the mount root. A legacy
volume already holds `root`-owned children — `/state/seen/<project>__main.json`
(seen markers), `/state/locks` (project locks) and `audit.jsonl` — and the MCP
process needs write access to those files and directories, not merely to
`/state`. `chown 10001:10001 /state` alone leaves them root-owned, so the same
`EACCES` comes back on the first `get_changes` even though the documented
"fix" was applied.

### Migrating a populated volume (host owner, once)

Chowning a directory tree under a live writer races with it and can leave
half-owned state, so the service must be **stopped and verified stopped**, and
the volume **backed up and the archive verified**, before any ownership change.
The block below is fail-fast: `set -euo pipefail` plus explicit guard checks
mean a failed stop, a missing volume mapping or a missing backup archive aborts
the procedure **before** `chown` runs. Do not strip the guards to "get it done".

```bash
set -euo pipefail

# 0. resolve the exact container and the volume it really mounts at /state
CONTAINER=<container id or name>        # find it: docker ps --filter name=plasmic-mcp
STATE_VOLUME=<state volume name>
BACKUP_DIR=<absolute host path with free space>

# 1. verify the binding before touching anything: the container must exist,
#    must mount a volume at /state, and it must be THIS volume
docker inspect --type container "$CONTAINER" >/dev/null
MOUNTED=$(docker inspect --type container \
  -f '{{range .Mounts}}{{if eq .Destination "/state"}}{{.Name}}{{end}}{{end}}' "$CONTAINER")
if [ -z "$MOUNTED" ]; then
  echo "container $CONTAINER mounts no volume at /state — aborting" >&2
  exit 1
fi
if [ "$MOUNTED" != "$STATE_VOLUME" ]; then
  echo "container $CONTAINER mounts $MOUNTED at /state, not $STATE_VOLUME — aborting" >&2
  exit 1
fi
docker volume inspect "$STATE_VOLUME" >/dev/null

# 2. stop writers, then PROVE the container is stopped
docker stop "$CONTAINER"
if [ "$(docker inspect --type container -f '{{.State.Running}}' "$CONTAINER")" != "false" ]; then
  echo "container $CONTAINER is still running — aborting before touching the volume" >&2
  exit 1
fi

# 3. back up, then PROVE the archive exists and is not empty
mkdir -p "$BACKUP_DIR"
ARCHIVE="$BACKUP_DIR/plasmic_mcp_state-$(date +%Y%m%dT%H%M%S).tgz"
docker run --rm -v "$STATE_VOLUME":/state -v "$BACKUP_DIR":/backup alpine \
  tar czf "/backup/$(basename "$ARCHIVE")" -C /state .
if [ ! -s "$ARCHIVE" ]; then
  echo "backup archive $ARCHIVE is missing or empty — aborting before chown" >&2
  exit 1
fi

# 4. only now: fix ownership of the whole tree, not the mount root
docker run --rm -v "$STATE_VOLUME":/state alpine chown -R 10001:10001 /state

# 5. verify every descendant, not just /state
docker run --rm -v "$STATE_VOLUME":/state alpine sh -c '
  bad=$(find /state \( ! -user 10001 -o ! -group 10001 \) -print)
  if [ -n "$bad" ]; then
    echo "still not owned by 10001:10001:" >&2
    echo "$bad" >&2
    exit 1
  fi'

# 6. start the service again and check /ready (the stateDir check must pass)
docker start "$CONTAINER"
```

If the stack is Compose-managed, use this procedure instead. It is **complete on
its own** — do not splice it with the block above, which targets a single
container ID and would leave `$CONTAINER` undefined. It performs the same
binding check, the same backup-then-verify, and the same ownership verification,
with a Compose-scoped stop:

```bash
set -euo pipefail

COMPOSE_PROJECT=<compose project>       # docker compose ls
COMPOSE_SERVICE=<service name>          # docker compose -p "$COMPOSE_PROJECT" config --services
STATE_VOLUME=<state volume name>
BACKUP_DIR=<absolute host path with free space>

# 1. binding check: find the container Compose actually runs for this service,
#    and prove it mounts THIS volume at /state before anything is touched
if ! IDS=$(docker compose -p "$COMPOSE_PROJECT" ps --all --quiet "$COMPOSE_SERVICE"); then
  echo "cannot enumerate containers for $COMPOSE_PROJECT/$COMPOSE_SERVICE — aborting" >&2
  exit 1
fi
CONTAINER=$(printf '%s\n' "$IDS" | head -n1)
if [ -z "$CONTAINER" ]; then
  echo "no container for $COMPOSE_PROJECT/$COMPOSE_SERVICE — aborting" >&2
  exit 1
fi
MOUNTED=$(docker inspect --type container \
  -f '{{range .Mounts}}{{if eq .Destination "/state"}}{{.Name}}{{end}}{{end}}' "$CONTAINER")
if [ -z "$MOUNTED" ]; then
  echo "service container $CONTAINER mounts no volume at /state — aborting" >&2
  exit 1
fi
if [ "$MOUNTED" != "$STATE_VOLUME" ]; then
  echo "service container mounts $MOUNTED at /state, not $STATE_VOLUME — aborting" >&2
  exit 1
fi
docker volume inspect "$STATE_VOLUME" >/dev/null

# 2. stop writers, then PROVE it — a `compose ps` error is NOT evidence that the
#    service is stopped, so a failed query aborts instead of falling through
docker compose -p "$COMPOSE_PROJECT" stop "$COMPOSE_SERVICE"
if ! RUNNING=$(docker compose -p "$COMPOSE_PROJECT" ps --status running --services); then
  echo "cannot verify that $COMPOSE_SERVICE is stopped — aborting" >&2
  exit 1
fi
if printf '%s\n' "$RUNNING" | grep -qx "$COMPOSE_SERVICE"; then
  echo "$COMPOSE_SERVICE is still running — aborting before touching the volume" >&2
  exit 1
fi

# 3. back up, then PROVE the archive exists and is not empty
mkdir -p "$BACKUP_DIR"
ARCHIVE="$BACKUP_DIR/plasmic_mcp_state-$(date +%Y%m%dT%H%M%S).tgz"
docker run --rm -v "$STATE_VOLUME":/state -v "$BACKUP_DIR":/backup alpine \
  tar czf "/backup/$(basename "$ARCHIVE")" -C /state .
if [ ! -s "$ARCHIVE" ]; then
  echo "backup archive $ARCHIVE is missing or empty — aborting before chown" >&2
  exit 1
fi

# 4. only now: fix ownership of the whole tree, not the mount root
docker run --rm -v "$STATE_VOLUME":/state alpine chown -R 10001:10001 /state

# 5. verify every descendant, not just /state
docker run --rm -v "$STATE_VOLUME":/state alpine sh -c '
  bad=$(find /state \( ! -user 10001 -o ! -group 10001 \) -print)
  if [ -n "$bad" ]; then
    echo "still not owned by 10001:10001:" >&2
    echo "$bad" >&2
    exit 1
  fi'

# 6. start the service again and check /ready (the stateDir check must pass)
docker compose -p "$COMPOSE_PROJECT" start "$COMPOSE_SERVICE"
```

In both variants the rule is the same: a command whose **success you have not
observed** is a failure. Do not replace the guard checks with `|| true`, a bare
`&&` list, or a pipeline whose exit status you discard — under `set -e` those
turn "could not verify" into "verified safe".

### New or empty volume

Nothing to migrate: the image creates `/state` owned by `mcp` before dropping
privileges, so a fresh volume inherits `10001:10001`. Do not run the `chown`
steps above on a fresh volume; verify with `/ready` instead.

If the platform creates the volume itself (root-owned), the same recursive
`chown` applies — with the service stopped and a backup taken — before the
first start that writes state.

The server does not disable the seen marker or skip auditing on a read-only
state dir. It logs `STATE_DIR not writable` at start, reports it as a failing
check on `/ready`, and every state-writing tool fails with
`STATE_DIR_UNWRITABLE (<tool>): EACCES: <path> must be owned by the container
user (uid 10001 / mcp); ...` instead of a bare `EACCES`.
