// ZARI-755/756: published-revision read and guarded publish (main and one
// design branch) against a stateful WAB REST fixture. No network, credentials
// or real Plasmic mutation.
import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";
import {
  diffBundles,
  publishProjectRevision,
  readPublishedRevision,
} from "../services/plasmic-mcp/publish-tools.ts";
import type { PlasmicCtx } from "../services/plasmic-mcp/tools.ts";

type EntryMap = Record<string, Record<string, unknown>>;

function bundle(
  opts: { version?: string; codeA?: string; codeB?: string; extra?: EntryMap } = {},
) {
  return {
    version: opts.version ?? "1.0.0",
    root: "site",
    deps: [],
    map: {
      site: {
        __type: "Site",
        name: "Panel site",
        components: [{ __ref: "page-a" }, { __ref: "comp-b" }],
      },
      "page-a": {
        __type: "Component",
        name: "Panel użytkownika",
        pageMeta: { __ref: "pm-a" },
        tplTree: { __ref: "tag-a" },
      },
      "pm-a": { __type: "PageMeta", path: "/panel" },
      "tag-a": { __type: "TplTag", name: "div", children: [{ __ref: "expr-a" }] },
      "expr-a": { __type: "CustomCode", code: opts.codeA ?? '"old"' },
      "comp-b": { __type: "Component", name: "Google CTA", tplTree: { __ref: "tag-b" } },
      "tag-b": { __type: "TplTag", name: "span", children: [{ __ref: "expr-b" }] },
      "expr-b": { __type: "CustomCode", code: opts.codeB ?? '"b"' },
      ...(opts.extra ?? {}),
    } as EntryMap,
  };
}

function mockWab(opts: {
  publishResponse?: unknown;
  readbackRevisionId?: string;
  deny?: boolean;
  hasPkg?: boolean;
  unmappedPublished?: boolean;
} = {}) {
  const requests: Array<{ method: string; path: string; body?: Record<string, unknown> }> = [];
  const project = { id: "project-1", name: "Panel użytkownika" };
  let mainRevision = 22;
  let mainRevId = "rev-22";
  let mainBundle = bundle();
  const revisions = new Map<string, { id: string; revision: number; data: string }>([
    ["rev-20", { id: "rev-20", revision: 20, data: JSON.stringify(bundle({ codeA: '"published"' })) }],
  ]);
  const versions: Array<{
    id: string; version: string; branchId: string | null; revisionId: string | null; createdAt: string;
  }> = [{
    id: "pkgv-1",
    version: "1.0.0",
    branchId: null,
    revisionId: opts.unmappedPublished ? null : "rev-20",
    createdAt: "2026-12-01T00:00:00.000Z",
  }];
  const branches = new Map<string, { revision: number; revId: string; bundle: ReturnType<typeof bundle> }>();
  let hasPkg = opts.hasPkg ?? true;
  let nextVersion = 1;

  const setMain = (b: ReturnType<typeof bundle>, revision = mainRevision + 1) => {
    mainRevision = revision;
    mainRevId = `rev-${revision}`;
    mainBundle = b;
    revisions.set(mainRevId, { id: mainRevId, revision, data: JSON.stringify(b) });
  };
  setMain(bundle(), 22);

  /** Add or advance a design branch; its revision numbers are branch-local. */
  const setBranch = (id: string, b: ReturnType<typeof bundle>, revision?: number) => {
    const rev = revision ?? (branches.get(id)?.revision ?? 0) + 1;
    const revId = `${id}-rev-${rev}`;
    branches.set(id, { revision: rev, revId, bundle: b });
    revisions.set(revId, { id: revId, revision: rev, data: JSON.stringify(b) });
    return { revision: rev, revId };
  };
  const addVersion = (branchId: string | null, revisionId: string) => {
    const pkg = {
      id: `pkgv-new-${++nextVersion}`,
      version: branchId ? `0.0.${nextVersion}` : `1.${nextVersion}.0`,
      branchId,
      revisionId,
      createdAt: `2026-12-23T00:0${nextVersion}:00.000Z`,
    };
    versions.push(pkg);
    hasPkg = true;
    return pkg;
  };

  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });

  const fetchImpl: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const method = init?.method ?? "GET";
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    requests.push({ method, path: url.pathname, body });
    assert.equal((init?.headers as Record<string, string>)?.["x-plasmic-team-token"], "test-token");
    if (opts.deny) return json({ error: { message: "Forbidden" } }, 403);

    const base = "/api/v1/projects/project-1";
    if (url.pathname === base && method === "GET") {
      return json({
        project,
        rev: { id: mainRevId, revision: mainRevision, data: JSON.stringify(mainBundle) },
        modelVersion: 1,
        hostlessDataVersion: 1,
      });
    }
    // The client percent-encodes the "@" project/branch separator in the path.
    const branchMatch = url.pathname.match(/^\/api\/v1\/projects\/project-1(?:%40|@)([^/]+)$/);
    if (branchMatch && method === "GET") {
      const branch = branches.get(decodeURIComponent(branchMatch[1]!));
      if (!branch) return json({ error: { message: "branch not found" } }, 404);
      return json({
        project,
        rev: { id: branch.revId, revision: branch.revision, data: JSON.stringify(branch.bundle) },
        modelVersion: 1,
        hostlessDataVersion: 1,
      });
    }
    if (url.pathname === base + "/pkg" && method === "GET") {
      return json({ pkg: hasPkg ? { id: "pkg-1", name: "Panel" } : null });
    }
    if (url.pathname === "/api/v1/pkgs/pkg-1/versions-without-data" && method === "GET") {
      const rawBranch = url.searchParams.get("branchId");
      const filterBranch = rawBranch ? (JSON.parse(rawBranch) as string) : null;
      return json({
        pkgVersions: versions.filter((v) => (v.branchId ?? null) === filterBranch),
      });
    }
    const revMatch = url.pathname.match(/^\/api\/v1\/projects\/project-1\/revs\/([^/]+)$/);
    if (revMatch && method === "GET") {
      const rev = revisions.get(decodeURIComponent(revMatch[1]!));
      if (!rev) return json({ error: { message: "not found" } }, 404);
      return json({ rev, project });
    }
    if (url.pathname === base + "/publish" && method === "POST") {
      if (opts.publishResponse) return json(opts.publishResponse);
      const branchId = typeof body?.branchId === "string" ? body.branchId : null;
      let revisionId: string;
      if (branchId) {
        const branch = branches.get(branchId);
        revisionId = opts.readbackRevisionId ??
          (branch && branch.revision === body?.revisionNum ? branch.revId : "unexpected-branch-revision");
      } else {
        revisionId = opts.readbackRevisionId ?? mainRevId;
      }
      const pkg = addVersion(branchId, revisionId);
      return json({ paywall: "pass", response: { pkg } });
    }
    return json({ error: { message: "unmocked route", path: url.pathname } }, 404);
  };

  const client = new PlasmicClient({
    baseUrl: "https://wab.example.test",
    teamToken: "test-token",
    fetchImpl,
  });
  return { client, requests, setMain, setBranch, versions };
}

