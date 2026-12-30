// ZARI-229/ZARI-680 DOD-08: HTTP (Fetch) data-query capability contract over
// fixtures. The point of this file is the fail-closed behaviour: when the
// documented native data-source API is missing/denied, or the revision exposes
// no native query model, every write is refused and nothing is written. The
// upstream WAB /healthcheck publishes no version or capability flags; support
// comes from the native API plus the revision model, proved here on fixtures.
import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";
import { plasmicTools } from "../services/plasmic-mcp/tools.ts";

type Map = Record<string, Record<string, unknown>>;

const SECRET = "anon-key-must-never-be-echoed-1234";

const projectPlain = (): Map => ({
  site: { __type: "Site", name: "Site", components: [], pageArenas: [] },
  card: { __type: "Component", name: "Card", uuid: "u-card", tplTree: { __ref: "cardRoot" }, vsettings: [{ __ref: "cardVs" }] },
  cardRoot: { __type: "TplTag", tag: "div", name: "card-root", children: [], vsettings: [{ __ref: "cardVs" }] },
  cardVs: { __type: "VariantSetting", variants: [], attrs: {}, rs: { __ref: "cardRs" }, args: [] },
  cardRs: { __type: "RuleSet", values: {} },
});

const projectWithQuery = (): Map => {
  const map = projectPlain();
  map.card = { ...map.card!, dataQueries: [{ __ref: "dsTasks" }] };
  return {
    ...map,
    dsTasks: {
      __type: "ComponentDataQuery",
      uuid: "u-q1",
      name: "tasks",
      op: { __ref: "opTasks" },
    },
    opTasks: {
      __type: "DataSourceOpExpr",
      parent: null,
      sourceId: "src-main",
      opId: "op-uuid-tasks",
      opName: "get",
      templates: { path: { __ref: "tplPath" }, headers: { __ref: "tplHeaders" } },
      cacheKey: null,
      queryInvalidation: null,
      roleId: "role-reader",
    },
    tplPath: { __type: "DataSourceTemplate", fieldType: "string", value: "tasks", bindings: null },
    tplHeaders: {
      __type: "DataSourceTemplate",
      fieldType: "dict-string",
      value: JSON.stringify({ apikey: SECRET }),
      bindings: null,
    },
    viewTag: {
      __type: "TplTag", tag: "div", name: "list",
      children: [], vsettings: [{ __ref: "viewVs" }],
    },
    viewVs: {
      __type: "VariantSetting", variants: [], attrs: { items: { __ref: "exprTasks" } },
      rs: { __ref: "cardRs" }, args: [],
    },
    exprTasks: { __type: "CustomCode", code: "$q.tasks.data", fallback: null },
    plainTag: { __type: "TplTag", tag: "div", name: "plain", children: [], vsettings: [{ __ref: "plainVs" }] },
    plainVs: { __type: "VariantSetting", variants: [], attrs: {}, rs: { __ref: "cardRs" }, args: [] },
    noSettingTag: { __type: "TplTag", tag: "div", name: "no-setting", children: [], vsettings: [] },
  };
};

const scopeKey = (projectId: string, branchId?: string) =>
  branchId && branchId !== "main" ? `${projectId}@${branchId}` : projectId;

