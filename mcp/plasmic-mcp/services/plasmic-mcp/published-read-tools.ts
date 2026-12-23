/**
 * Fixed, published, read-only Plasmic path for independent Product QA.
 *
 * This path uses ONLY the project public API token against the published
 * loader API of the existing WAB host. It never sends the editor session
 * cookie, the team token or any draft-revision request, and it accepts no
 * project or host from the caller: the Product project is a constant.
 */
import { z } from "zod";
import { sha256 } from "@design-stack/contracts/sync";
import type { ToolDef } from "@design-stack/mcp-server";
import type { PlasmicCtx } from "./tools.ts";

/** The one owner-selected Product Plasmic project. */
export const PRODUCT_PLASMIC_PROJECT_ID = "uSQPKY9PsZvrZSxJGSdBbi";

const DEFAULT_TIMEOUT_MS = 30_000;
const MAX_BODY = 4_000_000;
const MAX_HTML = 50_000;
const MAX_LISTED_COMPONENTS = 200;

export interface PublishedReadOptions {
  /** Existing WAB origin only; never caller supplied. */
  baseUrl: string;
  /** Plasmic project public API token (published loader reads only). */
  projectToken?: string;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
}

interface LoaderResponse {
  status: number;
  location?: string;
  body: string;
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);

/** A token must never reach a tool result, an error or a log line. */
export function redactPublishedToken(text: string, token?: string): string {
  if (!token) return text;
  return text.split(token).join("[redacted]");
}

function errorDetail(body: string): string {
  try {
    const parsed = JSON.parse(body) as unknown;
    if (isObj(parsed) && isObj(parsed.error) && typeof parsed.error.message === "string") {
      return parsed.error.message;
    }
  } catch {
    // not JSON
  }
  return body.replace(/\s+/g, " ").trim().slice(0, 300);
}

function fail(opts: PublishedReadOptions, status: number, body: string): never {
  throw new Error(
    `PLASMIC_PUBLISHED_HTTP_${status}: ${redactPublishedToken(errorDetail(body), opts.projectToken)}`,
  );
}

function requireToken(opts: PublishedReadOptions): string {
  if (!opts.projectToken) {
    throw new Error(
      "PUBLISHED_READ_TOKEN_MISSING: PLASMIC_PUBLIC_API_TOKEN is not configured for the fixed published read",
    );
  }
  return opts.projectToken;
}

function baseUrl(opts: PublishedReadOptions): string {
  const base = opts.baseUrl.replace(/\/$/, "");
  if (!/^https?:\/\//.test(base)) {
    throw new Error("PUBLISHED_READ_HOST_INVALID: PLASMIC_BASE_URL is not configured");
  }
  return base;
}

/**
 * One GET against the existing WAB host. No cookie, Authorization or team
 * token header is ever added; the project public token is the only credential.
 */
async function loaderGet(
  opts: PublishedReadOptions,
  path: string,
  token: string,
): Promise<LoaderResponse> {
  const fetchImpl = opts.fetchImpl ?? fetch;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), opts.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  try {
    const res = await fetchImpl(baseUrl(opts) + path, {
      method: "GET",
      redirect: "manual",
      signal: controller.signal,
      headers: {
        accept: "application/json",
        "x-plasmic-api-project-tokens": `${PRODUCT_PLASMIC_PROJECT_ID}:${token}`,
      },
    });
    const raw = await res.text();
    return {
      status: res.status,
      location: res.headers.get("location") ?? undefined,
      body: raw.length > MAX_BODY ? raw.slice(0, MAX_BODY) : raw,
    };
  } finally {
    clearTimeout(timer);
  }
}

interface PublishedPayload {
  version: string;
  body: string;
  payload: unknown;
}

/**
 * The published routes answer with a same-origin redirect to the versioned
 * resource; following it is what records the exact published version. Only
 * loader paths on the configured host are accepted.
 */
async function fetchPublishedPayload(
  opts: PublishedReadOptions,
  publishedPath: string,
  token: string,
): Promise<PublishedPayload> {
  const first = await loaderGet(opts, publishedPath, token);
  let version = "direct";
  let body = first.body;
  if (first.status >= 300 && first.status < 400 && first.location) {
    const location = first.location;
    if (!location.startsWith("/api/v1/loader/")) {
      throw new Error("PLASMIC_PUBLISHED_UNEXPECTED_REDIRECT");
    }
    const at = location.match(/@([^/?]+)/);
    version = at ? decodeURIComponent(at[1]) : "unreported";
    const second = await loaderGet(opts, location, token);
    if (second.status !== 200) fail(opts, second.status, second.body);
    body = second.body;
  } else if (first.status !== 200) {
    fail(opts, first.status, first.body);
  }
  let payload: unknown;
  try {
    payload = JSON.parse(body);
  } catch {
    throw new Error("PLASMIC_PUBLISHED_INVALID_JSON");
  }
  return { version, body, payload };
}