async function ctxFor(client: PlasmicClient): Promise<PlasmicCtx> {
  const stateDir = await mkdtemp(join(tmpdir(), "zari-755-publish-"));
  return { client, stateDir, auditFile: join(stateDir, "audit.jsonl") };
}

type PublishOutcome = Awaited<ReturnType<typeof publishProjectRevision>>;

function live(outcome: PublishOutcome) {
  assert.ok("status" in outcome, "expected a live publish result");
  return outcome;
}

test("diff attributes an anchor-only change to its component and nothing else", () => {
  const before = bundle();
  const after = bundle({ codeA: '"new"' });
  const diff = diffBundles(before, after);
  assert.deepEqual(diff.changedComponents, [{ name: "Panel użytkownika", change: "modified" }]);
  assert.deepEqual(diff.siteChanges, []);
  assert.equal(diff.identical, false);
  assert.equal(diff.bundleVersionsMatch, true);
  assert.equal(diffBundles(before, before).identical, true);
});

test("diff catches changes shared by two components and site-level entries", () => {
  const shared = bundle({
    extra: { "expr-shared": { __type: "CustomCode", code: '"shared"' } },
  });
  shared.map["page-a"]!.tplTree = { __ref: "expr-shared" };
  shared.map["comp-b"]!.tplTree = { __ref: "expr-shared" };
  const changed = bundle({
    extra: { "expr-shared": { __type: "CustomCode", code: '"edited"' } },
  });
  changed.map["page-a"]!.tplTree = { __ref: "expr-shared" };
  changed.map["comp-b"]!.tplTree = { __ref: "expr-shared" };
  assert.deepEqual(
    diffBundles(shared, changed).changedComponents.map((c) => c.name).sort(),
    ["Google CTA", "Panel użytkownika"],
  );

  const withToken = bundle({ extra: { tok: { __type: "StyleToken", name: "Brand", value: "#000" } } });
  assert.deepEqual(diffBundles(bundle(), withToken).siteChanges, [
    { iid: "tok", type: "StyleToken", name: "Brand", change: "added" },
  ]);
});