async function setup(options: {
  capability?: "observed" | "declared" | "unreachable" | "none";
  nativeApi?: "ok" | "forbidden" | "missing";
  opIdForbidden?: boolean;
  noDataSources?: boolean;
  dataSourceType?: string;
  failingWrite?: boolean;
  omitModelVersion?: boolean;
} = {}) {
  const mode = options.capability ?? "observed";
  const apiMode = options.nativeApi ?? "ok";
  const bundles: Record<string, Map> = {
    plain: projectPlain(), queries: projectWithQuery(),
    "queries@branch-a": projectWithQuery(), "queries@branch-b": projectWithQuery(),
  };
  const revisions: Record<string, number> = {
    plain: 4, queries: 9, "queries@branch-a": 9, "queries@branch-b": 9,
  };
  let mutations = 0;
  let opIdCalls = 0;
  const operationIdRequests: Array<{ sourceId: string; op: { projectId: string; name: string; templates: Record<string, string>; roleId?: string } }> = [];
  let failNext = options.failingWrite === true;
  const client = new PlasmicClient({
    baseUrl: "https://wab.fixture.invalid",
    fetchImpl: async () => { throw new Error("NO_NETWORK_IN_FIXTURE"); },
  });
  Object.assign(client, {
    getProjectRev: async (projectId: string, branchId?: string) => {
      const key = scopeKey(projectId, branchId);
      const bundle = bundles[key];
      if (!bundle) throw new Error(`Plasmic 404 /api/v1/projects/${projectId}: fixture has no such project`);
      return {
        revision: revisions[key], revId: `rev-${projectId}`,
        project: { id: projectId, name: projectId }, bundle: { map: structuredClone(bundle) },
        modelVersion: options.omitModelVersion ? undefined : 639587200, hostlessDataVersion: 12,
      };
    },
    listDataSources: async () => {
      if (apiMode === "forbidden") throw new Error("Plasmic 403 /api/v1/data-source/sources: Forbidden");
      if (apiMode === "missing") throw new Error("Plasmic 404 /api/v1/data-source/sources: Not Found");
      if (options.noDataSources) return [];
      return [{
        id: "src-main", name: "main", source: options.dataSourceType ?? "http",
        settings: { baseUrl: "https://supabase.example.pl/" },
      }];
    },
    getDataSourceOperationId: async (sourceId: string, op: { projectId: string; name: string; templates: Record<string, string>; roleId?: string }) => {
      if (options.opIdForbidden) throw new Error("Plasmic 403 /api/v1/data-source/sources/src-main/op-id: Project not allowed");
      opIdCalls += 1;
      operationIdRequests.push({ sourceId, op: structuredClone(op) });
      return `op-uuid-${op.name}`;
    },
    mutate: async (
      projectId: string,
      branchId: string | undefined,
      fn: (b: { map: Map }) => { map?: Map; toDeleteIids?: string[] } | null | Promise<{ map?: Map; toDeleteIids?: string[] } | null>,
      opts?: { dryRun?: boolean },
    ) => {
      const key = scopeKey(projectId, branchId);
      if (failNext && !opts?.dryRun) {
        failNext = false;
        // Simulate WAB's optimistic revision check.
        throw new Error(`Plasmic 412 /api/v1/projects/${projectId}/revisions/${revisions[key]! + 1}: revision conflict`);
      }
      const map = bundles[key]!;
      const patch = await fn({ map: structuredClone(map) });
      const changed = [...Object.keys(patch?.map ?? {}), ...(patch?.toDeleteIids ?? []).map((i) => `-${i}`)];
      if (!patch || changed.length === 0) return { revision: revisions[key]!, dryRun: true, changed: [] };
      if (opts?.dryRun) return { revision: revisions[key]!, dryRun: true, changed };
      mutations += 1;
      bundles[key] = { ...map, ...(patch.map ?? {}) };
      for (const iid of patch.toDeleteIids ?? []) delete bundles[key]![iid];
      revisions[key] = revisions[key]! + 1;
      return { revision: revisions[key]!, dryRun: false, changed };
    },
  });
  const probeWab = mode === "none" ? undefined : async () => {
    if (mode === "unreachable") return { error: "fetch failed: getaddrinfo ENOTFOUND plasmic.fixture.invalid" };
    // The installed upstream WAB returns a bare 200 with no version/flags.
    return mode === "declared"
      ? { status: 200, json: { version: "wab-2026.10.1", features: ["data-queries/1", "comments"] } }
      : { status: 200, json: {} };
  };
  const stateDir = await mkdtemp(join(tmpdir(), "zari229-dq-"));
  const tools = plasmicTools({
    client, stateDir, auditFile: join(stateDir, "audit.jsonl"),
    wabBaseUrl: mode === "none" ? undefined : "https://plasmic.fixture.invalid",
    ...(probeWab ? { probeWab } : {}),
  });
  const tool = (name: string) => {
    const found = tools.find((t) => t.name === name);
    assert.ok(found, `missing tool ${name}`);
    return found!;
  };
  return {
    tool,
    toolNames: tools.map((t) => t.name),
    mapNow: (projectId = "queries", branchId?: string) => bundles[scopeKey(projectId, branchId)]!,
    revisionNow: (projectId = "queries", branchId?: string) => revisions[scopeKey(projectId, branchId)]!,
    mutationCount: () => mutations,
    opIdCount: () => opIdCalls,
    operationIdRequests: () => operationIdRequests,
  };
}

function withAllowlist<T>(hosts: string, fn: () => Promise<T>): Promise<T> {
  const previous = process.env.PLASMIC_DATA_QUERY_ALLOWED_HOSTS;
  process.env.PLASMIC_DATA_QUERY_ALLOWED_HOSTS = hosts;
  return fn().finally(() => {
    if (previous === undefined) delete process.env.PLASMIC_DATA_QUERY_ALLOWED_HOSTS;
    else process.env.PLASMIC_DATA_QUERY_ALLOWED_HOSTS = previous;
  });
}

test("capabilities: the observed bare healthcheck plus the native data-source API and modelVersion supports the first query", async () => {
  const { tool } = await setup({ capability: "observed" });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "queries" }) as {
    versionStatus: string;
    wab: { version: string | null; host: string | null; declaredFeatures: string[]; probes: Array<{ path: string; status?: number }> };
    dataQueries: { supported: boolean; documentedApi: boolean; queryTypes: string[]; modelVersion: number | null; observedEntryTypes: string[] };
  };
  assert.equal(caps.versionStatus, "UNVERIFIED", "the upstream healthcheck publishes no version");
  assert.equal(caps.wab.version, null);
  assert.equal(caps.wab.host, "plasmic.fixture.invalid");
  assert.deepEqual(caps.wab.declaredFeatures, []);
  assert.deepEqual(caps.wab.probes, [
    { path: "/healthcheck", status: 200 },
    { path: "/api/v1/data-source/sources", status: 200 },
  ]);
  assert.equal(caps.dataQueries.supported, true);
  assert.equal(caps.dataQueries.documentedApi, true);
  assert.deepEqual(caps.dataQueries.queryTypes, ["ComponentDataQuery"]);
  assert.equal(caps.dataQueries.modelVersion, 639587200);
  assert.ok(caps.dataQueries.observedEntryTypes.some((t) => t.startsWith("ComponentDataQuery:")));
});

