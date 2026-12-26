// ZARI-755: published-revision read and guarded publish against a stateful
// WAB REST fixture. No network, credentials or real Plasmic mutation.
import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";
import {
  diffBundles,
  pageBundleDiff,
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
  let hasPkg = opts.hasPkg ?? true;
  let nextVersion = 1;

  const setMain = (b: ReturnType<typeof bundle>, revision = mainRevision + 1) => {
    mainRevision = revision;
    mainRevId = `rev-${revision}`;
    mainBundle = b;
    revisions.set(mainRevId, { id: mainRevId, revision, data: JSON.stringify(b) });
  };
  setMain(bundle(), 22);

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
    if (url.pathname === base + "/pkg" && method === "GET") {
      return json({ pkg: hasPkg ? { id: "pkg-1", name: "Panel" } : null });
    }
    if (url.pathname === "/api/v1/pkgs/pkg-1/versions-without-data" && method === "GET") {
      return json({ pkgVersions: versions });
    }
    const revMatch = url.pathname.match(/^\/api\/v1\/projects\/project-1\/revs\/([^/]+)$/);
    if (revMatch && method === "GET") {
      const rev = revisions.get(decodeURIComponent(revMatch[1]!));
      if (!rev) return json({ error: { message: "not found" } }, 404);
      return json({ rev, project });
    }
    if (url.pathname === base + "/publish" && method === "POST") {
      if (opts.publishResponse) return json(opts.publishResponse);
      const revisionId = opts.readbackRevisionId ??
        [...revisions.values()].find((r) => r.revision === body?.revisionNum)?.id ??
        mainRevId;
      const pkg = {
        id: `pkgv-new-${++nextVersion}`,
        version: `1.${nextVersion}.0`,
        branchId: null,
        revisionId,
        createdAt: `2026-12-23T00:0${nextVersion}:00.000Z`,
      };
      versions.push(pkg);
      hasPkg = true;
      return json({ paywall: "pass", response: { pkg } });
    }
    return json({ error: { message: "unmocked route", path: url.pathname } }, 404);
  };

  const client = new PlasmicClient({
    baseUrl: "https://wab.example.test",
    teamToken: "test-token",
    fetchImpl,
  });
  return { client, requests, setMain };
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

test("a large site diff is accepted with an exact allowlist", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  const extra = siteTokens(212);
  setMain(bundle({ extra }));
  const plan = await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: Object.keys(extra),
    dryRun: true,
  });
  assert.ok("dryRun" in plan, "expected a dry-run plan");
  assert.equal(plan.diff.totalSiteChanges, 212);
  assert.equal(plan.diff.siteChanges.length, 212);
  assert.equal(plan.diff.truncated, false);
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);

  const result = live(await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: Object.keys(extra),
    confirm: true,
  }));
  assert.equal(result.status, "published");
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