test("published revision is read from the latest pkg version and diffed against current", async () => {
  const { client } = mockWab();
  const read = await readPublishedRevision(client, "project-1");
  assert.equal(read.published?.version, "1.0.0");
  assert.equal(read.published?.revisionId, "rev-20");
  assert.equal(read.published?.revision, 20);
  assert.equal(read.current.revision, 22);
  assert.ok(!("available" in read.diff));
  assert.deepEqual(
    (read.diff as ReturnType<typeof diffBundles>).changedComponents.map((c) => c.name),
    ["Panel użytkownika"],
  );
});

test("publish refuses without explicit confirmation and sends nothing", async () => {
  const { client, requests } = mockWab();
  const ctx = await ctxFor(client);
  await assert.rejects(
    publishProjectRevision(ctx, { projectId: "project-1", expectedComponents: ["Panel użytkownika"] }),
    /PUBLISH_CONFIRMATION_REQUIRED/,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("publish refuses when the pending diff contains an unrelated component", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"', codeB: '"new-b"' }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*unexpectedComponents=\[Google CTA:modified\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("publish refuses site-level changes", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: { tok: { __type: "StyleToken", name: "Brand", value: "#fff" } } }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*siteChanges=\[tok:StyleToken:added\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("publish refuses a diff across incomparable bundle versions", async () => {
  const { client, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ version: "2.0.0", codeA: '"new"' }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      confirm: true,
    }),
    /PUBLISH_DIFF_BUNDLE_VERSION_MISMATCH/,
  );
});

test("publish pins the exact revision and reads the published revision back", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  const result = live(await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika"],
    confirm: true,
    description: "Google CTA anchor",
  }));
  assert.equal(result.status, "published");
  assert.equal(result.revision, 23);
  assert.equal(result.previousPublished?.version, "1.0.0");
  assert.equal(result.previousPublished?.revision, 20);
  const post = requests.find((r) => r.method === "POST");
  assert.equal(post?.path, "/api/v1/projects/project-1/publish");
  assert.deepEqual(post?.body, {
    projectId: "project-1",
    revisionNum: 23,
    tags: [],
    description: "Google CTA anchor",
    hostLessPackage: false,
    waitPrefill: false,
  });
});

test("publish retry is idempotent: already-published, no second POST", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  const args = {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika"],
    confirm: true as const,
  };
  await publishProjectRevision(ctx, args);
  const retry = live(await publishProjectRevision(ctx, args));
  assert.equal(retry.status, "already-published");
  assert.equal(retry.deduped, true);
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

test("publish dry-run reports the diff and publishes nothing", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  const plan = await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika"],
    dryRun: true,
  });
  assert.ok("dryRun" in plan, "expected a dry-run plan");
  assert.equal(plan.dryRun, true);
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("a WAB paywall refusal is reported as rolled back, not published", async () => {
  const { client, setMain } = mockWab({ publishResponse: { paywall: "upsell", description: "moreSeats" } });
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika"],
      confirm: true,
    }),
    /PUBLISH_REFUSED_BY_WAB: upsell \(moreSeats\); WAB rolled the publish back/,
  );
});

test("a readback on another revision is not accepted as success", async () => {
  const { client, setMain } = mockWab({ readbackRevisionId: "rev-20" });
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika"],
      confirm: true,
    }),
    /PUBLISH_READBACK_UNVERIFIED/,
  );
});

test("foreign/unauthorized project is denied by WAB without leaking the token", async () => {
  const { client } = mockWab({ deny: true });
  const ctx = await ctxFor(client);
  const error = await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika"],
    confirm: true,
  }).catch((e: Error) => e);
  assert.ok(error instanceof Error);
  assert.match(error.message, /Plasmic 403/);
  assert.ok(!error.message.includes("test-token"));
});

test("project and branch ids are validated before any request", async () => {
  const { client, requests } = mockWab();
  await assert.rejects(readPublishedRevision(client, "project-1@main"), /INVALID_PROJECT_ID/);
  await assert.rejects(readPublishedRevision(client, "project-1", "main@x"), /INVALID_BRANCH_ID/);
  assert.equal(requests.length, 0);
});