test("capabilities: a known WAB version never replaces native data-source API evidence", async () => {
  const { tool } = await setup({ capability: "declared", nativeApi: "missing" });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "queries" }) as {
    versionStatus: string; wab: { version: string | null; probes: Array<{ path: string; status?: number }> };
    dataQueries: { supported: boolean; documentedApi: boolean; reason: string };
  };
  assert.equal(caps.versionStatus, "VERIFIED");
  assert.equal(caps.wab.version, "wab-2026.10.1");
  assert.equal(caps.dataQueries.supported, false);
  assert.equal(caps.dataQueries.documentedApi, false);
  assert.match(caps.dataQueries.reason, /NATIVE_DATA_SOURCE_API_NOT_FOUND/);
  assert.ok(caps.wab.probes.some((p) => p.path === "/api/v1/data-source/sources" && p.status === 404));
});

test("capabilities: a forbidden native data-source API is fail-closed", async () => {
  const { tool } = await setup({ nativeApi: "forbidden" });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "queries" }) as {
    dataQueries: { supported: boolean; documentedApi: boolean; reason: string };
  };
  assert.equal(caps.dataQueries.supported, false);
  assert.equal(caps.dataQueries.documentedApi, false);
  assert.match(caps.dataQueries.reason, /NATIVE_DATA_SOURCE_API_FORBIDDEN/);
});

test("capabilities: an unreachable WAB build is UNVERIFIED, never assumed supported", async () => {
  const { tool } = await setup({ capability: "unreachable" });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "queries" }) as {
    versionStatus: string; wab: { version: string | null; probes: Array<{ error?: string }> };
    dataQueries: { supported: boolean; reason: string };
  };
  assert.equal(caps.versionStatus, "UNVERIFIED");
  assert.equal(caps.wab.version, null);
  assert.equal(caps.dataQueries.supported, false);
  assert.match(caps.dataQueries.reason, /WAB_HEALTHCHECK_UNREACHABLE/);
  assert.match(String(caps.wab.probes[0]!.error), /ENOTFOUND/);
});

test("capabilities: no WAB URL configured is reported, not guessed", async () => {
  const { tool } = await setup({ capability: "none" });
  const caps = await tool("plasmic_get_capabilities").handler({}) as {
    versionStatus: string; wab: { host: string | null; probes: Array<{ error?: string }> };
    dataQueries: { supported: boolean; reason: string };
  };
  assert.equal(caps.versionStatus, "UNVERIFIED");
  assert.equal(caps.wab.host, null);
  assert.equal(caps.wab.probes[0]!.error, "WAB_BASE_URL_NOT_CONFIGURED");
  assert.equal(caps.dataQueries.supported, false);
  assert.match(caps.dataQueries.reason, /WAB_BASE_URL_NOT_CONFIGURED/);
});

test("capabilities: a query-less revision with a native modelVersion supports the first query", async () => {
  const { tool } = await setup({ capability: "observed" });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "plain" }) as {
    dataQueries: { supported: boolean; reason: string; queryTypes: string[]; observedEntryTypes: string[] };
  };
  assert.equal(caps.dataQueries.supported, true);
  assert.match(caps.dataQueries.reason, /first query can be created/);
  assert.deepEqual(caps.dataQueries.queryTypes, []);
  assert.ok(caps.dataQueries.observedEntryTypes.includes("Component:1"));
});

test("capabilities: a revision without a modelVersion stays NO_QUERY_MODEL_IN_REVISION", async () => {
  const { tool } = await setup({ capability: "observed", omitModelVersion: true });
  const caps = await tool("plasmic_get_capabilities").handler({ projectId: "plain" }) as {
    dataQueries: { supported: boolean; reason: string; queryTypes: string[] };
  };
  assert.equal(caps.dataQueries.supported, false);
  assert.match(caps.dataQueries.reason, /NO_QUERY_MODEL_IN_REVISION/);
  assert.deepEqual(caps.dataQueries.queryTypes, []);
});

test("list/get: queries are readable and header values never leak", async () => {
  const { tool } = await setup({ capability: "declared" });
  const listed = await tool("plasmic_list_data_queries").handler({ projectId: "queries" }) as {
    revision: number; supported: boolean; total: number;
    queries: Array<{ id: string; type: string; url: string; headerNames: string[]; variableName: string }>;
  };
  assert.equal(listed.total, 1);
  assert.equal(listed.supported, true);
  assert.equal(listed.queries[0]!.id, "dsTasks");
  assert.deepEqual(listed.queries[0]!.headerNames, ["apikey"]);
  assert.equal(listed.queries[0]!.variableName, "tasks");
  assert.equal(JSON.stringify(listed).includes(SECRET), false, "header values must never be returned");

  const one = await tool("plasmic_get_data_query").handler({ projectId: "queries", queryId: "dsTasks" }) as {
    query: { fields: string[]; templateFields: string[]; sourceId: string; method: string };
  };
  assert.ok(one.query.fields.includes("op"), "the native query points at its DataSourceOpExpr");
  assert.deepEqual(one.query.templateFields, ["headers", "path"]);
  assert.equal(one.query.sourceId, "src-main");
  assert.equal(one.query.method, "get");
  assert.equal(JSON.stringify(one).includes(SECRET), false);

  await assert.rejects(
    tool("plasmic_get_data_query").handler({ projectId: "queries", queryId: "card" }),
    /DATA_QUERY_NOT_FOUND/,
    "a non-query entry is not a data query",
  );
});

