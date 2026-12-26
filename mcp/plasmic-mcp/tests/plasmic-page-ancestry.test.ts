import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";
import { plasmicTools } from "../services/plasmic-mcp/tools.ts";
import { plasmicUiTools } from "../services/plasmic-mcp/ui-tools.ts";

type Map = Record<string, Record<string, unknown>>;

const fixture = (): Map => ({
  site: { __type: "Site", name: "Site", components: [{ __ref: "pageA" }, { __ref: "pageB" }, { __ref: "compCard" }], pageArenas: [] },
  // Page A
  pageA: { __type: "Component", uuid: "u-a", name: "PageA", pageMeta: { __ref: "pmA" }, tplTree: { __ref: "aRoot" }, variants: [{ __ref: "baseA" }] },
  pmA: { __type: "PageMeta", path: "/a" },
  baseA: { __type: "Variant", name: "base" },
  aRoot: { __type: "TplTag", tag: "div", name: "A root", children: [{ __ref: "aText" }], vsettings: [{ __ref: "aRootVs" }] },
  aRootVs: { __type: "VariantSetting", variants: [{ __ref: "baseA" }], attrs: {}, rs: { __ref: "aRootRs" } },
  aRootRs: { __type: "RuleSet", values: { display: "flex" } },
  aText: { __type: "TplTag", tag: "p", name: "A text", children: [], vsettings: [{ __ref: "aTextVs" }], parent: { __ref: "aRoot" } },
  aTextVs: { __type: "VariantSetting", variants: [{ __ref: "baseA" }], attrs: {}, rs: { __ref: "aTextRs" }, text: { __ref: "aRaw" } },
  aTextRs: { __type: "RuleSet", values: {} },
  aRaw: { __type: "RawText", text: "Hello A", markers: [] },
  // Page B (different page)
  pageB: { __type: "Component", uuid: "u-b", name: "PageB", pageMeta: { __ref: "pmB" }, tplTree: { __ref: "bRoot" }, variants: [{ __ref: "baseB" }] },
  pmB: { __type: "PageMeta", path: "/b" },
  baseB: { __type: "Variant", name: "base" },
  bRoot: { __type: "TplTag", tag: "div", name: "B root", children: [{ __ref: "bText" }], vsettings: [{ __ref: "bRootVs" }] },
  bRootVs: { __type: "VariantSetting", variants: [{ __ref: "baseB" }], attrs: {}, rs: { __ref: "bRootRs" } },
  bRootRs: { __type: "RuleSet", values: {} },
  bText: { __type: "TplTag", tag: "p", name: "B text", children: [], vsettings: [{ __ref: "bTextVs" }], parent: { __ref: "bRoot" } },
  bTextVs: { __type: "VariantSetting", variants: [{ __ref: "baseB" }], attrs: {}, rs: { __ref: "bTextRs" }, text: { __ref: "bRaw" } },
  bTextRs: { __type: "RuleSet", values: {} },
  bRaw: { __type: "RawText", text: "Hello B", markers: [] },
  // Reusable component (not a page)
  compCard: { __type: "Component", uuid: "u-card", name: "Card", tplTree: { __ref: "cardRoot" }, variants: [{ __ref: "baseCard" }] },
  baseCard: { __type: "Variant", name: "base" },
  cardRoot: { __type: "TplTag", tag: "div", name: "Card root", children: [{ __ref: "cardText" }], vsettings: [{ __ref: "cardRootVs" }] },
  cardRootVs: { __type: "VariantSetting", variants: [{ __ref: "baseCard" }], attrs: {}, rs: { __ref: "cardRootRs" } },
  cardRootRs: { __type: "RuleSet", values: { padding: "8px" } },
  cardText: { __type: "TplTag", tag: "span", name: "Card text", children: [], vsettings: [{ __ref: "cardTextVs" }], parent: { __ref: "cardRoot" } },
  cardTextVs: { __type: "VariantSetting", variants: [{ __ref: "baseCard" }], attrs: {}, rs: { __ref: "cardTextRs" }, text: { __ref: "cardRaw" } },
  cardTextRs: { __type: "RuleSet", values: {} },
  cardRaw: { __type: "RawText", text: "Card", markers: [] },
  // Foreign/unreachable
  orphan: { __type: "TplTag", tag: "div", name: "Orphan", children: [], vsettings: [] },
});