test("a never-published project reads as no baseline and cannot publish unlisted components", async () => {
  const { client, requests } = mockWab({ hasPkg: false });
  const ctx = await ctxFor(client);
  const read = await readPublishedRevision(client, "project-1");
  assert.equal(read.published, null);
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*unexpectedComponents=\[Google CTA:added\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("an unmapped published revision is refused instead of diffing against nothing", async () => {
  const { client, requests, setMain } = mockWab({ unmappedPublished: true });
  const ctx = await ctxFor(client);
  setMain(bundle({ codeA: '"new"' }));
  const read = await readPublishedRevision(client, "project-1");
  assert.equal(read.published?.revisionId, null);
  assert.deepEqual(read.diff, { available: false, reason: "PUBLISHED_REVISION_UNMAPPED" });
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: ["site"],
      confirm: true,
    }),
    /PUBLISH_BASELINE_UNMAPPED: published version 1\.0\.0 \(pkgv-1\) has no mapped revision/,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

function siteTokens(count: number): EntryMap {
  const extra: EntryMap = {};
  for (let i = 0; i < count; i++) {
    extra[`tok-${i}`] = { __type: "StyleToken", name: `Tok ${i}`, value: "#fff" };
  }
  return extra;
}

test("an existing baseline accepts all listed site entries plus expected components", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: siteTokens(2) }));
  const args = {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: ["tok-0", "tok-1"],
    confirm: true as const,
  };
  const plan = await publishProjectRevision(ctx, { ...args, dryRun: true });
  assert.ok("dryRun" in plan, "expected a dry-run plan");
  assert.deepEqual(plan.diff.siteChanges.map((e) => e.iid), ["tok-0", "tok-1"]);
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);

  const result = live(await publishProjectRevision(ctx, args));
  assert.equal(result.status, "published");
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