test("writes are refused while the native data-source API is denied and nothing reaches WAB", async () => {
  const { tool, revisionNow, mutationCount } = await setup({ nativeApi: "forbidden" });
  const before = revisionNow();
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "queries", url: "https://supabase.example.pl/rest/v1/tasks", dryRun: false, idempotencyKey: "dq-1",
      }),
      /DATA_QUERY_API_UNSUPPORTED/,
    );
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { path: "rest/v1/other" }, dryRun: false, idempotencyKey: "dq-2",
      }),
      /DATA_QUERY_API_UNSUPPORTED/,
    );
    await assert.rejects(
      tool("plasmic_delete_data_query").handler({
        projectId: "queries", queryId: "dsTasks", force: true, dryRun: false, idempotencyKey: "dq-3",
      }),
      /DATA_QUERY_API_UNSUPPORTED/,
    );
    await assert.rejects(
      tool("plasmic_bind_data_query").handler({
        projectId: "queries", queryId: "dsTasks", elementId: "viewTag", propName: "items", dryRun: false, idempotencyKey: "dq-4",
      }),
      /DATA_QUERY_API_UNSUPPORTED/,
    );
  });
  assert.equal(revisionNow(), before);
  assert.equal(mutationCount(), 0);
});

test("create: dry-run is the default and a first query is created in a query-less draft", async () => {
  const { tool, mapNow, revisionNow, opIdCount } = await setup({ capability: "declared" });
  await withAllowlist("supabase.example.pl", async () => {
    const planned = await tool("plasmic_create_data_query").handler({
      projectId: "plain", componentId: "card", name: "sessions",
      url: "https://supabase.example.pl/rest/v1/sessions?select=*",
      method: "GET",
    }) as { dryRun: boolean; id: string };
    assert.equal(planned.dryRun, true);
    assert.equal(revisionNow("plain"), 4, "dry run must not write");
    assert.equal(mapNow("plain")[planned.id], undefined);
    assert.equal(opIdCount(), 0, "dry run must not create a server operation id");

    const live = await tool("plasmic_create_data_query").handler({
      projectId: "plain", componentId: "card", name: "sessions",
      url: "https://supabase.example.pl/rest/v1/sessions?select=*",
      method: "GET", dryRun: false, idempotencyKey: "create-sessions-1",
    }) as { id: string; deduped: boolean; revision: number };
    assert.equal(live.deduped, false);
    const created = mapNow("plain")[live.id]!;
    assert.equal(created.__type, "ComponentDataQuery");
    assert.equal(created.name, "sessions");
    const op = mapNow("plain")[(created.op as { __ref: string }).__ref]!;
    assert.equal(op.__type, "DataSourceOpExpr");
    assert.equal(op.sourceId, "src-main");
    assert.equal(op.opName, "get");
    assert.equal(op.opId, "op-uuid-get");
    const templates = op.templates as Record<string, { __ref: string }>;
    assert.equal(mapNow("plain")[templates.path!.__ref]!.value, "rest/v1/sessions?select=*");
    assert.deepEqual(mapNow("plain").card!.dataQueries, [{ __ref: live.id }], "the component owns the query");

    const replay = await tool("plasmic_create_data_query").handler({
      projectId: "plain", componentId: "card", name: "sessions",
      url: "https://supabase.example.pl/rest/v1/sessions?select=*",
      method: "GET", dryRun: false, idempotencyKey: "create-sessions-1",
    }) as { deduped: boolean };
    assert.equal(replay.deduped, true);
    assert.equal(revisionNow("plain"), 5, "replay is a no-op");
    assert.equal(opIdCount(), 1, "replay must not resolve another server operation id");

    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/x", method: "GET", body: { a: 1 },
      }),
      /BODY_NOT_ALLOWED_FOR_READ_METHOD/,
      "a body on a read operation is refused",
    );
    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/x", templateId: "card",
      }),
      /DATA_QUERY_NOT_FOUND/,
      "a non-query template is refused",
    );
    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/x", dataSourceId: "src-missing",
      }),
      /HTTP_DATA_SOURCE_NOT_FOUND/,
    );
  });
});

