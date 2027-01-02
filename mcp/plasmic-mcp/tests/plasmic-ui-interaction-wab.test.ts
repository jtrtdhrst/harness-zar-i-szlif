import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient, type BundleDoc } from "../libs/plasmic-client/client.ts";
import { plasmicUiTools } from "../services/plasmic-mcp/ui-tools.ts";
import { PRODUCT_CONTACT_ACTION_PATH } from "../services/plasmic-mcp/interaction-graph.ts";

function fixture(): Record<string, Record<string, unknown>> {
  return {
    root: {
      __type: "TplTag", tag: "div", name: "Root", children: [{ __ref: "button" }],
      vsettings: [{ __ref: "rootVs" }], parent: null, uuid: "root", locked: null,
      type: "other", codeGenType: null, columnsSetting: null,
    },
    button: {
      __type: "TplTag", tag: "button", name: "Button", children: [],
      vsettings: [{ __ref: "buttonVs" }], parent: { __ref: "root" }, uuid: "button",
      locked: null, type: "other", codeGenType: null, columnsSetting: null,
    },
    rootVs: {
      __type: "VariantSetting", variants: [{ __ref: "base" }], args: [], attrs: {},
      rs: { __ref: "rootRs" }, dataCond: null, dataRep: null, text: null, columnsConfig: null,
    },
    buttonVs: {
      __type: "VariantSetting", variants: [{ __ref: "base" }], args: [],
      attrs: { title: { __ref: "titleCode" } }, rs: { __ref: "buttonRs" },
      dataCond: null, dataRep: null, text: null, columnsConfig: null,
    },
    base: { __type: "Variant", name: "base" },
    rootRs: { __type: "RuleSet", values: {}, mixins: [], animations: null },
    buttonRs: { __type: "RuleSet", values: {}, mixins: [], animations: null },
    titleCode: { __type: "CustomCode", code: String.fromCharCode(34) + "Button" + String.fromCharCode(34), fallback: null },
  };
}

function collectDangling(map: Record<string, Record<string, unknown>>): string[] {
  const known = new Set(Object.keys(map));
  const dangling = new Set<string>();
  const walk = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(walk);
      return;
    }
    if (!value || typeof value !== "object") return;
    const entry = value as Record<string, unknown>;
    if (typeof entry.__ref === "string") {
      if (!known.has(entry.__ref)) dangling.add(entry.__ref);
      return;
    }
    Object.values(entry).forEach(walk);
  };
  Object.values(map).forEach(walk);
  return [...dangling];
}

function createWab(initialRevision = 2) {
  let revision = initialRevision;
  let bundle: BundleDoc = { version: "fixture", root: "root", deps: [], map: fixture() };
  const requests: Array<{ method: string; path: string; body?: Record<string, unknown> }> = [];
  let staleNextSave = false;
  let tamperNextSave = false;
  let denyRead = false;
  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });
  const fetchImpl: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : undefined;
    requests.push({ method, path: url.pathname, body });
    assert.equal((init?.headers as Record<string, string>)?.["x-plasmic-team-token"], "test-token");
    if (denyRead && method === "GET") return json({ error: "forbidden" }, 403);
    const project = "/api/v1/projects/project-1";
    if (method === "GET" && url.pathname === project) {
      return json({
        project: { id: "project-1", name: "Fixture" },
        rev: { id: "rev-" + revision, revision, data: JSON.stringify(bundle) },
        modelVersion: 1, hostlessDataVersion: 1,
      });
    }
    if (method === "POST" && url.pathname.startsWith(project + "/revisions/")) {
      const next = Number(url.pathname.slice((project + "/revisions/").length));
      if (body?.incremental === true) return json({ error: "unexpected incremental save" }, 400);
      if (staleNextSave || next !== revision + 1) return json({ error: "revision conflict" }, 409);
      const saved = JSON.parse(String(body?.data)) as BundleDoc;
      const dangling = collectDangling(saved.map);
      if (dangling.length) return json({ error: "BundleTypeError: dangling " + dangling.join(",") }, 412);
      if (tamperNextSave) {
        const key = Object.keys(saved.map).find((candidate) =>
          saved.map[candidate]!.__type === "CustomCode" &&
          String(saved.map[candidate]!.code).includes(PRODUCT_CONTACT_ACTION_PATH));
        assert.ok(key);
        saved.map[key] = { ...saved.map[key]!, code: "tampered" };
      }
      revision = next;
      bundle = saved;
      return json({ revision });
    }
    return json({ error: "unmocked " + url.pathname }, 404);
  };
  const client = new PlasmicClient({ baseUrl: "https://wab.example.test", teamToken: "test-token", fetchImpl });
  return {
    client,
    requests,
    revision: () => revision,
    bundle: () => bundle,
    setStale: (value: boolean) => { staleNextSave = value; },
    setTamper: (value: boolean) => { tamperNextSave = value; },
    setDenyRead: (value: boolean) => { denyRead = value; },
  };
}