async function setup(initial: Map = fixture()) {
  let map = structuredClone(initial);
  let revision = 10;
  let saves = 0;
  const client = new PlasmicClient({ baseUrl: "https://wab.fixture.invalid", teamToken: "t", fetchImpl: async () => { throw new Error("NO_NETWORK"); } });
  Object.assign(client, {
    getProjectRev: async () => ({
      revision, revId: "rev", project: { id: "project-1", name: "Fixture" },
      bundle: { map: structuredClone(map) },
    }),
    mutate: async (_pid: string, _bid: string | undefined, fn: (b: { map: Map }) => { map?: Map; toDeleteIids?: string[] } | undefined, opts?: { dryRun?: boolean }) => {
      const patch = fn?.({ map: structuredClone(map) });
      const changed = [...Object.keys(patch?.map ?? {}), ...(patch?.toDeleteIids ?? []).map(i => `-${i}`)];
      if (!patch || changed.length === 0) return { revision, dryRun: true, changed: [] };
      if (opts?.dryRun) return { revision, dryRun: true, changed };
      saves += 1;
      map = { ...map, ...(patch.map ?? {}) };
      for (const iid of patch.toDeleteIids ?? []) delete map[iid];
      revision += 1;
      return { revision, dryRun: false, changed };
    },
  });
  const ctx = { client, stateDir: await mkdtemp(join(tmpdir(), "plasmic-ancestry-")), auditFile: join(await mkdtemp(join(tmpdir(), "plasmic-ancestry-a-")), "audit.jsonl"), agent: "test" };
  const tools = [...plasmicTools(ctx), ...plasmicUiTools(ctx)];
  const tool = (name: string) => { const t = tools.find(x => x.name === name); assert.ok(t, name); return t!; };
  return { tool, mapNow: () => map, revisionNow: () => revision, saves: () => saves };
}

