import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";
import { plasmicTools } from "../services/plasmic-mcp/tools.ts";

type Bundle = { version: string; root: string; deps: string[]; map: Record<string, Record<string, unknown>> };
const bundle = (name: string): Bundle => ({
  version: "fixture",
  root: "root",
  deps: [],
  map: { root: { __type: "Site", name } },
});
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status,
  headers: { "content-type": "application/json" },
});

function mockWab() {
  const requests: Array<{ method: string; path: string; body?: Record<string, unknown> }> = [];
  const branches = [{ id: "feature-1", name: "feature", status: "active" }];
  const states: Record<string, { revision: number; revId: string; bundle: Bundle }> = {
    main: { revision: 5, revId: "rev-main-5", bundle: bundle("main-current") },
    "feature-1": { revision: 4, revId: "rev-feature-4", bundle: bundle("feature-current") },
  };
  const versions: Record<string, Array<Record<string, unknown>>> = {
    main: [
      { id: "pkg-main-1", version: "1.0.0", branchId: null, revisionId: "rev-main-1", createdAt: "2026-12-01T00:00:00.000Z" },
      { id: "pkg-main-2", version: "1.1.0", branchId: null, revisionId: "rev-main-5", createdAt: "2026-12-02T00:00:00.000Z" },
    ],
    "feature-1": [
      { id: "pkg-feature-1", version: "1.0.1", branchId: "feature-1", revisionId: "rev-feature-4", createdAt: "2026-12-03T00:00:00.000Z" },
    ],
  };
  const history: Record<string, Bundle> = {
    "rev-main-1": bundle("main-old"),
    "rev-main-5": bundle("main-current"),
    "rev-feature-4": bundle("feature-current"),
  };
  let mergeCalls = 0;
  let restoreCalls = 0;
  let deleteCalls = 0;
  let previewFromHasOutstandingChanges: boolean | undefined = false;
  let previewToHasOutstandingChanges: boolean | undefined = false;

  const fetchImpl: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const path = decodeURIComponent(url.pathname);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : undefined;
    requests.push({ method, path, body });
    const project = "/api/v1/projects/project-1";
    if (path === project + "/branches" && method === "GET") return json({ branches });
    if (path === project + "/branches/feature-1" && method === "DELETE") {
      deleteCalls += 1;
      branches.splice(0, 1);
      return json({});
    }
    if (path === project + "/pkg" && method === "GET") return json({ pkg: { id: "pkg-1" } });
    if (path === "/api/v1/pkgs/pkg-1/versions-without-data" && method === "GET") {
      const branchId = url.searchParams.has("branchId")
        ? JSON.parse(url.searchParams.get("branchId")!) as string
        : "main";
      return json({ pkgVersions: versions[branchId] ?? [] });
    }
    if (path.startsWith(project + "@") && method === "GET") {
      const branchId = path.slice((project + "@").length);
      const state = states[branchId];
      if (!state) return json({ error: "missing branch" }, 404);
      return json({ project: { id: "project-1", name: "Fixture" },
        rev: { id: state.revId, revision: state.revision, data: JSON.stringify(state.bundle) } });
    }
    if (path === project && method === "GET") {
      const state = states.main!;
      return json({ project: { id: "project-1", name: "Fixture" },
        rev: { id: state.revId, revision: state.revision, data: JSON.stringify(state.bundle) } });
    }
    if (path.startsWith(project + "/revs/") && method === "GET") {
      const id = path.slice((project + "/revs/").length);
      const target = history[id];
      if (!target) return json({ error: "missing revision" }, 404);
      const revision = id === "rev-main-1" ? 1 : id === "rev-main-5" ? 5 : 4;
      return json({ project: { id: "project-1", name: "Fixture" },
        rev: { id, revision, data: JSON.stringify(target) } });
    }
    if (path === project + "/merge" && method === "POST") {
      if (body?.pretend === true) return json({ status: "can be merged", fromHasOutstandingChanges: previewFromHasOutstandingChanges, toHasOutstandingChanges: previewToHasOutstandingChanges, pretend: true });
      mergeCalls += 1;
      const target = body?.subject && typeof body.subject === "object"
        ? (body.subject as Record<string, unknown>).toBranchId as string
        : "main";
      const targetKey = target === "main" ? "main" : target;
      const state = states[targetKey];
      if (!state) return json({ status: "missing target" }, 404);
      state.revision += 1;
      state.revId = "rev-" + targetKey + "-" + state.revision;
      state.bundle = bundle("merged");
      history[state.revId] = state.bundle;
      const next = { id: "pkg-merged-" + mergeCalls, version: "1.2." + mergeCalls,
        branchId: targetKey === "main" ? null : targetKey, revisionId: state.revId,
        createdAt: "2026-12-29T00:00:00.000Z" };
      versions[targetKey]!.push(next);
      return json({ status: "resolution accepted", pkgVersion: next });
    }
    if (path === project + "/revert-to-version" && method === "PUT") {
      restoreCalls += 1;
      const branchId = (body?.branchId as string | undefined) ?? "main";
      const state = states[branchId];
      const version = versions[branchId]?.find((item) => item.version === body?.version);
      if (!state || !version || typeof version.revisionId !== "string") return json({ error: "missing version" }, 404);
      state.revision += 1;
      state.revId = "rev-" + branchId + "-" + state.revision;
      state.bundle = history[version.revisionId]!;
      history[state.revId] = state.bundle;
      return json({ rev: { id: state.revId, revision: state.revision } });
    }
    return json({ error: "unmocked route", path, method }, 404);
  };
  const client = new PlasmicClient({ baseUrl: "https://wab.fixture.test", teamToken: "fixture-token", fetchImpl });
  return { client, requests, setOutstandingChanges(source: boolean | undefined, target: boolean | undefined) { previewFromHasOutstandingChanges = source; previewToHasOutstandingChanges = target; }, get mergeCalls() { return mergeCalls; }, get restoreCalls() { return restoreCalls; }, get deleteCalls() { return deleteCalls; } };
}

