/**
 * DOD-08: HTTP (Fetch) data queries through MCP only.
 *
 * Honest capability model:
 *   - The adapter never assumes that a self-hosted WAB build supports HTTP data
 *     queries. Support is proven by the documented native data-source API
 *     (GET /api/v1/data-source/sources succeeds for this principal) AND the
 *     live revision exposing the native query model (modelVersion).
 *   - /healthcheck is observed but never required to declare a feature: the
 *     current upstream WAB returns a bare 200 with no version or capability
 *     flags. A version string is reported when present and never invented.
 *   - When a precondition is missing, every write is refused with a named
 *     DATA_QUERY_API_UNSUPPORTED reason and the exact observation that failed.
 *     No undocumented bundle shape is ever created to manufacture a PASS.
 *   - Query entries are never authored from scratch: create copies the
 *     structure of an existing query in the same revision and only overwrites
 *     fields the template already exposes.
 *
 * Secret boundary: request headers are accepted for writes but are never
 * returned; reads report header names only. `service_role`, database
 * connection strings and non-allowlisted hosts are rejected outright.
 */
import { z } from "zod";
import { idempotent } from "@design-stack/contracts/idempotency";
import { sha256 } from "@design-stack/contracts/sync";
import type { ToolDef } from "@design-stack/mcp-server";
import type { BundleDoc } from "@design-stack/plasmic-client";
import { writeOp, type PlasmicCtx, type WabProbeResult } from "./tools.ts";
import { assertPageAncestry } from "./page-ancestry.ts";

type Entry = Record<string, unknown>;
type EntryMap = Record<string, Entry>;

/** Entry types that carry a data query/HTTP fetch definition. */
const QUERY_TYPE_PATTERN = /(data[-_]?(source|query)|http[-_]?fetch|fetch[-_]?query)/i;

const MAX_TYPES = 40;

const isObj = (v: unknown): v is Entry => !!v && typeof v === "object" && !Array.isArray(v);
const refId = (v: unknown): string | undefined =>
  isObj(v) && typeof v.__ref === "string" ? v.__ref : undefined;
const typeOf = (v: unknown): string => (isObj(v) ? String(v.__type ?? "") : "");

export interface CapabilityVerdict {
  versionStatus: "VERIFIED" | "UNVERIFIED";
  wab: {
    host: string | null;
    version: string | null;
    declaredFeatures: string[];
    probes: Array<{ path: string; status?: number; error?: string }>;
  };
  dataQueries: {
    supported: boolean;
    documentedApi: boolean;
    reason: string;
    queryTypes: string[];
    observedEntryTypes: string[];
    modelVersion: number | null;
    hostlessDataVersion: number | null;
  };
}

function hostOf(url: string | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).host;
  } catch {
    return null;
  }
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string");
}

function pickVersion(json: unknown): { version: string | null; features: string[] } {
  if (!isObj(json)) return { version: null, features: [] };
  for (const key of ["version", "wabVersion", "build", "gitSha", "revision"]) {
    const value = json[key];
    if (typeof value === "string" && value.trim()) {
      return { version: value.trim(), features: declaredFeatures(json) };
    }
  }
  return { version: null, features: declaredFeatures(json) };
}

function declaredFeatures(json: unknown): string[] {
  if (!isObj(json)) return [];
  const direct = [...stringArray(json.features), ...stringArray(json.capabilities)];
  if (isObj(json.dataQueries) && json.dataQueries.enabled === true) direct.push("dataQueries.enabled");
  return direct;
}

async function defaultProbe(baseUrl: string, path: string): Promise<WabProbeResult> {
  try {
    const res = await fetch(`${baseUrl}${path}`, { method: "GET" });
    const text = await res.text();
    let json: unknown;
    try {
      json = JSON.parse(text);
    } catch {
      json = undefined;
    }
    return { status: res.status, ...(json !== undefined ? { json } : {}) };
  } catch (err) {
    return { error: String(err instanceof Error ? err.message : err).slice(0, 200) };
  }
}

function entryTypeHistogram(map: EntryMap): string[] {
  const counts = new Map<string, number>();
  for (const entry of Object.values(map)) {
    const type = typeOf(entry);
    if (!type) continue;
    counts.set(type, (counts.get(type) ?? 0) + 1);
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, MAX_TYPES)
    .map(([type, count]) => `${type}:${count}`);
}

/**
 * WAB's project-bundle query model. A data query is a ComponentDataQuery on a
 * Component; its HTTP operation is a referenced DataSourceOpExpr whose argument
 * values are referenced DataSourceTemplate entries. `DataSource` is a WAB
 * server entity, not a bundle model class, so it is never accepted here.
 */
export const NATIVE_QUERY_TYPE = "ComponentDataQuery";
export const NATIVE_OP_TYPE = "DataSourceOpExpr";
export const NATIVE_TEMPLATE_TYPE = "DataSourceTemplate";
const HTTP_OPS = new Set(["get", "post", "put", "delete", "patch"]);
const TEMPLATE_FIELD_TYPES: Record<string, string> = {
  path: "string",
  params: "dict-string",
  headers: "dict-string",
  body: "http-body",
};

function isQueryEntry(entry: unknown): boolean {
  return typeOf(entry) === NATIVE_QUERY_TYPE;
}

export function queryEntries(map: EntryMap): Array<{ iid: string; entry: Entry }> {
  return Object.entries(map)
    .filter(([, entry]) => isQueryEntry(entry))
    .map(([iid, entry]) => ({ iid, entry }));
}

interface NativeQuery {
  iid: string;
  query: Entry;
  opIid: string | null;
  op: Entry | null;
  templates: Record<string, unknown>;
}