test("create: a denied operation-id call or a missing HTTP data source fails before writing", async () => {
  const denied = await setup({ capability: "observed", opIdForbidden: true });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      denied.tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/sessions",
        dryRun: false, idempotencyKey: "create-denied-opid",
      }),
      /Plasmic 403/,
      "WAB's native project/source permission check is surfaced",
    );
  });
  assert.equal(denied.revisionNow("plain"), 4);
  assert.equal(denied.mutationCount(), 0);
  assert.equal(denied.opIdCount(), 0);

  const noSource = await setup({ capability: "observed", noDataSources: true });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      noSource.tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/sessions",
      }),
      /HTTP_DATA_SOURCE_NOT_FOUND/,
    );
  });
  assert.equal(noSource.revisionNow("plain"), 4);
  assert.equal(noSource.mutationCount(), 0);

  const wrongType = await setup({ capability: "observed", dataSourceType: "supabase" });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      wrongType.tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/sessions",
        dryRun: false, idempotencyKey: "create-non-http-source",
      }),
      /HTTP_DATA_SOURCE_NOT_FOUND/,
      "a non-HTTP source with the matching URL is not an HTTP Fetch source",
    );
  });
  assert.equal(wrongType.revisionNow("plain"), 4);
  assert.equal(wrongType.mutationCount(), 0);
  assert.equal(wrongType.opIdCount(), 0);
});

test("create: componentId must be an exact Component and dataQueries must be an array", async () => {
  const { tool, mapNow, revisionNow, mutationCount, opIdCount } = await setup();
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "queries", componentId: "dsTasks", url: "https://supabase.example.pl/rest/v1/x",
        dryRun: false, idempotencyKey: "component-guard-1",
      }),
      /COMPONENT_NOT_FOUND/,
      "a ComponentDataQuery is not a Component even though its type contains 'component'",
    );
    assert.equal(opIdCount(), 0, "the component type is checked before requesting a server operation id");

    const card = mapNow("plain").card!;
    card.dataQueries = { bad: true };
    await assert.rejects(
      tool("plasmic_create_data_query").handler({
        projectId: "plain", componentId: "card", url: "https://supabase.example.pl/rest/v1/x",
        dryRun: false, idempotencyKey: "component-guard-2",
      }),
      /COMPONENT_DATA_QUERIES_INVALID/,
    );
    assert.deepEqual(mapNow("plain").card!.dataQueries, { bad: true }, "the unknown shape is preserved, not replaced");
  });
  assert.equal(revisionNow("plain"), 4);
  assert.equal(revisionNow("queries"), 9);
  assert.equal(mutationCount(), 0);
});

test("create/update: privileged keys, connection strings and non-allowlisted hosts are refused", async () => {
  const { tool, revisionNow } = await setup({ capability: "declared" });
  await withAllowlist("supabase.example.pl", async () => {
    const cases: Array<[Record<string, unknown>, RegExp]> = [
      [{ url: "https://supabase.example.pl/rest/v1/x?apikey=service_role" }, /UNSAFE_DATA_QUERY_URL/],
      [{ url: "postgresql://user:pw@db.example.pl:5432/postgres" }, /UNSAFE_DATA_QUERY_URL/],
      [{ url: "http://supabase.example.pl/rest/v1/x" }, /only https/],
      [{ url: "https://evil.example.com/rest/v1/x" }, /DATA_QUERY_HOST_NOT_ALLOWLISTED/],
      [{ url: "https://supabase.example.pl/rest/v1/x", headers: { Authorization: "Bearer service_role" } }, /UNSAFE_DATA_QUERY_HEADER/],
    ];
    for (const [args, pattern] of cases) {
      // eslint-disable-next-line no-await-in-loop
      await assert.rejects(
        tool("plasmic_create_data_query").handler({ projectId: "queries", ...args }),
        pattern,
        JSON.stringify(args),
      );
    }
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { url: "postgres://db/x" },
      }),
      /UNSAFE_DATA_QUERY_URL/,
    );
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { notAQueryField: 1 },
      }),
      /QUERY_FIELD_UNSUPPORTED/,
    );
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { body: { a: 1 }, method: "GET" },
      }),
      /BODY_NOT_ALLOWED_FOR_READ_METHOD/,
      "a body is refused even when the read method arrives later in the same patch",
    );
  });
  assert.equal(revisionNow(), 9);
});

test("update: a stale revision conflict is surfaced, never reported as success", async () => {
  const { tool, mapNow, revisionNow } = await setup({ capability: "declared", failingWrite: true });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks",
        patch: { path: "tasks-stale" },
        dryRun: false, idempotencyKey: "update-stale-1",
      }),
      /revision conflict/,
    );
  });
  assert.equal(revisionNow(), 9);
  assert.equal(mapNow().tplPath!.value, "tasks");
});