test("unexpected site additions beyond index 100 are refused with no publish", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  const extra = siteTokens(212);
  extra["tok-extra-212"] = { __type: "StyleToken", name: "Late", value: "#000" };
  setMain(bundle({ extra }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: Object.keys(siteTokens(212)),
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*unexpectedSiteEntries=\[tok-extra-212\]/,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("unexpected site removals beyond index 100 are refused with no publish", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  const baseExtra = siteTokens(150);
  const currentExtra = siteTokens(150);
  delete currentExtra["tok-149"];
  // publish baseline with 150 tokens
  setMain(bundle({ extra: baseExtra }));
  // baseline has no published revision mapping in this mock? mockWab sets published rev-20 to bundle({codeA:'"published"'})
  // so baseline is rev-20 (no tokens) and current has 149 tokens; to test removal beyond 100 against baseline,
  // make published baseline include tokens and current remove one.
  // Use a direct diffBundles check for removal detection.
  const before = bundle({ extra: baseExtra });
  const after = bundle({ extra: currentExtra });
  const diff = diffBundles(before, after);
  assert.equal(diff.totalSiteChanges, 1);
  assert.deepEqual(diff.siteChanges, [
    { iid: "tok-149", type: "StyleToken", name: "Tok 149", change: "removed" },
  ]);
  // Guard path: publish against published baseline that has tokens, current removed tok-149.
  const { client: c2, requests: r2, setMain: set2 } = mockWab();
  // set published baseline by making rev-20 contain baseExtra and then publishing once; easier to use unmapped? no.
  // Simpler: use a fresh mock where we publish baseline state first.
  const ctx2 = await ctxFor(c2);
  set2(bundle({ extra: baseExtra }));
  await publishProjectRevision(ctx2, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: Object.keys(baseExtra),
    confirm: true,
  });
  // now remove tok-149 (beyond 100)
  set2(bundle({ extra: currentExtra }));
  await assert.rejects(
    publishProjectRevision(ctx2, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: [],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*tok-149:StyleToken:removed.*unexpectedSiteEntries=\[tok-149\]/s,
  );
  assert.equal(r2.filter((r) => r.method === "POST").length, 1); // only the initial publish
});

test("unexpected site modifications beyond index 100 are refused with no publish", async () => {
  const { client, requests, setMain } = mockWab();
  const ctx = await ctxFor(client);
  const baseExtra = siteTokens(150);
  const currentExtra = siteTokens(150);
  currentExtra["tok-120"] = { __type: "StyleToken", name: "Tok 120", value: "#000" };
  setMain(bundle({ extra: baseExtra }));
  await publishProjectRevision(ctx, {
    projectId: "project-1",
    expectedComponents: ["Panel użytkownika", "Google CTA"],
    expectedSiteEntries: Object.keys(baseExtra),
    confirm: true,
  });
  setMain(bundle({ extra: currentExtra }));
  await assert.rejects(
    publishProjectRevision(ctx, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: [],
      confirm: true,
    }),
    /PUBLISH_DIFF_REFUSED.*tok-120:StyleToken:modified.*unexpectedSiteEntries=\[tok-120\]/s,
  );
  assert.equal(requests.filter((r) => r.method === "POST").length, 1);
});

test("readPublishedRevision paginates site changes deterministically with a bounded default", async () => {
  const { client, setMain } = mockWab();
  setMain(bundle({ extra: siteTokens(212) }));
  const first = await readPublishedRevision(client, "project-1");
  assert.ok(!("available" in first.diff));
  const d1 = first.diff as ReturnType<typeof diffBundles>;
  assert.equal(first.siteTotal, 212);
  assert.equal(d1.totalSiteChanges, 212);
  assert.equal(d1.siteChanges.length, 100);
  assert.equal(d1.siteOffset, 0);
  assert.equal(d1.siteLimit, 100);
  assert.equal(d1.hasMore, true);
  assert.equal(d1.nextSiteOffset, 100);
  assert.equal(first.hasMore, true);
  assert.equal(first.nextSiteOffset, 100);

  const second = await readPublishedRevision(client, "project-1", undefined, { offset: 100, limit: 100 });
  const d2 = (second.diff as ReturnType<typeof diffBundles>);
  assert.equal(d2.siteChanges.length, 100);
  assert.equal(d2.siteOffset, 100);
  assert.equal(d2.hasMore, true);
  assert.equal(d2.nextSiteOffset, 200);

  const third = await readPublishedRevision(client, "project-1", undefined, { offset: 200, limit: 100 });
  const d3 = (third.diff as ReturnType<typeof diffBundles>);
  assert.equal(d3.siteChanges.length, 12);
  assert.equal(d3.siteOffset, 200);
  assert.equal(d3.hasMore, false);
  assert.equal(d3.nextSiteOffset, null);

  const allIds = [...d1.siteChanges, ...d2.siteChanges, ...d3.siteChanges].map((e) => e.iid);
  assert.deepEqual(allIds, Object.keys(siteTokens(212)));
  // stable across reads
  const firstAgain = await readPublishedRevision(client, "project-1");
  assert.deepEqual((firstAgain.diff as any).siteChanges.map((e: any) => e.iid), d1.siteChanges.map((e) => e.iid));
});

test("readPublishedRevision clamps oversized limit and defaults invalid limits", async () => {
  const { client, setMain } = mockWab();
  setMain(bundle({ extra: siteTokens(212) }));
  const oversized = await readPublishedRevision(client, "project-1", undefined, { limit: 1000000 });
  const d = oversized.diff as ReturnType<typeof diffBundles>;
  assert.equal(d.siteChanges.length, 100);
  assert.equal(d.siteLimit, 100);
  assert.equal(d.hasMore, true);

  const zero = await readPublishedRevision(client, "project-1", undefined, { limit: 0 });
  const dz = zero.diff as ReturnType<typeof diffBundles>;
  assert.equal(dz.siteChanges.length, 100);
  assert.equal(dz.siteLimit, 100);

  const negative = await readPublishedRevision(client, "project-1", undefined, { limit: -5, offset: -10 });
  const dn = negative.diff as ReturnType<typeof diffBundles>;
  assert.equal(dn.siteChanges.length, 100);
  assert.equal(dn.siteOffset, 0);
});

test("readPublishedRevision enforces pinned revision and revision id", async () => {
  const { client } = mockWab();
  const read = await readPublishedRevision(client, "project-1", undefined, { expectedRevision: 22, expectedRevisionId: "rev-22" });
  assert.equal(read.current.revision, 22);

  await assert.rejects(
    readPublishedRevision(client, "project-1", undefined, { expectedRevision: 21 }),
    /PUBLISHED_REVISION_DRIFT.*current revision 22 .*pinned revision 21/,
  );
  await assert.rejects(
    readPublishedRevision(client, "project-1", undefined, { expectedRevisionId: "rev-21" }),
    /PUBLISHED_REVISION_DRIFT.*current revision id rev-22 .*pinned revision id rev-21/,
  );
});

test("bounded refusal error does not dump every site entry", async () => {
  const { client, requests } = mockWab({ hasPkg: false });
  const ctx = await ctxFor(client);
  // first publish with many unexpected site entries (site + 212 tokens in bundle? no, default bundle has just site)
  // Build a case with 212 unexpected site changes on first publish by using a custom current bundle.
  const { client: c2, requests: r2, setMain: set2 } = mockWab();
  const ctx2 = await ctxFor(c2);
  const extra = siteTokens(212);
  set2(bundle({ extra }));
  await assert.rejects(
    publishProjectRevision(ctx2, {
      projectId: "project-1",
      expectedComponents: ["Panel użytkownika", "Google CTA"],
      expectedSiteEntries: [],
      confirm: true,
    }),
    (err: Error) => {
      assert.match(err.message, /PUBLISH_DIFF_REFUSED/);
      assert.match(err.message, /unexpectedSiteEntries=\[/);
      assert.match(err.message, /\.\.\. \(\+112 more\)/); // 212 - 100 = 112
      assert.doesNotMatch(err.message, /tok-150/); // beyond bounded listing
      assert.doesNotMatch(err.message, /tok-211/);
      assert.match(err.message, /tok-0:StyleToken:added/);
      return true;
    },
  );
  assert.equal(r2.filter((r) => r.method === "POST").length, 0);
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
});

test("readPublishedRevision ignores legacy alias pagination fields", async () => {
  const { client, setMain } = mockWab();
  setMain(bundle({ extra: siteTokens(212) }));
  const read = await readPublishedRevision(client, "project-1", undefined, {
    cursor: "100",
    page: 1,
    pageSize: 10,
    siteOffset: 100,
    siteLimit: 10,
  } as any);
  const d = read.diff as ReturnType<typeof diffBundles>;
  // aliases are ignored: default bounded page 0 is returned
  assert.equal(d.siteOffset, 0);
  assert.equal(d.siteLimit, 100);
  assert.equal(d.siteChanges.length, 100);
  assert.equal(d.siteChanges[0]?.iid, "tok-0");
});

test("pageBundleDiff returns stable bounded pages over a full diff", () => {
  const extra = siteTokens(212);
  const full = diffBundles(bundle(), bundle({ extra }));
  assert.equal(full.totalSiteChanges, 212);
  assert.equal(full.siteChanges.length, 212);
  assert.equal(full.truncated, false);

  const p0 = pageBundleDiff(full, { offset: 0, limit: 100 });
  const p1 = pageBundleDiff(full, { offset: 100, limit: 100 });
  const p2 = pageBundleDiff(full, { offset: 200, limit: 100 });
  assert.equal(p0.siteChanges.length, 100);
  assert.equal(p1.siteChanges.length, 100);
  assert.equal(p2.siteChanges.length, 12);
  assert.equal(p2.hasMore, false);
  assert.deepEqual([...p0.siteChanges, ...p1.siteChanges, ...p2.siteChanges].map((e) => e.iid), full.siteChanges.map((e) => e.iid));

  // oversized/invalid limits are clamped
  const huge = pageBundleDiff(full, { limit: 999999 });
  assert.equal(huge.siteChanges.length, 100);
  assert.equal(huge.siteLimit, 100);
  const bad = pageBundleDiff(full, { limit: 0, offset: -1 });
  assert.equal(bad.siteChanges.length, 100);
  assert.equal(bad.siteOffset, 0);
});