async function withTools<T>(fn: (tools: ReturnType<typeof plasmicTools>, mock: ReturnType<typeof mockWab>) => Promise<T>) {
  const dir = await mkdtemp(join(tmpdir(), "plasmic-branch-lifecycle-"));
  const mock = mockWab();
  try {
    return await fn(plasmicTools({ client: mock.client, stateDir: dir, auditFile: join(dir, "audit.jsonl") }), mock);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

function getTool(tools: ReturnType<typeof plasmicTools>, name: string) {
  const found = tools.find((tool) => tool.name === name);
  assert.ok(found, "missing " + name);
  return found;
}

test("version listing is paginated and filters versions by design branch", async () => {
  await withTools(async (tools) => {
    const list = getTool(tools, "plasmic_list_versions");
    const main = await list.handler({ projectId: "project-1", limit: 1 }) as Record<string, unknown>;
    assert.equal(main.total, 2);
    assert.equal((main.versions as Array<Record<string, unknown>>).length, 1);
    assert.equal(main.hasMore, true);
    const branch = await list.handler({ projectId: "project-1", branchId: "feature-1" }) as Record<string, unknown>;
    assert.equal(branch.total, 1);
    assert.equal((branch.versions as Array<Record<string, unknown>>)[0]?.version, "1.0.1");
  });
});

test("version branch IDs are checked against the requested project before reads", async () => {
  await withTools(async (tools, mock) => {
    const list = getTool(tools, "plasmic_list_versions");
    await assert.rejects(() => list.handler({ projectId: "project-1", branchId: "foreign-branch" }), /BRANCH_NOT_FOUND/);
    const restore = getTool(tools, "plasmic_restore_version");
    await assert.rejects(() => restore.handler({ projectId: "project-1", branchId: "foreign-branch", version: "1.0.0" }), /BRANCH_NOT_FOUND/);
    assert.equal(mock.requests.length, 2);
    assert.ok(mock.requests.every((request) => request.path === "/api/v1/projects/project-1/branches"));
  });
});

test("branch delete defaults to dry-run and verifies one confirmed live delete", async () => {
  await withTools(async (tools, mock) => {
    const del = getTool(tools, "plasmic_delete_branch");
    const plan = await del.handler({ projectId: "project-1", branchId: "feature-1" }) as Record<string, unknown>;
    assert.equal(plan.dryRun, true);
    assert.equal(mock.deleteCalls, 0);
    await assert.rejects(() => del.handler({ projectId: "project-1", branchId: "feature-1",
      dryRun: false, confirm: false, idempotencyKey: "delete-1" }), /CONFIRMATION_REQUIRED/);
    const done = await del.handler({ projectId: "project-1", branchId: "feature-1",
      dryRun: false, confirm: true, idempotencyKey: "delete-1" }) as Record<string, unknown>;
    assert.equal(done.status, "deleted");
    assert.equal(mock.deleteCalls, 1);
    const replay = await del.handler({ projectId: "project-1", branchId: "feature-1",
      dryRun: false, confirm: true, idempotencyKey: "delete-1" }) as Record<string, unknown>;
    assert.equal(replay.status, "already-deleted");
    assert.equal(mock.deleteCalls, 1);
  });
});

test("merge refuses outstanding or unknown source and target changes", async () => {
  await withTools(async (tools, mock) => {
    const merge = getTool(tools, "plasmic_merge_branch");
    for (const [source, target] of [[true, false], [false, true], [undefined, false], [false, undefined]] as const) {
      mock.setOutstandingChanges(source, target);
      await assert.rejects(() => merge.handler({ projectId: "project-1", fromBranchId: "feature-1", toBranchId: "main", expectedSourceRevision: 4, expectedTargetRevision: 5, dryRun: false, confirm: true, idempotencyKey: "merge-outstanding-" + String(source) + "-" + String(target) }), /MERGE_PREVIEW_REFUSED/);
      assert.equal(mock.mergeCalls, 0);
    }
  });
});

test("merge is dry-run first, revision-pinned, confirmed, and read back as published", async () => {
  await withTools(async (tools, mock) => {
    const merge = getTool(tools, "plasmic_merge_branch");
    const plan = await merge.handler({ projectId: "project-1", fromBranchId: "feature-1", toBranchId: "main",
      expectedSourceRevision: 4, expectedTargetRevision: 5 }) as Record<string, unknown>;
    assert.equal(plan.dryRun, true);
    assert.equal(mock.mergeCalls, 0);
    const input = { projectId: "project-1", fromBranchId: "feature-1", toBranchId: "main",
      expectedSourceRevision: 4, expectedTargetRevision: 5, dryRun: false,
      confirm: true, idempotencyKey: "merge-1" };
    const result = await merge.handler(input) as Record<string, unknown>;
    assert.equal(result.status, "merged-and-published");
    assert.equal(result.revision, 6);
    assert.equal(result.version, "1.2.1");
    assert.equal(mock.mergeCalls, 1);
    const liveRequest = mock.requests.find((request) =>
      request.path.endsWith("/merge") && request.body?.pretend === false);
    assert.deepEqual(liveRequest?.body?.resolution, {
      expectedFromRevisionNum: 4, expectedToRevisionNum: 5, picks: {},
    });
    const replay = await merge.handler(input) as Record<string, unknown>;
    assert.equal(replay.deduped, true);
    assert.equal(mock.mergeCalls, 1);
    await assert.rejects(() => merge.handler({ ...input, expectedSourceRevision: 3, idempotencyKey: "merge-stale" }), /REVISION_DRIFT/);
    assert.equal(mock.mergeCalls, 1);
  });
});

test("version restore is dry-run first, requires confirmation and verifies the restored bundle", async () => {
  await withTools(async (tools, mock) => {
    const restore = getTool(tools, "plasmic_restore_version");
    const plan = await restore.handler({ projectId: "project-1", version: "1.0.0" }) as Record<string, unknown>;
    assert.equal(plan.dryRun, true);
    assert.equal(mock.restoreCalls, 0);
    const input = { projectId: "project-1", version: "1.0.0", expectedCurrentRevision: 5,
      dryRun: false, confirm: true, idempotencyKey: "restore-1" };
    const result = await restore.handler(input) as Record<string, unknown>;
    assert.equal(result.status, "restored-to-draft");
    assert.equal(result.revision, 6);
    assert.equal(mock.restoreCalls, 1);
    await assert.rejects(() => restore.handler({ ...input, expectedCurrentRevision: 5, idempotencyKey: "restore-stale" }), /REVISION_DRIFT/);
    assert.equal(mock.restoreCalls, 1);
  });
});

test("version restore replay returns the cached result with one upstream restore", async () => {
  await withTools(async (tools, mock) => {
    const restore = getTool(tools, "plasmic_restore_version");
    const input = { projectId: "project-1", version: "1.0.0", expectedCurrentRevision: 5,
      dryRun: false, confirm: true, idempotencyKey: "restore-replay-1" };
    const first = await restore.handler(input) as Record<string, unknown>;
    assert.equal(first.status, "restored-to-draft");
    assert.equal(first.revision, 6);
    assert.equal(mock.restoreCalls, 1);
    const replay = await restore.handler(input) as Record<string, unknown>;
    assert.equal(replay.deduped, true);
    assert.equal(replay.status, first.status);
    assert.equal(replay.revision, first.revision);
    assert.equal(replay.revisionId, first.revisionId);
    assert.equal(mock.restoreCalls, 1);
  });
});