test("update: changed HTTP operation resolves a fresh WAB opId from final templates and role", async () => {
  const { tool, mapNow, revisionNow, mutationCount, opIdCount, operationIdRequests } =
    await setup({ capability: "declared" });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { method: 7 },
      }),
      /method must be a string/,
    );
    assert.equal(revisionNow(), 9);
    assert.equal(mutationCount(), 0);

    const planned = await tool("plasmic_update_data_query").handler({
      projectId: "queries", queryId: "dsTasks",
      patch: { opName: "post", path: "tasks?select=id" },
    }) as { dryRun: boolean };
    assert.equal(planned.dryRun, true);
    assert.equal(opIdCount(), 0, "dry-run must not request or persist an operation id");
    assert.equal(revisionNow(), 9);

    const updated = await tool("plasmic_update_data_query").handler({
      projectId: "queries", queryId: "dsTasks",
      patch: { opName: "post", path: "tasks?select=id" },
      dryRun: false, idempotencyKey: "update-operation-post-1",
    }) as { revision: number };
    assert.equal(updated.revision, 10);
    assert.equal(revisionNow(), 10);
    assert.equal(mutationCount(), 1);
    assert.equal(mapNow().opTasks!.opName, "post");
    assert.equal(mapNow().opTasks!.opId, "op-uuid-post");
    assert.equal(opIdCount(), 1);
    assert.deepEqual(operationIdRequests()[0], {
      sourceId: "src-main",
      op: {
        projectId: "queries",
        name: "post",
        templates: { path: "tasks?select=id", headers: JSON.stringify({ apikey: SECRET }) },
        roleId: "role-reader",
      },
    });
  });

  const wrongSource = await setup({ capability: "observed", dataSourceType: "supabase" });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      wrongSource.tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { opName: "post" },
        dryRun: false, idempotencyKey: "update-non-http-source",
      }),
      /HTTP_DATA_SOURCE_NOT_FOUND/,
    );
  });
  assert.equal(wrongSource.revisionNow(), 9);
  assert.equal(wrongSource.mutationCount(), 0);
  assert.equal(wrongSource.opIdCount(), 0);

  const malformed = await setup({ capability: "observed" });
  malformed.mapNow().opTasks!.templates = {
    path: { __ref: "tplPath" }, headers: { __ref: "missing-template" },
  };
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      malformed.tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { path: "tasks-new" },
        dryRun: false, idempotencyKey: "update-malformed-template",
      }),
      /NATIVE_QUERY_TEMPLATE_INVALID/,
    );
  });
  assert.equal(malformed.revisionNow(), 9);
  assert.equal(malformed.mutationCount(), 0);
  assert.equal(malformed.opIdCount(), 0);

  const badRole = await setup({ capability: "observed" });
  badRole.mapNow().opTasks!.roleId = 42;
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      badRole.tool("plasmic_update_data_query").handler({
        projectId: "queries", queryId: "dsTasks", patch: { opName: "post" },
        dryRun: false, idempotencyKey: "update-invalid-role",
      }),
      /NATIVE_QUERY_ROLE_INVALID/,
    );
  });
  assert.equal(badRole.revisionNow(), 9);
  assert.equal(badRole.mutationCount(), 0);
  assert.equal(badRole.opIdCount(), 0);
});

test("delete: in-use queries need force, and dry-run deletes nothing", async () => {
  const { tool, mapNow, revisionNow } = await setup({ capability: "declared" });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_delete_data_query").handler({ projectId: "queries", queryId: "dsTasks", dryRun: false, idempotencyKey: "del-1" }),
      /DATA_QUERY_IN_USE/,
      "an entry still referencing the query blocks the delete",
    );
    const planned = await tool("plasmic_delete_data_query").handler({ projectId: "queries", queryId: "dsTasks", force: true }) as {
      dryRun: boolean; changed: string[];
    };
    assert.equal(planned.dryRun, true);
    assert.equal(revisionNow(), 9);
    assert.ok(mapNow().dsTasks);
    const live = await tool("plasmic_delete_data_query").handler({
      projectId: "queries", queryId: "dsTasks", force: true, dryRun: false, idempotencyKey: "del-2",
    }) as { revision: number };
    assert.equal(live.revision, 10);
    assert.equal(mapNow().dsTasks, undefined);
    assert.equal(mapNow().opTasks, undefined);
    assert.equal(mapNow().tplPath, undefined);
    assert.deepEqual(mapNow().card!.dataQueries, [], "the owner no longer references the deleted query");
  });
});