test("a baseline publish refuses when one changed site iid is missing from the allowlist", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: siteTokens(2) }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: ["tok-0"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*siteChanges=\[tok-0:StyleToken:added, tok-1:StyleToken:added\].*unexpectedSiteEntries=\[tok-1\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("a baseline publish refuses an unlisted extra site iid", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: siteTokens(3) }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: ["tok-0", "tok-1"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*unexpectedSiteEntries=\[tok-2\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("a baseline publish with empty expectedSiteEntries refuses site changes", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: siteTokens(1) }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: [],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*siteChanges=\[tok-0:StyleToken:added\].*unexpectedSiteEntries=\[tok-0\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("a truncated site diff is refused even when every listed iid is allowed", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  const extra = siteTokens(101);
  setMain(bundle({ extra }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: Object.keys(extra),
      dryRun: true,
    }),
    /PUBLISH_DIFF_REFUSED.*site diff truncated/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("an already-published revision with listed site entries stays idempotent", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  setMain(bundle({ extra: siteTokens(1) }));
  const args = {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: ["tok-0"],
    confirm: true as const,
  };
  await publishProjectRevision(ctx, args);
  const retry = live(await publishProjectRevision(ctx, args));
  assert.equal(retry.status, "already-published");
  assert.equal(retry.deduped, true);
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

test("the first publish needs an explicit site-entry allowlist", async () => {
  const { client, requests } = mockWab({ hasPkg: false });
  const ctx = await ctxFor(client);
  const args = {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    confirm: true as const,
  };
  await assert.rejects(
    publishProjectRevision(ctx, args),
    /PUBLISH_DIFF_REFUSED.*siteChanges=\[site:Site:added\].*unexpectedSiteEntries=\[site\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);

  const result = live(await publishProjectRevision(ctx, { ...args, expectedSiteEntries: ["site"] }));
  assert.equal(result.status, "published");
  assert.equal(result.previousPublished, null);
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

// ZARI-756: publishing an isolated design branch that was created from the
// published main baseline. The main draft and the published main version must
// never be part of the write or of the guard's baseline.

test("branch publish ships only the expected component and leaves main untouched", async () => {
  const { client, requests, setBranch, versions } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({ codeA: '"published"', codeB: '"new-b"' }));

  const result = live(await publishProjectRevision(ctx, {
    projectId: "project-1",
    branchId: "branch-1",
    expectedComponents: ["Google CTA"],
    confirm: true,
    description: "Google CTA on isolated branch",
  }));
  assert.equal(result.status, "published");
  assert.equal(result.branchId, "branch-1");
  assert.equal(result.revision, 2);
  assert.ok(!JSON.stringify(result).includes("test-token"), "no token in the result");

  const posts = requests.filter((r) => r.method === "POST");
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0]!.body, {
    projectId: "project-1",
    revisionNum: 2,
    branchId: "branch-1",
    tags: [],
    description: "Google CTA on isolated branch",
    hostLessPackage: false,
    waitPrefill: false,
  });
  // The main draft revision is never read, and no main PkgVersion is created.
  assert.equal(
    requests.filter((r) => r.method === "GET" && r.path === "/api/v1/projects/project-1").length,
    0,
    "the main draft revision must not be read",
  );
  assert.equal(versions.filter((v) => v.branchId === null).length, 1);

  // Main keeps its published baseline and its unrelated draft revision.
  const main = await readPublishedRevision(client, "project-1");
  assert.equal(main.published?.version, "1.0.0");
  assert.equal(main.published?.revisionId, "rev-20");
  assert.equal(main.current.revision, 22);
});

test("branch publish refuses a branch with an unrelated component change", async () => {
  const { client, requests, setBranch } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({
    codeA: '"published"',
    codeB: '"new-b"',
    extra: { "new-page": { __type: "Component", name: "NewPage", tplTree: { __ref: "new-tag" } }, "new-tag": { __type: "TplTag", name: "div" } },
  }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*unexpectedComponents=\[NewPage:added\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch publish refuses a site-level change even when components are expected", async () => {
  const { client, requests, setBranch } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({
    codeA: '"published"',
    codeB: '"new-b"',
    extra: { tok: { __type: "StyleToken", name: "Brand", value: "#fff" } },
  }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      expectedSiteEntries: ["tok"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*siteChanges=\[tok:StyleToken:added\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch publish refuses when main has published past the branch baseline", async () => {
  const { client, requests, setBranch, setMain, versions } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({ codeA: '"published"', codeB: '"new-b"' }));
  // Main published a newer revision after the branch was created.
  setMain(bundle({ codeA: '"published-v2"' }), 21);
  versions.push({
    id: "pkgv-2",
    version: "1.1.0",
    branchId: null,
    revisionId: "rev-21",
    createdAt: "2026-12-20T00:00:00.000Z",
  });
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*Panel użytkownika:modified/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch publish retry is idempotent: already-published, no second POST", async () => {
  const { client, requests, setBranch } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({ codeA: '"published"', codeB: '"new-b"' }));
  const args = {
    projectId: "project-1",
    branchId: "branch-1",
    expectedComponents: ["Google CTA"],
    confirm: true as const,
  };
  await publishProjectRevision(ctx, args);
  const retry = live(await publishProjectRevision(ctx, args));
  assert.equal(retry.status, "already-published");
  assert.equal(retry.deduped, true);
  assert.equal(retry.branchId, "branch-1");
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

test("branch publish dry-run reports the diff against published main and publishes nothing", async () => {
  const { client, requests, setBranch } = mockWab();
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({ codeA: '"published"', codeB: '"new-b"' }));
  const plan = await publishProjectRevision(ctx, {
    projectId: "project-1",
    branchId: "branch-1",
    expectedComponents: ["Google CTA"],
    dryRun: true,
  });
  assert.ok("dryRun" in plan);
  assert.equal(plan.branchId, "branch-1");
  assert.deepEqual(plan.diff.changedComponents, [{ name: "Google CTA", change: "modified" }]);
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch publish readback on the wrong revision is not accepted", async () => {
  const { client, setBranch } = mockWab({ readbackRevisionId: "rev-20" });
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle({ codeA: '"published"' }));
  setBranch("branch-1", bundle({ codeA: '"published"', codeB: '"new-b"' }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      confirm: true,
    }),
    /PUBLISH_READBACK_UNVERIFIED: expected branch branch-1 revision 2/,
  );
});

test("branch publish needs a published main baseline", async () => {
  const { client, requests, setBranch } = mockWab({ hasPkg: false });
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle());
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      confirm: true,
    }),
    /BRANCH_PUBLISH_BASELINE_MISSING/,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch publish refuses an unmapped published main revision", async () => {
  const { client, requests, setBranch } = mockWab({ unmappedPublished: true });
  const ctx = await ctxFor(client);
  setBranch("branch-1", bundle());
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      branchId: "branch-1",
      expectedComponents: ["Google CTA"],
      confirm: true,
    }),
    /BRANCH_PUBLISH_BASELINE_UNMAPPED: published version 1\.0\.0 \(pkgv-1\)/,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("branch id validation rejects main, separators and empty values before any request", async () => {
  const { client, requests } = mockWab();
  const ctx = await ctxFor(client);
  for (const branchId of ["main", "main@x", " ", " branch-1"]) {
    await assert.rejects(
      publishProjectRevision(ctx, {
        projectId: "project-1",
        branchId,
        expectedComponents: ["Google CTA"],
        confirm: true,
      }),
      /INVALID_BRANCH_ID/,
    );
  }
  assert.equal(requests.length, 0);
});