function nativeQuery(map: EntryMap, iid: string): NativeQuery | null {
  const query = map[iid];
  if (!query || !isQueryEntry(query)) return null;
  const opIid = refId(query.op) ?? null;
  const op = opIid ? map[opIid] ?? null : null;
  const templates = op && isObj(op.templates) ? op.templates : {};
  return { iid, query, opIid, op, templates };
}

function requireNativeQuery(map: EntryMap, iid: string, tool: string): NativeQuery {
  const found = nativeQuery(map, iid);
  if (!found) {
    throw new Error(
      `DATA_QUERY_NOT_FOUND "${iid}" (${tool}): no ${NATIVE_QUERY_TYPE} entry with that id`,
    );
  }
  if (!found.op || !found.opIid || typeOf(found.op) !== NATIVE_OP_TYPE) {
    throw new Error(
      `NATIVE_QUERY_OP_MISSING "${iid}": the query has no ${NATIVE_OP_TYPE} operation; configure it in Studio first`,
    );
  }
  return found;
}

function templateValue(map: EntryMap, templates: Record<string, unknown>, field: string): string | undefined {
  const entry = map[refId(templates[field]) ?? ""];
  return entry && typeof entry.value === "string" ? entry.value : undefined;
}

function templateFieldType(map: EntryMap, templates: Record<string, unknown>, field: string): string {
  const entry = map[refId(templates[field]) ?? ""];
  return entry && typeof entry.fieldType === "string"
    ? entry.fieldType
    : TEMPLATE_FIELD_TYPES[field] ?? "string";
}

function nativeTemplateValues(map: EntryMap, templates: Record<string, unknown>): Record<string, string> {
  const values = Object.create(null) as Record<string, string>;
  for (const [field, ref] of Object.entries(templates)) {
    const iid = refId(ref);
    const entry = iid ? map[iid] : undefined;
    if (!entry || typeOf(entry) !== NATIVE_TEMPLATE_TYPE || typeof entry.value !== "string") {
      throw new Error(`NATIVE_QUERY_TEMPLATE_INVALID "${field}": expected a ${NATIVE_TEMPLATE_TYPE} reference with a string value`);
    }
    values[field] = entry.value;
  }
  return values;
}