test("bind: writes native $q data to the requested VariantSetting prop and fails closed otherwise", async () => {
  const { tool, mapNow, revisionNow, mutationCount } = await setup({ capability: "declared" });
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      tool("plasmic_bind_data_query").handler({ projectId: "queries", queryId: "dsTasks", elementId: "plainTag", propName: "items" }),
      /PROP_NOT_FOUND/,
    );
    await assert.rejects(
      tool("plasmic_bind_data_query").handler({ projectId: "queries", queryId: "dsTasks", elementId: "viewTag", propName: "wrongProp" }),
      /PROP_NOT_FOUND/,
    );
    await assert.rejects(
      tool("plasmic_bind_data_query").handler({ projectId: "queries", queryId: "dsTasks", elementId: "noSettingTag", propName: "items" }),
      /PROP_NOT_FOUND/,
    );
    mapNow().viewTag!.vsettings = [{ __ref: "viewVs" }, { __ref: "viewVsMobile" }];
    mapNow().viewVsMobile = {
      __type: "VariantSetting", variants: [],
      attrs: { items: { __ref: "exprTasks" } }, rs: { __ref: "cardRs" }, args: [],
    };
    await assert.rejects(
      tool("plasmic_bind_data_query").handler({ projectId: "queries", queryId: "dsTasks", elementId: "viewTag", propName: "items" }),
      /VARIANT_SETTING_AMBIGUOUS/,
    );
    mapNow().viewTag!.vsettings = [{ __ref: "viewVs" }];
    assert.equal(revisionNow(), 9);
    assert.equal(mutationCount(), 0, "invalid properties and settings do not mutate the bundle");

    // Create a second query with a different variable, then rebind viewTag to it.
    const created = await tool("plasmic_create_data_query").handler({
      projectId: "queries", name: "sessions", url: "https://supabase.example.pl/rest/v1/sessions",
      dryRun: false, idempotencyKey: "bind-setup-1",
    }) as { id: string };
    const bound = await tool("plasmic_bind_data_query").handler({
      projectId: "queries", queryId: created.id, elementId: "viewTag", propName: "items",
      dryRun: false, idempotencyKey: "bind-1",
    }) as { changed: string[] };
    const setting = mapNow().viewVs!;
    const newExprId = ((setting.attrs as Record<string, { __ref: string }>).items).__ref;
    assert.notEqual(newExprId, "exprTasks");
    assert.ok(bound.changed.includes(newExprId));
    assert.equal((mapNow()[newExprId] as { code: string }).code, "$q.sessions.data");
    assert.equal((mapNow().exprTasks as { code: string }).code, "$q.tasks.data", "the previous expression is untouched");
    assert.deepEqual(mapNow().viewTag!.vsettings, [{ __ref: "viewVs" }], "the TplTag points to its existing setting");
    assert.equal(Object.hasOwn(mapNow().viewTag!, "dynamicValueBinding"), false);
    const serialized = JSON.parse(JSON.stringify(mapNow())) as Map;
    assert.deepEqual(serialized.viewVs, {
      __type: "VariantSetting",
      variants: [],
      attrs: { items: { __ref: newExprId } },
      rs: { __ref: "cardRs" },
      args: [],
    });
    assert.deepEqual(serialized[newExprId], {
      __type: "CustomCode",
      code: "$q.sessions.data",
      fallback: null,
    });
    assert.equal(serialized.viewVs.attrs.items.__ref, newExprId);
    for (const [iid, entry] of Object.entries(serialized)) {
      if (entry.__type === "CustomCode") {
        assert.deepEqual(
          Object.keys(entry).sort(),
          ["__type", "code", "fallback"],
          `merged CustomCode ${iid} matches the WAB model`,
        );
      }
    }
    assert.ok(Object.hasOwn(serialized, newExprId), "the merged VariantSetting ref resolves");
  });

  const malformed = await setup({ capability: "declared" });
  malformed.mapNow().viewVs!.attrs = { items: { __ref: "missing-expression" } };
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      malformed.tool("plasmic_bind_data_query").handler({
        projectId: "queries", queryId: "dsTasks", elementId: "viewTag", propName: "items",
      }),
      /DYNAMIC_VALUE_TEMPLATE_NOT_FOUND/,
    );
  });
  assert.equal(malformed.revisionNow(), 9);
  assert.equal(malformed.mutationCount(), 0);

  const malformedSetting = await setup({ capability: "declared" });
  malformedSetting.mapNow().viewTag!.vsettings = [{ __ref: "missing-setting" }];
  await withAllowlist("supabase.example.pl", async () => {
    await assert.rejects(
      malformedSetting.tool("plasmic_bind_data_query").handler({
        projectId: "queries", queryId: "dsTasks", elementId: "viewTag", propName: "items",
      }),
      /VARIANT_SETTING_INVALID/,
    );
  });
  assert.equal(malformedSetting.revisionNow(), 9);
  assert.equal(malformedSetting.mutationCount(), 0);
});


test("idempotent data-query writes are branch-scoped with independent readback", async () => {
  const { tool, mapNow, revisionNow, mutationCount } = await setup({ capability: "declared" });
  const create = tool("plasmic_create_data_query");
  const update = tool("plasmic_update_data_query");
  const sameInput = {
    projectId: "queries", name: "crossBranch",
    url: "https://supabase.example.pl/rest/v1/cross-branch?select=*",
    dryRun: false, idempotencyKey: "dataquery-branch-scope-1",
  };
  await withAllowlist("supabase.example.pl", async () => {
    const first = await create.handler({ ...sameInput, branchId: "branch-a" }) as {
      id: string; deduped: boolean; revision: number;
    };
    assert.equal(first.deduped, false);
    assert.equal(first.revision, 10);
    assert.ok(mapNow("queries", "branch-a")[first.id]);
    assert.equal(revisionNow("queries", "branch-b"), 9);

    const second = await create.handler({ ...sameInput, branchId: "branch-b" }) as {
      id: string; deduped: boolean; revision: number;
    };
    assert.equal(second.deduped, false, "same key on another branch must execute");
    assert.equal(second.revision, 10);
    assert.notEqual(first.id, second.id, "deterministic ids must include branch identity");
    assert.ok(mapNow("queries", "branch-b")[second.id]);
    assert.equal(mapNow("queries", "branch-a")[second.id], undefined);
    assert.equal(mapNow("queries", "branch-b")[first.id], undefined);
    assert.equal(mutationCount(), 2);

    const replay = await create.handler({ ...sameInput, branchId: "branch-a" }) as { deduped: boolean };
    assert.equal(replay.deduped, true, "same-branch replay must be idempotent");
    assert.equal(mutationCount(), 2);

    const updateInput = {
      projectId: "queries", queryId: "dsTasks",
      patch: { path: "rest/v1/tasks?select=id" },
      dryRun: false, idempotencyKey: "dataquery-branch-update-1",
    };
    const updatedA = await update.handler({ ...updateInput, branchId: "branch-a" }) as {
      deduped: boolean; revision: number;
    };
    assert.equal(updatedA.deduped, false);
    assert.equal(updatedA.revision, 11);
    assert.equal(mapNow("queries", "branch-b").tplPath!.value, "tasks", "the other branch keeps its template value");

    const updatedB = await update.handler({ ...updateInput, branchId: "branch-b" }) as {
      deduped: boolean; revision: number;
    };
    assert.equal(updatedB.deduped, false);
    assert.equal(updatedB.revision, 11);
    assert.equal(mapNow("queries", "branch-a").tplPath!.value, updateInput.patch.path);
    assert.equal(mapNow("queries", "branch-b").tplPath!.value, updateInput.patch.path);
    assert.equal(mutationCount(), 4);
    const replayUpdate = await update.handler({ ...updateInput, branchId: "branch-b" }) as { deduped: boolean };
    assert.equal(replayUpdate.deduped, true);
    assert.equal(mutationCount(), 4);
    assert.equal(revisionNow("queries"), 9, "default branch stays unchanged");
  });
});