test("cross-page rejection: explicit pageId rejects target from another page", async () => {
  const { tool, mapNow, saves } = await setup();
  // bText belongs to Page B; selecting Page A must reject.
  await assert.rejects(
    tool("plasmic_set_styles").handler({ projectId: "project-1", elementId: "bText", pageId: "pageA", styles: { color: "red" } }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  await assert.rejects(
    tool("plasmic_update").handler({ projectId: "project-1", elementId: "bText", pageId: "pageA", patch: { name: "x" } }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  await assert.rejects(
    tool("plasmic_delete").handler({ projectId: "project-1", elementId: "bText", pageId: "pageA" }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  // Unrelated entries preserved; no save happened.
  assert.equal(saves(), 0);
  assert.equal(mapNow().aText?.name, "A text");
  assert.equal(mapNow().bText?.name, "B text");
});

test("cross-page rejection on append/compose parent: pageId binds parent to selected page", async () => {
  const { tool, saves } = await setup();
  await assert.rejects(
    tool("plasmic_append_ui_tree").handler({
      projectId: "project-1", parentElementId: "bRoot", pageId: "pageA",
      nodes: [{ tag: "div", name: "bad" }], dryRun: true,
    }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  assert.equal(saves(), 0);
});

test("reusable component edits remain allowed when pages exist", async () => {
  const { tool, mapNow, saves } = await setup();
  // cardText is inside reusable Component (no pageMeta) while project has pages.
  const out = await tool("plasmic_update").handler({
    projectId: "project-1", elementId: "cardText", patch: { name: "Card text renamed" },
  }) as { revision: number };
  assert.equal(out.revision, 11);
  assert.equal(mapNow().cardText?.name, "Card text renamed");
  // page content untouched
  assert.equal(mapNow().aText?.name, "A text");
  assert.equal(mapNow().bText?.name, "B text");
  assert.equal(saves(), 1);
});

test("reusable component styles/edit remain allowed (no pageId)", async () => {
  const { tool, mapNow } = await setup();
  await tool("plasmic_set_styles").handler({
    projectId: "project-1", elementId: "cardRoot", styles: { color: "blue" },
  });
  const rs = mapNow().cardRootRs as { values?: Record<string, unknown> };
  assert.equal(rs.values?.color, "blue");
  assert.equal(rs.values?.padding, "8px");
});

test("RawText target is guarded: wrong page rejects, correct page allows", async () => {
  const { tool, mapNow, saves } = await setup();
  // bRaw is RawText on Page B; selecting Page A must reject (no early return).
  await assert.rejects(
    tool("plasmic_set_variant_text").handler({
      projectId: "project-1", componentId: "pageB", rawTextId: "bRaw",
      variantName: "base", text: "hijacked", pageId: "pageA",
    }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  assert.equal(mapNow().bRaw?.text, "Hello B");
  assert.equal(saves(), 0);

  // Correct page allows.
  await tool("plasmic_set_variant_text").handler({
    projectId: "project-1", componentId: "pageB", rawTextId: "bRaw",
    variantName: "base", text: "Updated B", pageId: "pageB",
  });
  assert.equal(mapNow().bRaw?.text, "Updated B");
  // Page A untouched.
  assert.equal(mapNow().aRaw?.text, "Hello A");
});

test("foreign/unreachable element is rejected even without pageId", async () => {
  const { tool, saves } = await setup();
  await assert.rejects(
    tool("plasmic_set_styles").handler({ projectId: "project-1", elementId: "orphan", styles: { color: "red" } }),
    /WRONG_PAGE_OR_FOREIGN_ELEMENT/,
  );
  assert.equal(saves(), 0);
});

test("append to selected page is allowed and preserves unrelated entries", async () => {
  const { tool, mapNow } = await setup();
  const out = await tool("plasmic_append_ui_tree").handler({
    projectId: "project-1", parentElementId: "aRoot", pageId: "pageA",
    nodes: [{ tag: "p", name: "New A", text: "new" }],
    dryRun: false, idempotencyKey: "append-a-1",
  }) as { revision: number; created: string[] };
  assert.equal(out.revision, 11);
  assert.ok(out.created.length >= 1);
  // Page B and component untouched.
  assert.equal(mapNow().bText?.name, "B text");
  assert.equal(mapNow().cardText?.name, "Card text");
  assert.equal(mapNow().bRaw?.text, "Hello B");
});

test("idempotency: same append key is deduped; changed input is rejected", async () => {
  const { tool, saves } = await setup();
  const base = {
    projectId: "project-1", parentElementId: "aRoot", pageId: "pageA",
    dryRun: false, idempotencyKey: "idem-append-1",
  };
  const first = await tool("plasmic_append_ui_tree").handler({
    ...base, nodes: [{ tag: "p", name: "One", text: "1" }],
  }) as { deduped: boolean };
  const replay = await tool("plasmic_append_ui_tree").handler({
    ...base, nodes: [{ tag: "p", name: "One", text: "1" }],
  }) as { deduped: boolean };
  assert.equal(first.deduped, false);
  assert.equal(replay.deduped, true);
  assert.equal(saves(), 1);
  await assert.rejects(
    tool("plasmic_append_ui_tree").handler({
      ...base, nodes: [{ tag: "p", name: "Two", text: "2" }],
    }),
    /IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_INPUT/,
  );
  assert.equal(saves(), 1);
});

test("revision conflict surfaces as error (no false success)", async () => {
  let map = fixture();
  let revision = 10;
  const client = new PlasmicClient({ baseUrl: "https://wab.fixture.invalid", teamToken: "t", fetchImpl: async () => { throw new Error("NO_NETWORK"); } });
  Object.assign(client, {
    getProjectRev: async () => ({ revision, revId: "rev", project: { id: "project-1", name: "Fixture" }, bundle: { map: structuredClone(map) } }),
    mutate: async () => { throw new Error("Plasmic 412 /api/v1/projects/project-1/revisions/11: revision conflict"); },
  });
  const ctx = { client, stateDir: await mkdtemp(join(tmpdir(), "plasmic-ancestry-r-")), auditFile: join(await mkdtemp(join(tmpdir(), "plasmic-ancestry-ra-")), "audit.jsonl"), agent: "test" };
  const tool = plasmicTools(ctx).find(t => t.name === "plasmic_update")!;
  await assert.rejects(
    tool.handler({ projectId: "project-1", elementId: "aText", patch: { name: "x" } }),
    /revision conflict/,
  );
  assert.equal(revision, 10);
  assert.equal(map.aText?.name, "A text");
});