function jsonObject(value: string | undefined): Record<string, unknown> | null {
  if (!value) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return isObj(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function headerNamesFromTemplate(map: EntryMap, templates: Record<string, unknown>): string[] {
  return Object.keys(jsonObject(templateValue(map, templates, "headers")) ?? {});
}

function toVarName(input: string): string {
  const words = input.trim().split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (words.length === 0) return "query";
  const joined = words
    .map((word, index) => (index === 0 ? word : word[0]!.toUpperCase() + word.slice(1)))
    .join("");
  return /^[0-9]/.test(joined) ? `q${joined}` : joined;
}

function uniqueVarName(existing: string[], desired: string): string {
  if (!existing.includes(desired)) return desired;
  let suffix = 2;
  while (existing.includes(`${desired}${suffix}`)) suffix += 1;
  return `${desired}${suffix}`;
}

function componentQueryNames(map: EntryMap, component: Entry): string[] {
  const refs = Array.isArray(component.dataQueries) ? component.dataQueries : [];
  return refs
    .map((ref) => map[refId(ref) ?? ""])
    .filter((entry): entry is Entry => !!entry && isQueryEntry(entry))
    .map((entry) => (typeof entry.name === "string" ? entry.name : ""))
    .filter(Boolean);
}

function findOwningComponent(map: EntryMap, queryIid: string): { iid: string; component: Entry } | null {
  for (const [iid, entry] of Object.entries(map)) {
    if (typeOf(entry) !== "Component") continue;
    const refs = Array.isArray(entry.dataQueries) ? entry.dataQueries : [];
    if (refs.some((ref) => refId(ref) === queryIid)) return { iid, component: entry };
  }
  return null;
}

function nativeComponentDataQueries(component: Entry, iid: string): unknown[] {
  if (component.dataQueries === undefined) return [];
  if (!Array.isArray(component.dataQueries)) {
    throw new Error(
      `COMPONENT_DATA_QUERIES_INVALID "${iid}" (${typeOf(component)}): dataQueries must be an array of query references, found ${typeof component.dataQueries}`,
    );
  }
  return component.dataQueries;
}

function resolveComponent(
  map: EntryMap,
  requestedId: string | undefined,
  templateQueryIid: string | null,
): { iid: string; component: Entry } {
  if (requestedId) {
    const component = map[requestedId];
    if (!component || typeOf(component) !== "Component") {
      throw new Error(`COMPONENT_NOT_FOUND "${requestedId}": expected a Component entry`);
    }
    nativeComponentDataQueries(component, requestedId);
    return { iid: requestedId, component };
  }
  if (templateQueryIid) {
    const owner = findOwningComponent(map, templateQueryIid);
    if (owner) return owner;
  }
  throw new Error(
    "COMPONENT_ID_REQUIRED: pass componentId (the component that owns the first data query)",
  );
}

function httpOpName(input: { opName?: string; method?: string }, templateOpName?: string): string {
  const opName = (input.opName ?? input.method?.toLowerCase() ?? templateOpName ?? "get").toLowerCase();
  if (!HTTP_OPS.has(opName)) {
    throw new Error(`HTTP_OP_UNSUPPORTED "${opName}": expected one of ${[...HTTP_OPS].join(", ")}`);
  }
  return opName;
}

function httpTemplates(input: {
  path: string;
  params?: Record<string, unknown>;
  headers?: Record<string, string>;
  body?: unknown;
}): Record<string, string> {
  const templates: Record<string, string> = { path: input.path };
  if (input.params !== undefined) templates.params = JSON.stringify(input.params);
  if (input.headers !== undefined) templates.headers = JSON.stringify(input.headers);
  if (input.body !== undefined) templates.body = JSON.stringify(input.body);
  return templates;
}

interface HttpSource {
  id: string;
  baseUrl: string;
}

async function listHttpSources(client: PlasmicCtx["client"]): Promise<HttpSource[]> {
  const rows = await client.listDataSources();
  const sources: HttpSource[] = [];
  for (const row of rows) {
    if (typeof row.id !== "string" || row.source !== "http" || !isObj(row.settings)) continue;
    const baseUrl = typeof row.settings.baseUrl === "string" ? row.settings.baseUrl : undefined;
    if (!baseUrl) continue;
    try {
      const parsed = new URL(baseUrl);
      if (parsed.protocol !== "https:") continue;
      sources.push({ id: row.id, baseUrl: baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/` });
    } catch {
      // A malformed configured base URL is not a usable HTTP data source.
    }
  }
  return sources;
}

async function resolveHttpSource(
  client: PlasmicCtx["client"],
  requestedId: string | undefined,
  targetUrl: string | undefined,
): Promise<HttpSource> {
  const sources = await listHttpSources(client);
  if (requestedId) {
    const found = sources.find((source) => source.id === requestedId);
    if (!found) {
      throw new Error(
        `HTTP_DATA_SOURCE_NOT_FOUND "${requestedId}": configured sources: ${sources.map((s) => s.id).join(", ") || "none"}`,
      );
    }
    return found;
  }
  if (targetUrl) {
    const matches = sources
      .filter((source) => targetUrl === source.baseUrl.slice(0, -1) || targetUrl.startsWith(source.baseUrl))
      .sort((a, b) => b.baseUrl.length - a.baseUrl.length);
    if (matches.length === 1) return matches[0]!;
    if (matches.length > 1) {
      throw new Error(
        `HTTP_DATA_SOURCE_AMBIGUOUS: pass dataSourceId (candidates: ${matches.map((s) => s.id).join(", ")})`,
      );
    }
    let origin = "the requested URL";
    try {
      origin = new URL(targetUrl).origin;
    } catch {
      // The target is validated separately; keep the message generic here.
    }
    throw new Error(
      `HTTP_DATA_SOURCE_NOT_FOUND: no configured HTTP data source baseUrl matches ${origin} (configured: ${sources.map((s) => s.id).join(", ") || "none"})`,
    );
  }
  if (sources.length === 1) return sources[0]!;
  throw new Error(
    `DATA_SOURCE_ID_REQUIRED: pass dataSourceId or an absolute url (configured: ${sources.map((s) => s.id).join(", ") || "none"})`,
  );
}

function joinBase(baseUrl: string, path: string): string {
  return new URL(path.replace(/^\/+/, ""), baseUrl).toString();
}

function pathFromUrl(url: string, baseUrl: string): string {
  const target = new URL(url);
  const base = new URL(baseUrl);
  if (target.origin !== base.origin) {
    throw new Error(`URL_NOT_UNDER_DATA_SOURCE_BASE: ${target.origin} != ${base.origin}`);
  }
  const basePath = base.pathname.endsWith("/") ? base.pathname : `${base.pathname}/`;
  if (!target.pathname.startsWith(basePath)) {
    throw new Error(`URL_NOT_UNDER_DATA_SOURCE_BASE: ${target.pathname} is outside ${base.pathname}`);
  }
  return `${target.pathname.slice(basePath.length)}${target.search}`;
}

/**
 * Read-only capability verdict. Never cached: an upgrade of the deployed WAB
 * build must be able to enable the write path without a code change.
 */
export async function probeCapabilities(
  ctx: PlasmicCtx,
  model?: { projectId: string; branchId?: string },
): Promise<CapabilityVerdict> {
  const probes: CapabilityVerdict["wab"]["probes"] = [];
  let version: string | null = null;
  let features: string[] = [];
  let healthOk = false;

  if (!ctx.probeWab && !ctx.wabBaseUrl) {
    probes.push({ path: "/healthcheck", error: "WAB_BASE_URL_NOT_CONFIGURED" });
  } else {
    const probe = ctx.probeWab ?? ((path: string) => defaultProbe(ctx.wabBaseUrl as string, path));
    const result = await probe("/healthcheck");
    probes.push({ path: "/healthcheck", ...(result.status !== undefined ? { status: result.status } : {}), ...(result.error ? { error: result.error } : {}) });
    healthOk = result.status === 200;
    const picked = pickVersion(result.json);
    version = picked.version;
    features = picked.features;
  }

  let queryTypes: string[] = [];
  let observedEntryTypes: string[] = [];
  let modelVersion: number | null = null;
  let hostlessDataVersion: number | null = null;
  let revisionError: string | undefined;
  let nativeApiError: string | undefined;

  if (model) {
    try {
      const rev = await ctx.client.getProjectRev(model.projectId, model.branchId);
      const map = rev.bundle.map as EntryMap;
      queryTypes = [...new Set(queryEntries(map).map(({ entry }) => typeOf(entry)))].sort();
      observedEntryTypes = entryTypeHistogram(map);
      modelVersion = rev.modelVersion ?? null;
      hostlessDataVersion = rev.hostlessDataVersion ?? null;
    } catch (err) {
      revisionError = String(err instanceof Error ? err.message : err).slice(0, 200);
    }

    // Version-compatible native evidence: the documented workspace data-source
    // route exists and this principal may read it. Upstream WAB does not
    // publish capability flags on /healthcheck, so none are required.
    try {
      await ctx.client.listDataSources();
      probes.push({ path: "/api/v1/data-source/sources", status: 200 });
    } catch (err) {
      nativeApiError = String(err instanceof Error ? err.message : err).slice(0, 200);
      const status = /^Plasmic (\d{3})\b/.exec(nativeApiError)?.[1];
      probes.push({
        path: "/api/v1/data-source/sources",
        ...(status ? { status: Number(status) } : {}),
        error: nativeApiError,
      });
    }
  }

  const documentedApi = !!model && !nativeApiError;
  const reasons: string[] = [];
  if (!healthOk) {
    const failed = probes[0];
    reasons.push(
      `WAB_HEALTHCHECK_UNREACHABLE: ${failed?.error ?? `status ${failed?.status ?? "unknown"}`}`,
    );
  } else if (!documentedApi) {
    const status = /^Plasmic (\d{3})\b/.exec(nativeApiError ?? "")?.[1];
    const code =
      status === "401" ? "NATIVE_DATA_SOURCE_API_UNAUTHORIZED"
        : status === "403" ? "NATIVE_DATA_SOURCE_API_FORBIDDEN"
          : status === "404" ? "NATIVE_DATA_SOURCE_API_NOT_FOUND"
            : "NATIVE_DATA_SOURCE_API_UNAVAILABLE";
    reasons.push(
      `${code}: GET /api/v1/data-source/sources failed (${nativeApiError ?? "not checked"})`,
    );
  }
  if (!model) reasons.push("REVISION_MODEL_NOT_PROVIDED");
  if (revisionError) reasons.push(`REVISION_READ_FAILED: ${revisionError}`);
  // A query-less draft is the normal state before the first query. The native
  // model is identified by the revision's modelVersion, so the first query can
  // be created without copying an existing one.
  const nativeModelKnown = !!model && !revisionError && modelVersion !== null;
  if (model && !revisionError && queryTypes.length === 0 && !nativeModelKnown) {
    reasons.push(
      `NO_QUERY_MODEL_IN_REVISION: no entry type matches a data query/HTTP fetch model and the revision publishes no modelVersion (observed types: ${observedEntryTypes.slice(0, 12).join(", ") || "none"})`,
    );
  }

  const supported = healthOk && documentedApi && (queryTypes.length > 0 || nativeModelKnown);
  return {
    versionStatus: version ? "VERIFIED" : "UNVERIFIED",
    wab: {
      host: hostOf(ctx.wabBaseUrl),
      version,
      declaredFeatures: features,
      probes,
    },
    dataQueries: {
      supported,
      documentedApi,
      reason: supported
        ? queryTypes.length > 0
          ? `native WAB data-source API verified and the revision contains an HTTP data-query model (${queryTypes.join(", ")})`
          : `native WAB data-source API verified; the revision exposes native modelVersion ${modelVersion} with no query yet, so a first query can be created`
        : reasons.join(" | ") || "UNVERIFIED",
      queryTypes,
      observedEntryTypes,
      modelVersion,
      hostlessDataVersion,
    },
  };
}

function requireSupported(verdict: CapabilityVerdict, operation: string): void {
  if (!verdict.dataQueries.supported) {
    throw new Error(
      `DATA_QUERY_API_UNSUPPORTED (${operation}): ${verdict.dataQueries.reason}. ` +
      `WAB version: ${verdict.wab.version ?? "UNVERIFIED"}. No bundle shape is injected to fake support.`,
    );
  }
}

const SECRET_TOKENS = /service_role|postgres(ql)?:\/\/|password=|secret=|bearer\s+[A-Za-z0-9._-]{8,}/i;

export function assertSafeHttpFetchTarget(url: string): URL {
  if (SECRET_TOKENS.test(url)) {
    throw new Error("UNSAFE_DATA_QUERY_URL: a connection string, service_role key or inline secret is not allowed in a client HTTP query");
  }
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new Error("INVALID_DATA_QUERY_URL");
  }
  if (parsed.protocol !== "https:") {
    throw new Error("UNSAFE_DATA_QUERY_URL: only https endpoints are allowed");
  }
  const allowed = (process.env.PLASMIC_DATA_QUERY_ALLOWED_HOSTS ?? "")
    .split(",")
    .map((host) => host.trim().toLowerCase())
    .filter(Boolean);
  if (allowed.length === 0) {
    throw new Error(
      "DATA_QUERY_HOST_NOT_ALLOWLISTED: set PLASMIC_DATA_QUERY_ALLOWED_HOSTS to the verified self-hosted REST hosts",
    );
  }
  if (!allowed.includes(parsed.host.toLowerCase())) {
    throw new Error(`DATA_QUERY_HOST_NOT_ALLOWLISTED: ${parsed.host}`);
  }
  return parsed;
}

function assertSafeHeaders(headers: Record<string, string> | undefined): void {
  if (!headers) return;
  for (const [name, value] of Object.entries(headers)) {
    if (SECRET_TOKENS.test(value)) {
      throw new Error(`UNSAFE_DATA_QUERY_HEADER "${name}": privileged key or connection string is not allowed`);
    }
  }
}

/** Field names the adapter is willing to overwrite on a query entry. */
const WRITABLE_FIELDS = new Set(["url", "path", "method", "opName", "headers", "params", "name", "body"]);

function summarizeQuery(map: EntryMap, iid: string, entry: Entry) {
  const native = nativeQuery(map, iid);
  if (native) {
    const headers = isObj(entry.headers) ? Object.keys(entry.headers) : [];
    return {
      id: iid,
      type: typeOf(entry),
      name: typeof entry.name === "string" ? entry.name : null,
      url: null,
      method: typeof native.op?.opName === "string" ? native.op.opName : null,
      variableName: typeof entry.name === "string" ? entry.name : null,
      headerNames: headerNamesFromTemplate(map, native.templates),
      fields: Object.keys(entry).sort(),
      sourceId: typeof native.op?.sourceId === "string" ? native.op.sourceId : null,
      templateFields: Object.keys(native.templates).sort(),
      ...(headers.length ? { legacyHeaderNames: headers } : {}),
    };
  }
  const headers = isObj(entry.headers) ? Object.keys(entry.headers) : [];
  return {
    id: iid,
    type: typeOf(entry),
    name: typeof entry.name === "string" ? entry.name : null,
    url: typeof entry.url === "string" ? entry.url : null,
    method: typeof entry.method === "string" ? entry.method : null,
    variableName:
      typeof entry.variableName === "string"
        ? entry.variableName
        : typeof entry.variable === "string" ? entry.variable : null,
    headerNames: headers,
    fields: Object.keys(entry).sort(),
  };
}

export function plasmicDataQueryTools(ctx: PlasmicCtx): ToolDef[] {
  const c = ctx.client;
  const write = async (
    tool: string, projectId: string, branchId: string | undefined, target: string,
    payload: unknown, idem: string | undefined, preview: boolean,
    perform: () => Promise<{ revision: number; dryRun: boolean; changed: string[] }>,
  ) => {
    const branch = branchId ?? "main";
    const inputHash = sha256(JSON.stringify({ tool, projectId, branch, target, payload }));
    const op = () => writeOp(ctx, tool, projectId, target, JSON.stringify({ tool, branch, target, inputHash }), perform);
    if (preview) return { ...(await op()), deduped: false };
    const cacheKey = ["live", tool, projectId, branch, idem].join(":");
    const value = await idempotent(ctx.stateDir + "/idempotency", cacheKey, async () => ({ inputHash, effect: await op() }));
    if (value.result.inputHash !== inputHash) {
      throw new Error("IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_INPUT");
    }
    return { ...value.result.effect, deduped: value.deduped };
  };

  return [
    {
      name: "plasmic_get_capabilities",
      annotations: { readOnlyHint: true },
      description:
        "Read-only capability report for this adapter: configured WAB host, build/version as published by the server, declared capability features, and whether the live revision exposes an HTTP data-query model. Reports UNVERIFIED instead of inventing support.",
      schema: {
        projectId: z.string().min(1).optional(),
        branchId: z.string().optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string | undefined;
        return probeCapabilities(ctx, projectId ? { projectId, branchId: a.branchId as string | undefined } : undefined);
      },
    },
    {
      name: "plasmic_list_data_queries",
      annotations: { readOnlyHint: true },
      description:
        "List data queries (HTTP Fetch) present in one project branch revision. Reports an empty list plus the capability reason when the revision exposes no supported query model; header values are never returned.",
      schema: {
        projectId: z.string().min(1),
        branchId: z.string().optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string | undefined;
        const verdict = await probeCapabilities(ctx, { projectId, branchId });
        const rev = await c.getProjectRev(projectId, branchId);
        const map = rev.bundle.map as EntryMap;
        const queries = queryEntries(map).map(({ iid, entry }) => summarizeQuery(map, iid, entry));
        return {
          revision: rev.revision,
          supported: verdict.dataQueries.supported,
          capabilityReason: verdict.dataQueries.reason,
          queryTypes: verdict.dataQueries.queryTypes,
          total: queries.length,
          queries,
        };
      },
    },
    {
      name: "plasmic_get_data_query",
      annotations: { readOnlyHint: true },
      description:
        "Read one data query by id from the live revision: url, method, header names, declared fields and bound variable name. Header values and secrets are never returned.",
      schema: {
        projectId: z.string().min(1),
        queryId: z.string().min(1),
        branchId: z.string().optional(),
      },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const map = rev.bundle.map as EntryMap;
        const entry = map[a.queryId as string];
        if (!entry || !isQueryEntry(entry)) {
          throw new Error(`DATA_QUERY_NOT_FOUND "${a.queryId}" — list ids with plasmic_list_data_queries`);
        }
        return { revision: rev.revision, query: summarizeQuery(map, a.queryId as string, entry) };
      },
    },
    {
      name: "plasmic_create_data_query",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      description:
        "Create an HTTP Fetch data query in the native WAB model (ComponentDataQuery + DataSourceOpExpr + DataSourceTemplate), including the FIRST query in a query-less draft (dryRun default). WAB's data-source op-id endpoint owns the operation UUID. Refused with DATA_QUERY_API_UNSUPPORTED unless the deployed WAB declares data-query capability; the configured HTTP base URL and host allowlist are verified before any write.",
      schema: {
        projectId: z.string().min(1),
        branchId: z.string().optional(),
        componentId: z.string().optional().describe("Component that owns the query (required for a first query)"),
        dataSourceId: z.string().optional().describe("Configured WAB HTTP data source; inferred from url when omitted"),
        name: z.string().min(1).max(120).optional(),
        variableName: z.string().min(1).max(120).optional().describe("$q.<name>.data variable; derived from name"),
        url: z.string().min(1).max(2000).optional(),
        path: z.string().min(1).max(2000).optional().describe("Path relative to the data source baseUrl"),
        method: z.enum(["GET", "POST", "PUT", "DELETE", "PATCH"]).optional(),
        opName: z.string().min(1).max(40).optional(),
        headers: z.record(z.string(), z.string()).optional(),
        params: z.record(z.string(), z.unknown()).optional(),
        body: z.unknown().optional(),
        templateId: z.string().optional().describe("Existing native query to take field types from"),
        dryRun: z.boolean().optional(),
        idempotencyKey: z.string().min(8).max(120).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string | undefined;
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const url = a.url as string | undefined;
        const pathArg = a.path as string | undefined;
        if (!url && !pathArg) throw new Error("URL_OR_PATH_REQUIRED");
        if (url) assertSafeHttpFetchTarget(url);
        assertSafeHeaders(a.headers as Record<string, string> | undefined);
        if (a.params !== undefined && !isObj(a.params)) throw new Error("INVALID_QUERY_PARAMS: expected an object");
        const verdict = await probeCapabilities(ctx, { projectId, branchId });
        requireSupported(verdict, "plasmic_create_data_query");
        const seed = `dataquery:${projectId}@${branchId ?? "main"}:${a.idempotencyKey ?? sha256(JSON.stringify(a))}`;
        const newId = `mcpdq${sha256(seed).slice(0, 14)}`;
        return write("plasmic_create_data_query", projectId, branchId, url ?? pathArg ?? "data-query", a, a.idempotencyKey as string | undefined, preview,
          async () => {
            const out = await c.mutate(projectId, branchId, async (bundle: BundleDoc) => {
              const map = bundle.map as EntryMap;
              if (map[newId]) return null; // deterministic id: replay is a no-op
              const first = queryEntries(map)[0];
              const template = a.templateId
                ? requireNativeQuery(map, a.templateId as string, "plasmic_create_data_query")
                : first ? nativeQuery(map, first.iid) : null;
              const templateOpName = typeof template?.op?.opName === "string" ? template.op.opName : undefined;
              const opName = httpOpName(
                { opName: a.opName as string | undefined, method: a.method as string | undefined },
                templateOpName,
              );
              if (opName === "get" && a.body !== undefined) {
                throw new Error("BODY_NOT_ALLOWED_FOR_READ_METHOD: GET/read operations have no body");
              }
              const source = await resolveHttpSource(c, a.dataSourceId as string | undefined, url);
              const path = pathArg ?? pathFromUrl(url as string, source.baseUrl);
              if (pathArg && url && joinBase(source.baseUrl, pathArg) !== url) {
                throw new Error(
                  `PATH_URL_MISMATCH: path resolves to ${joinBase(source.baseUrl, pathArg)} but url is ${url}`,
                );
              }
              assertSafeHttpFetchTarget(pathArg ? joinBase(source.baseUrl, pathArg) : url as string);
              const fieldValues = httpTemplates({
                path,
                params: a.params as Record<string, unknown> | undefined,
                headers: a.headers as Record<string, string> | undefined,
                body: a.body,
              });
              const owner = resolveComponent(map, a.componentId as string | undefined, template?.iid ?? null);
              const component = owner.component;
              const existingQueries = nativeComponentDataQueries(component, owner.iid);
              const opId = preview
                ? "pending-op-id"
                : await c.getDataSourceOperationId(source.id, { projectId, name: opName, templates: fieldValues });
              const variable = uniqueVarName(
                componentQueryNames(map, component),
                toVarName(
                  (a.variableName as string | undefined) ??
                  (a.name as string | undefined) ??
                  (template?.query.name as string | undefined) ??
                  "query",
                ),
              );
              const patch: EntryMap = {};
              const templateRefs: Entry = {};
              for (const [field, value] of Object.entries(fieldValues)) {
                const tplId = `${newId}-tpl-${field}`;
                patch[tplId] = {
                  __type: NATIVE_TEMPLATE_TYPE,
                  fieldType: template
                    ? templateFieldType(map, template.templates, field)
                    : TEMPLATE_FIELD_TYPES[field] ?? "string",
                  value,
                  bindings: null,
                };
                templateRefs[field] = { __ref: tplId };
              }
              patch[`${newId}-op`] = {
                __type: NATIVE_OP_TYPE,
                parent: null,
                sourceId: source.id,
                opId,
                opName,
                templates: templateRefs,
                cacheKey: null,
                queryInvalidation: null,
                roleId: null,
              };
              patch[newId] = {
                __type: NATIVE_QUERY_TYPE,
                uuid: `${newId}-uuid`,
                name: variable,
                op: { __ref: `${newId}-op` },
              };
              patch[owner.iid] = {
                ...component,
                dataQueries: [
                  ...existingQueries,
                  { __ref: newId },
                ],
              };
              return { map: patch };
            }, { dryRun: preview, saveMode: "full" });
            return { ...out, id: newId, capability: verdict.dataQueries.reason };
          });
      },
    },
    {
      name: "plasmic_update_data_query",
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true },
      description:
        "Update a native HTTP Fetch data query's operation templates and variable in one revision-safe mutation (dryRun default). `url` is not writable: an HTTP operation stores a path relative to the data source baseUrl. A rename is refused while $q.<name>.data references still use the old name.",
      schema: {
        projectId: z.string().min(1),
        queryId: z.string().min(1),
        branchId: z.string().optional(),
        patch: z.record(z.string(), z.unknown()),
        dryRun: z.boolean().optional(),
        idempotencyKey: z.string().min(8).max(120).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string | undefined;
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const patch = a.patch as Record<string, unknown>;
        for (const key of Object.keys(patch)) {
          if (!WRITABLE_FIELDS.has(key)) throw new Error(`QUERY_FIELD_UNSUPPORTED "${key}"`);
        }
        for (const key of ["method", "opName"]) {
          if (patch[key] !== undefined && typeof patch[key] !== "string") {
            throw new Error(`INVALID_QUERY_FIELD_VALUE: ${key} must be a string`);
          }
        }
        if (typeof patch.url === "string") assertSafeHttpFetchTarget(patch.url);
        if (isObj(patch.headers)) assertSafeHeaders(patch.headers as Record<string, string>);
        if (patch.url !== undefined) {
          throw new Error(
            'QUERY_FIELD_UNSUPPORTED "url": a native HTTP query stores path relative to the data source baseUrl; patch "path" instead',
          );
        }
        const verdict = await probeCapabilities(ctx, { projectId, branchId });
        requireSupported(verdict, "plasmic_update_data_query");
        const queryId = a.queryId as string;
        return write("plasmic_update_data_query", projectId, branchId, queryId, patch, a.idempotencyKey as string | undefined, preview,
          async () => {
            const out = await c.mutate(projectId, branchId, async (bundle: BundleDoc) => {
              const map = bundle.map as EntryMap;
              const view = requireNativeQuery(map, queryId, "plasmic_update_data_query");
              const op = view.op!;
              const opIid = view.opIid!;
              const updates: EntryMap = {};
              const templates: Record<string, unknown> = { ...view.templates };
              const opPatch: Entry = { ...op };
              const queryPatch: Entry = { ...view.query };
              let operationChanged = false;
              const effectiveOpName = httpOpName(
                {
                  opName: typeof patch.opName === "string" ? patch.opName : undefined,
                  method: typeof patch.method === "string" ? patch.method : undefined,
                },
                typeof op.opName === "string" ? op.opName : undefined,
              );
              for (const [field, value] of Object.entries(patch)) {
                if (field === "name") {
                  if (typeof value !== "string" || !value.trim()) throw new Error("INVALID_QUERY_NAME");
                  const newName = toVarName(value);
                  const owner = findOwningComponent(map, queryId);
                  const used = owner
                    ? componentQueryNames(map, owner.component).filter((name) => name !== view.query.name)
                    : [];
                  if (used.includes(newName)) throw new Error(`QUERY_NAME_IN_USE "${newName}"`);
                  const oldName = typeof view.query.name === "string" ? view.query.name : null;
                  if (oldName && oldName !== newName) {
                    const inUse = Object.entries(map).some(
                      ([iid, other]) => iid !== queryId && JSON.stringify(other).includes(`$q.${oldName}.data`),
                    );
                    if (inUse) {
                      throw new Error(
                        `QUERY_RENAME_IN_USE "$q.${oldName}.data": repoint or remove the references first`,
                      );
                    }
                  }
                  queryPatch.name = newName;
                } else if (field === "method" || field === "opName") {
                  opPatch.opName = effectiveOpName;
                  operationChanged = true;
                } else {
                  if (field === "path" && typeof value !== "string") {
                    throw new Error("INVALID_QUERY_FIELD_VALUE: path must be a string");
                  }
                  if ((field === "params" || field === "headers") && !isObj(value)) {
                    throw new Error(`INVALID_QUERY_FIELD_VALUE: ${field} must be an object`);
                  }
                  if (field === "body" && effectiveOpName === "get") {
                    throw new Error("BODY_NOT_ALLOWED_FOR_READ_METHOD: GET/read operations have no body");
                  }
                  const serialized = field === "path" ? String(value) : JSON.stringify(value);
                  const existingTplId = refId(templates[field]) ?? null;
                  if (existingTplId && map[existingTplId]) {
                    updates[existingTplId] = { ...map[existingTplId], value: serialized };
                  } else {
                    const tplId = `${queryId}-tpl-${field}`;
                    updates[tplId] = {
                      __type: NATIVE_TEMPLATE_TYPE,
                      fieldType: templateFieldType(map, templates, field),
                      value: serialized,
                      bindings: null,
                    };
                    templates[field] = { __ref: tplId };
                  }
                  operationChanged = true;
                }
              }
              opPatch.templates = templates;
              if (operationChanged) {
                if (typeof op.sourceId !== "string" || !op.sourceId) {
                  throw new Error(`NATIVE_QUERY_SOURCE_MISSING "${queryId}"`);
                }
                const source = await resolveHttpSource(c, op.sourceId, undefined);
                const roleId = op.roleId;
                if (roleId !== null && roleId !== undefined && (typeof roleId !== "string" || !roleId)) {
                  throw new Error(`NATIVE_QUERY_ROLE_INVALID "${queryId}"`);
                }
                const finalMap = { ...map, ...updates };
                opPatch.opId = preview ? "pending-op-id" : await c.getDataSourceOperationId(
                  source.id,
                  {
                    projectId,
                    name: effectiveOpName,
                    templates: nativeTemplateValues(finalMap, templates),
                    ...(typeof roleId === "string" ? { roleId } : {}),
                  },
                );
              }
              updates[opIid] = opPatch;
              if (Object.keys(queryPatch).some((key) => queryPatch[key] !== view.query[key])) {
                updates[queryId] = queryPatch;
              }
              return Object.keys(updates).length > 0 ? { map: updates } : null;
            }, { dryRun: preview });
            return { ...out, id: queryId, capability: verdict.dataQueries.reason };
          });
      },
    },
    {
      name: "plasmic_delete_data_query",
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: false },
      description:
        "Delete a native data query and, when unreferenced, its DataSourceOpExpr and templates from the revision. Refuses while other entries still reference it unless force:true. dryRun default; test-only cleanup helper for disposable projects.",
      schema: {
        projectId: z.string().min(1),
        queryId: z.string().min(1),
        branchId: z.string().optional(),
        force: z.boolean().optional(),
        dryRun: z.boolean().optional(),
        idempotencyKey: z.string().min(8).max(120).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string | undefined;
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const verdict = await probeCapabilities(ctx, { projectId, branchId });
        requireSupported(verdict, "plasmic_delete_data_query");
        const queryId = a.queryId as string;
        return write("plasmic_delete_data_query", projectId, branchId, queryId, { force: !!a.force }, a.idempotencyKey as string | undefined, preview,
          async () => {
            const out = await c.mutate(projectId, branchId, async (bundle: BundleDoc) => {
              const map = bundle.map as EntryMap;
              const view = requireNativeQuery(map, queryId, "plasmic_delete_data_query");
              const variable = typeof view.query.name === "string" ? view.query.name : null;
              const opIid = view.opIid;
              const owners = Object.entries(map).filter(
                ([, entry]) =>
                  Array.isArray(entry.dataQueries) &&
                  entry.dataQueries.some((ref) => refId(ref) === queryId),
              );
              const ownerIds = new Set(owners.map(([iid]) => iid));
              // The owning component is not a consumer: it is patched below.
              const referencedBy = Object.entries(map)
                .filter(([iid, other]) => {
                  if (iid === queryId || iid === opIid || ownerIds.has(iid)) return false;
                  const text = JSON.stringify(other);
                  return (
                    text.includes(queryId) ||
                    (opIid !== null && text.includes(opIid)) ||
                    (variable !== null && text.includes(`$q.${variable}.data`))
                  );
                })
                .map(([iid]) => iid);
              if (referencedBy.length > 0 && !a.force) {
                throw new Error(`DATA_QUERY_IN_USE by ${referencedBy.join(", ")} — remove bindings first or pass force:true`);
              }
              const patch: EntryMap = {};
              for (const [iid, owner] of owners) {
                patch[iid] = {
                  ...owner,
                  dataQueries: (owner.dataQueries as unknown[]).filter((ref) => refId(ref) !== queryId),
                };
              }
              const toDeleteIids = [queryId];
              if (opIid) {
                const opShared = Object.entries(map).some(
                  ([iid, other]) => iid !== queryId && iid !== opIid && JSON.stringify(other).includes(opIid),
                );
                if (!opShared) {
                  toDeleteIids.push(opIid);
                  for (const ref of Object.values(view.templates)) {
                    const tplId = refId(ref);
                    if (!tplId) continue;
                    const tplShared = Object.entries(map).some(
                      ([iid, other]) => iid !== opIid && JSON.stringify(other).includes(tplId),
                    );
                    if (!tplShared) toDeleteIids.push(tplId);
                  }
                }
              }
              return { map: patch, toDeleteIids };
            }, { dryRun: preview });
            return { ...out, id: queryId, capability: verdict.dataQueries.reason };
          });
      },
    },
    {
      name: "plasmic_bind_data_query",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      description:
        "Bind a data query result to an existing TplTag prop in its unambiguous VariantSetting.attrs as the native $q.<name>.data expression. Fails closed when the property or setting cannot be resolved.",
      schema: {
        projectId: z.string().min(1),
        branchId: z.string().optional(),
        queryId: z.string().min(1),
        elementId: z.string().min(1),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        propName: z.string().min(1).max(80),
        templateId: z.string().optional(),
        dryRun: z.boolean().optional(),
        idempotencyKey: z.string().min(8).max(120).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string | undefined;
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const verdict = await probeCapabilities(ctx, { projectId, branchId });
        requireSupported(verdict, "plasmic_bind_data_query");
        return write("plasmic_bind_data_query", projectId, branchId, a.elementId as string,
          { queryId: a.queryId, propName: a.propName }, a.idempotencyKey as string | undefined, preview,
          async () => {
            const out = await c.mutate(projectId, branchId, async (bundle: BundleDoc) => {
              const map = bundle.map as EntryMap;
              const view = requireNativeQuery(map, a.queryId as string, "plasmic_bind_data_query");
              const variable = typeof view.query.name === "string" ? view.query.name : null;
              if (!variable || !/^[A-Za-z_$][A-Za-z0-9_$]*$/.test(variable)) {
                throw new Error(
                  `QUERY_VARIABLE_UNRESOLVED "${a.queryId}" (${typeOf(view.query)}) — the query exposes no variable name for a $q.<name>.data reference`,
                );
              }
              const element = map[a.elementId as string];
              if (!element) throw new Error(`ELEMENT_NOT_FOUND "${a.elementId}"`);
              assertPageAncestry(map as Record<string, unknown>, a.elementId as string, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              if (typeOf(element) !== "TplTag" || !Array.isArray(element.vsettings)) {
                throw new Error(
                  `VARIANT_SETTINGS_UNAVAILABLE "${a.elementId}" (${typeOf(element)}): expected a TplTag with VariantSetting references`,
                );
              }
              const settings = element.vsettings.map((settingRef) => {
                const settingId = refId(settingRef);
                const setting = settingId ? map[settingId] : undefined;
                if (!settingId || !setting || typeOf(setting) !== "VariantSetting" || !isObj(setting.attrs)) {
                  throw new Error(`VARIANT_SETTING_INVALID "${a.elementId}": malformed VariantSetting reference`);
                }
                return { settingId, setting };
              });
              const matches = settings.filter(({ setting }) =>
                Object.hasOwn(setting.attrs as object, a.propName as string),
              );
              if (matches.length !== 1) {
                throw new Error(
                  matches.length
                    ? `VARIANT_SETTING_AMBIGUOUS "${a.elementId}.${a.propName}": found in multiple settings`
                    : `PROP_NOT_FOUND "${a.elementId}.${a.propName}": property must exist in a VariantSetting.attrs entry`,
                );
              }
              const { settingId, setting } = matches[0]!;
              const attrs = setting.attrs as Record<string, unknown>;
              const currentExprId = refId(attrs[a.propName as string]);
              const templateId = (a.templateId as string | undefined) ?? currentExprId;
              const template = templateId ? map[templateId] : undefined;
              const currentExpr = currentExprId ? map[currentExprId] : undefined;
              if (!currentExpr || typeOf(currentExpr) !== "CustomCode" || !template || typeOf(template) !== "CustomCode") {
                throw new Error(`DYNAMIC_VALUE_TEMPLATE_NOT_FOUND "${templateId}": property must reference a CustomCode expression`);
              }
              const code = `$q.${variable}.data`;
              const exprId = `mcpdv${sha256(`${projectId}@${branchId ?? "main"}:${a.elementId}:${settingId}:${a.propName}:${a.queryId}:${variable}`).slice(0, 14)}`;
              if (map[exprId]) {
                if (typeOf(map[exprId]) !== "CustomCode" || map[exprId]!.code !== code) {
                  throw new Error(`DYNAMIC_VALUE_ID_COLLISION "${exprId}"`);
                }
                if (currentExprId === exprId) return null;
              }
              return {
                map: {
                  [exprId]: { __type: "CustomCode", code, fallback: template.fallback ?? null },
                  [settingId]: {
                    ...setting,
                    attrs: { ...attrs, [a.propName as string]: { __ref: exprId } },
                  },
                },
              };
            }, { dryRun: preview });
            return { ...out, capability: verdict.dataQueries.reason };
          });
      },
    },
  ];
}