export interface PublishedProjectSummary {
  projectId: string;
  publishedVersion: string;
  siteDigest: string;
  componentCount: number;
  pageCount: number;
  components: Array<{ name: string; kind: "page" | "component"; path?: string }>;
  truncated: boolean;
}

/** Read the published revision and inventory of the fixed Product project. */
export async function readPublishedProject(
  opts: PublishedReadOptions,
): Promise<PublishedProjectSummary> {
  const token = requireToken(opts);
  const { version, body, payload } = await fetchPublishedPayload(
    opts,
    `/api/v1/loader/repr-v3/published/${PRODUCT_PLASMIC_PROJECT_ID}`,
    token,
  );
  const site = isObj(payload) && isObj(payload.site) ? payload.site : undefined;
  if (!site) {
    throw new Error("PLASMIC_PUBLISHED_UNEXPECTED_PAYLOAD: published read returned no site");
  }
  const components = Array.isArray(site.components) ? site.components : [];
  const all = components.map((entry) => {
    const c = isObj(entry) ? entry : {};
    const pageMeta = isObj(c.pageMeta) ? c.pageMeta : undefined;
    return {
      name: String(c.name ?? "unnamed"),
      kind: pageMeta ? ("page" as const) : ("component" as const),
      ...(pageMeta && typeof pageMeta.path === "string" ? { path: pageMeta.path } : {}),
    };
  });
  return {
    projectId: PRODUCT_PLASMIC_PROJECT_ID,
    publishedVersion: version,
    siteDigest: sha256(body),
    componentCount: all.length,
    pageCount: all.filter((c) => c.kind === "page").length,
    components: all.slice(0, MAX_LISTED_COMPONENTS),
    truncated: all.length > MAX_LISTED_COMPONENTS,
  };
}

export interface PublishedHtml {
  projectId: string;
  publishedVersion: string;
  component: string;
  htmlLength: number;
  htmlDigest: string;
  html: string;
  truncated: boolean;
}

/** Render one component of the fixed project's published revision to HTML. */
export async function renderPublishedComponent(
  opts: PublishedReadOptions,
  componentInput: string,
): Promise<PublishedHtml> {
  const token = requireToken(opts);
  const component = componentInput.trim();
  if (!component || component.length > 200 || /[/\\?#\u0000-\u001f]/.test(component)) {
    throw new Error("INVALID_COMPONENT: one published component name is required");
  }
  const query = new URLSearchParams({ embedHydrate: "1", hydrate: "1" });
  const { version, payload } = await fetchPublishedPayload(
    opts,
    `/api/v1/loader/html/published/${PRODUCT_PLASMIC_PROJECT_ID}/${encodeURIComponent(component)}?${query}`,
    token,
  );
  const html = isObj(payload) && typeof payload.html === "string" ? payload.html : undefined;
  if (html === undefined) {
    throw new Error("PLASMIC_PUBLISHED_UNEXPECTED_PAYLOAD: published render returned no html");
  }
  return {
    projectId: PRODUCT_PLASMIC_PROJECT_ID,
    publishedVersion: version,
    component,
    htmlLength: html.length,
    htmlDigest: sha256(html),
    html: html.slice(0, MAX_HTML),
    truncated: html.length > MAX_HTML,
  };
}

/**
 * The fixed published read surface. It is the whole catalog of the read-only
 * deployment (`PLASMIC_PUBLISHED_READ_ONLY=1`); the editor deployment keeps
 * its existing catalog unchanged.
 */
export function publishedReadTools(ctx: PlasmicCtx): ToolDef[] {
  const opts: PublishedReadOptions = {
    baseUrl: ctx.wabBaseUrl ?? "",
    projectToken: ctx.publishedRead?.projectToken,
    fetchImpl: ctx.publishedRead?.fetchImpl,
  };
  return [
    {
      name: "plasmic_read_published_project",
      annotations: { readOnlyHint: true },
      description:
        "Read the published revision, digest and component/page inventory of the fixed Product Plasmic project through the public loader API. No project or host can be selected.",
      schema: {},
      handler: async () => readPublishedProject(opts),
    },
    {
      name: "plasmic_render_published_component",
      annotations: { readOnlyHint: true },
      description:
        "Render one component of the fixed Product Plasmic project's published revision to HTML. The component must exist in that project; no other project or host can be selected.",
      schema: {
        component: z.string().min(1).describe("Published component name in the fixed project"),
      },
      handler: async (a) => renderPublishedComponent(opts, a.component as string),
    },
  ];
}