test("live stdio server exposes the data-query tools and reports UNVERIFIED without a WAB", async () => {
  const { spawn } = await import("node:child_process");
  const { dirname } = await import("node:path");
  const { fileURLToPath } = await import("node:url");
  const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
  const stateDir = await mkdtemp(join(tmpdir(), "zari229-dq-stdio-"));
  const proc = spawn(process.execPath, [join(repo, "services/plasmic-mcp/server.ts")], {
    cwd: repo,
    env: {
      ...process.env, PLASMIC_BASE_URL: "http://127.0.0.1:9", PLASMIC_STATE_DIR: stateDir,
      PLASMIC_AUDIT_FILE: join(stateDir, "audit.jsonl"), MCP_HTTP_PORT: "",
      PLASMIC_EMAIL: "", PLASMIC_PASSWORD: "", PLASMIC_TEAM_TOKEN: "", MCP_AUTH_TOKEN: "", MCP_AUTH_TOKENS: "",
    },
    stdio: ["pipe", "pipe", "pipe"],
  });
  const pending = new Map<number, (value: { result?: Record<string, unknown>; error?: { message?: string } }) => void>();
  let buffer = "";
  proc.stdout.setEncoding("utf8");
  proc.stdout.on("data", (chunk: string) => {
    buffer += chunk;
    let idx: number;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 1);
      if (!line) continue;
      try {
        const msg = JSON.parse(line) as { id?: number };
        const resolve = msg.id !== undefined ? pending.get(msg.id) : undefined;
        if (resolve && msg.id !== undefined) { pending.delete(msg.id); resolve(msg as never); }
      } catch { /* server logs on stdout */ }
    }
  });
  let nextId = 1;
  const rpc = (method: string, params: unknown) => new Promise<{ result?: Record<string, unknown>; error?: { message?: string } }>((resolve, reject) => {
    const id = nextId++;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`timeout ${method}`)); }, 20000);
    pending.set(id, (value) => { clearTimeout(timer); resolve(value); });
    proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  });
  try {
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "zari-229-dq", version: "1" } });
    proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    const list = await rpc("tools/list", {}) as { result: { tools: Array<{ name: string }> } };
    const names = list.result.tools.map((t) => t.name);
    for (const name of [
      "plasmic_get_capabilities", "plasmic_list_data_queries", "plasmic_get_data_query",
      "plasmic_create_data_query", "plasmic_update_data_query", "plasmic_delete_data_query",
      "plasmic_bind_data_query",
    ]) {
      assert.ok(names.includes(name), `missing ${name}`);
    }
    // ZARI-261 added the anchored comment write surface (5 tools): 37 -> 42.
    // ZARI-755 added published-revision read + guarded publish: 42 -> 44.
    // ZARI-823 added a typed native link Destination setter: 44 -> 45.
    // ZARI-827 added a named-variant RawText setter: 45 -> 46.
    // ZARI-946 adds version listing, branch delete/merge and version restore: 46 -> 50.
    assert.equal(names.length, 50);
    const caps = await rpc("tools/call", { name: "plasmic_get_capabilities", arguments: {} }) as {
      result?: { isError?: boolean; content?: Array<{ text?: string }> };
    };
    const payload = JSON.parse(caps.result?.content?.[0]?.text ?? "{}") as {
      ok: boolean; versionStatus: string; dataQueries: { supported: boolean; reason: string };
    };
    assert.equal(payload.ok, true);
    assert.equal(payload.versionStatus, "UNVERIFIED");
    assert.equal(payload.dataQueries.supported, false);
    assert.match(payload.dataQueries.reason, /WAB_HEALTHCHECK_UNREACHABLE/);
  } finally {
    proc.kill();
  }
});