async function appendTool(server: ReturnType<typeof createWab>) {
  const dir = await mkdtemp(join(tmpdir(), "plasmic-interaction-"));
  const tools = plasmicUiTools({ client: server.client, stateDir: dir, auditFile: join(dir, "audit.jsonl") });
  const tool = tools.find((candidate) => candidate.name === "plasmic_append_ui_tree");
  assert.ok(tool);
  return tool;
}

test("append_ui_tree dry-run is default; live interaction write saves one full revision and replay dedupes", async () => {
  const server = createWab(2);
  const tool = await appendTool(server);
  const input = {
    projectId: "project-1", nodes: [],
    interactions: [{
      elementId: "button", event: "onClick", actionName: "customFunction",
      template: "product-contact-action", tags: ["VIP", "Lead"], points: 25,
    }],
  };
  const dry = await tool.handler(input) as Record<string, unknown>;
  assert.equal(dry.dryRun, true);
  assert.equal(dry.revision, 2);
  assert.equal(dry.interactionCount, 1);
  assert.equal(server.requests.filter((request) => request.method === "POST").length, 0);
  assert.deepEqual(server.bundle().map.button, fixture().button);
  await assert.rejects(tool.handler({ ...input, dryRun: false }), /IDEMPOTENCY_KEY_REQUIRED/);
  const liveInput = { ...input, dryRun: false, idempotencyKey: "zari-1014-key-1" };
  const live = await tool.handler(liveInput) as Record<string, unknown>;
  assert.equal(live.dryRun, false);
  assert.equal(live.revision, 3);
  assert.equal(live.deduped, false);
  assert.equal(live.interactionCount, 1);
  const posts = server.requests.filter((request) => request.method === "POST");
  assert.equal(posts.length, 1);
  assert.notEqual(posts[0]!.body?.incremental, true);
  const saved = server.bundle();
  const types = Object.values(saved.map).map((entry) => entry.__type);
  for (const expected of ["EventHandler", "Interaction", "FunctionExpr", "CustomCode"]) {
    assert.ok(types.includes(expected));
  }
  const savedVs = saved.map.buttonVs!;
  const savedAttrs = savedVs.attrs as Record<string, unknown>;
  assert.deepEqual(savedAttrs.title, { __ref: "titleCode" });
  const handlerRef = (savedAttrs.onClick as { __ref: string }).__ref;
  assert.equal(saved.map[handlerRef]!.__type, "EventHandler");
  assert.deepEqual(collectDangling(saved.map), []);
  const replay = await tool.handler(liveInput) as Record<string, unknown>;
  assert.equal(replay.deduped, true);
  assert.equal(replay.revision, 3);
  assert.equal(server.requests.filter((request) => request.method === "POST").length, 1);
  await assert.rejects(tool.handler({
    ...liveInput,
    interactions: [{ ...liveInput.interactions[0], points: 30 }],
  }), /IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_INPUT/);
  assert.equal(server.requests.filter((request) => request.method === "POST").length, 1);
});

test("stale revisions and tampered readbacks fail closed with no blind retry", async () => {
  const interaction = [{
    elementId: "button", event: "onClick", actionName: "customFunction",
    template: "product-contact-action", points: 5,
  }];
  const staleServer = createWab(4);
  const staleTool = await appendTool(staleServer);
  staleServer.setStale(true);
  await assert.rejects(staleTool.handler({
    projectId: "project-1", nodes: [], interactions: interaction,
    dryRun: false, idempotencyKey: "stale-key-1",
  }), /revision conflict|409|412/);
  assert.equal(staleServer.revision(), 4);
  assert.equal(staleServer.requests.filter((request) => request.method === "POST").length, 1);
  const tamperServer = createWab(6);
  const tamperTool = await appendTool(tamperServer);
  tamperServer.setTamper(true);
  await assert.rejects(tamperTool.handler({
    projectId: "project-1", nodes: [], interactions: interaction,
    dryRun: false, idempotencyKey: "tamper-key-1",
  }), /WRITE_READBACK_UNVERIFIED/);
  assert.equal(tamperServer.requests.filter((request) => request.method === "POST").length, 1);
});

test("WAB authorization denial surfaces without any mutation attempt", async () => {
  const server = createWab(8);
  server.setDenyRead(true);
  const tool = await appendTool(server);
  await assert.rejects(tool.handler({
    projectId: "project-1", nodes: [],
    interactions: [{
      elementId: "button", event: "onClick", actionName: "customFunction",
      template: "product-contact-action", points: 5,
    }],
    dryRun: false, idempotencyKey: "denied-key-1",
  }), /Plasmic 403/);
  assert.equal(server.requests.filter((request) => request.method === "POST").length, 0);
});
