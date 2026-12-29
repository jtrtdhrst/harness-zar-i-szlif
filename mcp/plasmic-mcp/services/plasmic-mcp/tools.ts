import { idempotent } from "@design-stack/contracts/idempotency";
import { withProjectLock } from "@design-stack/contracts/locks";
import { auditLog } from "@design-stack/contracts/audit";
import { requireWritableStateDir } from "@design-stack/contracts/state";
import { sha256 } from "@design-stack/contracts/sync";
import {
  PlasmicClient,
  type BundleDoc,
  type BundleEntry,
} from "@design-stack/plasmic-client";
import type { ToolDef } from "@design-stack/mcp-server";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { plasmicCommentTools } from "./comment-tools.ts";
import { plasmicUiTools } from "./ui-tools.ts";
import { plasmicCatalogTools } from "./catalog-tools.ts";
import { cloneInstanceAsPrivate, plasmicCompositionTools } from "./composition-tools.ts";
import { plasmicDataQueryTools } from "./data-query-tools.ts";
import { assertPageAncestry } from "./page-ancestry.ts";
import { plasmicPublishTools } from "./publish-tools.ts";
import { plasmicBranchLifecycleTools } from "./branch-lifecycle-tools.ts";

export interface PlasmicCtx {
  client: PlasmicClient;
  stateDir: string;
  auditFile: string;
  agent?: string;
  run?: string;
  /**
   * Public base URL of the self-hosted WAB. Used only for read-only capability
   * probes; no token or session value is ever sent to it.
   */
  wabBaseUrl?: string;
  /**
   * Injectable read-only probe (tests, and future transports). Defaults to a
   * plain GET against `wabBaseUrl`.
   */
  probeWab?: (path: string) => Promise<WabProbeResult>;
  /**
   * Fixed published read-only Product Plasmic path (QA). The project public
   * token comes from protected configuration and is never returned.
   */
  publishedRead?: { projectToken?: string; fetchImpl?: typeof fetch };
}

export interface WabProbeResult {
  status?: number;
  json?: unknown;
  error?: string;
}

const MAX_OUT = 50_000;
const cap = (s: string) => (s.length > MAX_OUT ? s.slice(0, MAX_OUT) + "…[truncated]" : s);
const newIid = () =>
  `mcp${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;

const HERE = dirname(fileURLToPath(import.meta.url));

interface Fixture {
  entries: Record<string, Record<string, unknown>>;
  sitePatchFields: string[];
}

function loadFixture(name: string): Fixture {
  return JSON.parse(readFileSync(join(HERE, name), "utf8")) as Fixture;
}

/**
 * Klonowanie podgrafu z fixture: każdy wpis dostaje NOWY iid i NOWY uuid,
 * wszystkie referencje {__ref: staryIid} i pola uuid wewnątrz klona są
 * przepisywane na nowe. Referencje na zewnątrz klona (theme, mixiny)
 * zostają nietknięte.
 */
function cloneFixture(
  fixture: Fixture,
  overrides: { name: string; path?: string },
): { map: Record<string, Record<string, unknown>>; rootComponentIid: string; arenaIid?: string; arenaType?: string } {
  const idMap = new Map<string, string>();
  for (const oldIid of Object.keys(fixture.entries)) {
    idMap.set(oldIid, newIid());
  }
  const rewrite = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(rewrite);
    if (v && typeof v === "object") {
      const o = v as Record<string, unknown>;
      if (typeof o.__ref === "string" && idMap.has(o.__ref as string)) {
        return { ...o, __ref: idMap.get(o.__ref as string) };
      }
      const out: Record<string, unknown> = {};
      for (const [k, val] of Object.entries(o)) out[k] = rewrite(val);
      return out;
    }
    if (typeof v === "string" && idMap.has(v)) return idMap.get(v);
    return v;
  };
  const map: Record<string, Record<string, unknown>> = {};
  let rootComponentIid = "";
  let arenaIid: string | undefined;
  let arenaType: string | undefined;
  for (const [oldIid, raw] of Object.entries(fixture.entries)) {
    const cloned = rewrite(raw) as Record<string, unknown>;
    // Klucz mapy i pole uuid to osobne przestrzenie — oba muszą być unikalne.
    if (typeof cloned.uuid === "string") cloned.uuid = newIid();
    if (raw.__type === "Component") {
      rootComponentIid = idMap.get(oldIid)!;
      cloned.name = overrides.name;
      if (overrides.path !== undefined) delete cloned.pageMeta;
    }
    if (raw.__type === "PageArena" || raw.__type === "ComponentArena") {
      arenaIid = idMap.get(oldIid);
      arenaType = raw.__type as string;
    }
    map[idMap.get(oldIid)!] = cloned;
  }
  // PageMeta.path dla stron
  if (overrides.path !== undefined) {
    for (const entry of Object.values(map)) {
      if (entry.__type === "PageMeta") {
        entry.path = overrides.path;
      }
    }
    // Przywróć pageMeta komponentu (sklonowany __ref już przepisany przez rewrite)
    for (const [oldIid, raw] of Object.entries(fixture.entries)) {
      if (raw.__type === "Component" && raw.pageMeta) {
        map[idMap.get(oldIid)!]!.pageMeta = rewrite(raw.pageMeta);
      }
    }
  }
  return { map, rootComponentIid, arenaIid, arenaType };
}

function resolve(
  bundle: BundleDoc,
  ref: string,
): { entry: BundleEntry; iid: string } {
  const entries = Object.entries(bundle.map);
  const byIid = entries.find(([iid]) => iid === ref);
  if (byIid) {
    const raw = byIid[1] as Record<string, unknown>;
    return {
      entry: { iid: ref, type: String(raw.__type ?? "?"), name: String(raw.name ?? ref), raw },
      iid: ref,
    };
  }
  const byName = entries.filter(
    ([, v]) =>
      !!v && typeof v === "object" &&
      String((v as Record<string, unknown>).name ?? "").toLowerCase() === ref.toLowerCase(),
  );
  if (byName.length === 1) {
    const [iid, raw] = byName[0] as [string, Record<string, unknown>];
    return {
      entry: { iid, type: String(raw.__type ?? "?"), name: String(raw.name ?? iid), raw },
      iid,
    };
  }
  if (byName.length > 1) {
    throw new Error(
      `AMBIGUOUS "${ref}": ${byName.map(([i]) => i).join(", ")} — użyj stabilnego elementId`,
    );
  }
  throw new Error(`NOT_FOUND "${ref}" — użyj plasmic_list_* aby poznać elementId`);
}

function redactProjectMetadata(project: unknown): Record<string, unknown> {
  if (!project || typeof project !== "object" || Array.isArray(project)) {
    throw new Error("INVALID_PROJECT_METADATA");
  }
  const redact = (value: unknown): unknown => {
    if (Array.isArray(value)) return value.map(redact);
    if (!value || typeof value !== "object") return value;
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>)
        .filter(([key]) => key !== "projectApiToken")
        .map(([key, nested]) => [key, redact(nested)]),
    );
  };
  return redact(project) as Record<string, unknown>;
}

function summarize(bundle: BundleDoc, client: PlasmicClient) {
  return {
    pages: client.listPages(bundle).map((e) => ({ id: e.iid, name: e.name })),
    components: client.listComponents(bundle).map((e) => ({
      id: e.iid,
      name: e.name,
      type: e.type,
    })),
    tokens: client.listStyleTokens(bundle).map((e) => ({ id: e.iid, name: e.name })),
  };
}

export async function writeOp<T extends Record<string, unknown>>(
  ctx: PlasmicCtx,
  tool: string,
  projectId: string,
  target: string | undefined,
  before: string,
  fn: () => Promise<T & { revision: number }>,
): Promise<T> {
  // Wolumen /state musi należeć do uid kontenera; inaczej każdy zapis kończy
  // się gołym EACCES gdzieś w głębi handlera. Sprawdzamy z góry i nazywamy
  // ścieżkę, uid oraz naprawę.
  await requireWritableStateDir(ctx.stateDir + "/locks", `${tool} project lock`);
  await requireWritableStateDir(dirname(ctx.auditFile), `${tool} audit log`);
  return withProjectLock(ctx.stateDir + "/locks", projectId, async () => {
    const result = await fn();
    await auditLog(ctx.auditFile, {
      agent: ctx.agent,
      run: ctx.run,
      project: projectId,
      tool,
      target,
      beforeHash: sha256(before),
      afterHash: sha256(JSON.stringify(result).slice(0, 5000)),
      ok: true,
    });
    return result;
  });
}

const idKey = { idempotencyKey: z.string().optional().describe("Powtórka runa nie tworzy kopii") };
const dry = { dryRun: z.boolean().optional().describe("true = tylko diff, bez zapisu") };

// KOMAA-1001: adnotacje MCP (readOnlyHint/destructiveHint/idempotentHint).
// Platforma klasyfikuje narzędzia właśnie po nich — bez adnotacji insert
// i use_component (oba zapisują przez writeOp) były widziane jako read-only
// i omijały politykę zatwierdzania zmian. destructiveHint=true tylko tam,
// gdzie zapis może nadpisać istniejący wpis; idempotentHint=true tam, gdzie
// powtórka z tym samym kluczem nie tworzy drugiego efektu.
const A_READ = { readOnlyHint: true } as const;
const A_WRITE = { readOnlyHint: false, destructiveHint: false, idempotentHint: true } as const;
const A_OVERWRITE = { readOnlyHint: false, destructiveHint: true, idempotentHint: true } as const;
const A_ADD = { readOnlyHint: false, destructiveHint: false, idempotentHint: false } as const;
const A_DELETE = { readOnlyHint: false, destructiveHint: true, idempotentHint: false } as const;

// KOMAA-1001: dryRun i live są semantycznie rozłączne. dryRun nigdy nie
// czyta ani nie zapełnia cache idempotencji — inaczej dryRun pod tym samym
// kluczem tłumiłby późniejszy live (replay bez zapisu). Live dostaje własną
// przestrzeń `live:` (unieważnia też zatrute wpisy sprzed fixa).
function idempotentLive<T>(
  dir: string,
  baseKey: string,
  dryRun: boolean | undefined,
  fn: () => Promise<T>,
): Promise<{ result: T; deduped: boolean }> {
  if (dryRun) return fn().then((result) => ({ result, deduped: false }));
  return idempotent(dir, `live:${baseKey}`, fn);
}

export function plasmicTools(ctx: PlasmicCtx): ToolDef[] {
  const c = ctx.client;
  return [
    ...plasmicCommentTools(ctx),
    ...plasmicUiTools(ctx),
    ...plasmicCatalogTools(ctx),
    ...plasmicCompositionTools(ctx),
    ...plasmicDataQueryTools(ctx),
    ...plasmicPublishTools(ctx),
    ...plasmicBranchLifecycleTools(ctx),

    {
      name: "plasmic_list_projects",
      annotations: A_READ,
      description: "List Plasmic Studio projects accessible to the configured identity.",
      schema: {},
      handler: async () => ({ projects: (await c.listProjects()).map(redactProjectMetadata) }),
    },
    {
      name: "plasmic_list_branches",
      annotations: A_READ,
      description: "List design branches in Plasmic (not Git branches).",
      schema: { projectId: z.string() },
      handler: async (a) => c.listBranches(a.projectId as string),
    },
    {
      name: "plasmic_create_branch",
      // Retries with an identical key are serialized and deduplicated.
      annotations: A_WRITE,
      description: "Create a Plasmic design branch. Use GitHub MCP for Git branches and PRs.",
      schema: {
        projectId: z.string(),
        name: z.string().min(1),
        sourceBranchId: z.string().optional(),
        // "new" is intentionally forbidden: WAB may auto-publish project content.
        base: z.enum(["latest"]).optional(),
        ...idKey,
        ...dry,
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const name = a.name as string;
        const opts = {
          ...(a.sourceBranchId ? { sourceBranchId: a.sourceBranchId as string } : {}),
          ...(a.base ? { base: "latest" as const } : {}),
        };
        if (opts.sourceBranchId && opts.base) throw new Error("INVALID_BRANCH_BASE");
        if (a.dryRun) return { dryRun: true, projectId, name, ...opts };
        // One project-scoped mutex guards list-then-create. A stable key dedupes
        // completed retries, but ambiguous remote failures remain fail-closed.
        const key = `create_branch:${projectId}:${(a.idempotencyKey as string | undefined) ?? `${name}:${opts.sourceBranchId ?? "latest"}`}`;
        const payloadDigest = sha256(JSON.stringify({
          name, sourceBranchId: opts.sourceBranchId ?? null, base: opts.base ?? "latest",
        }));
        const { result, deduped } = await idempotentLive(
          ctx.stateDir + "/idempotency", key, false,
          async () => ({
            payloadDigest,
            created: await withProjectLock(ctx.stateDir + "/locks", projectId, () =>
              c.createBranch(projectId, name, opts),
            ),
          }),
        );
        if (result.payloadDigest !== payloadDigest) {
          throw new Error("IDEMPOTENCY_CONFLICT: same idempotencyKey with different branch inputs");
        }
        return { ...result.created, deduped };
      },
    },
    {
      name: "plasmic_preview_merge",
      annotations: A_READ,
      description: "Non-mutating Plasmic design-branch merge preview (pretend=true). Real merge requires review.",
      schema: {
        projectId: z.string(),
        fromBranchId: z.string(),
        toBranchId: z.string(),
      },
      handler: async (a) => c.previewMerge(
        a.projectId as string, a.fromBranchId as string, a.toBranchId as string,
      ),
    },
    {
      name: "plasmic_get_project",
      annotations: A_READ,
      description: "Meta projektu Plasmic + numer rewizji + liczniki stron/komponentów/tokenów.",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const s = summarize(rev.bundle, c);
        return {
          project: redactProjectMetadata(rev.project),
          revision: rev.revision,
          pages: s.pages.length,
          components: s.components.length,
          tokens: s.tokens.length,
        };
      },
    },
    {
      name: "plasmic_list_pages",
      annotations: A_READ,
      description: "Strony projektu (stabilne id + nazwy).",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        return { revision: rev.revision, pages: summarize(rev.bundle, c).pages };
      },
    },
    {
      name: "plasmic_list_components",
      annotations: A_READ,
      description: "Komponenty projektu (stabilne id + nazwy + typy).",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        return { revision: rev.revision, components: summarize(rev.bundle, c).components };
      },
    },
    {
      name: "plasmic_list_tokens",
      annotations: A_READ,
      description: "Tokeny styli projektu.",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        return { revision: rev.revision, tokens: summarize(rev.bundle, c).tokens };
      },
    },
    {
      name: "plasmic_read_page",
      annotations: A_READ,
      description: "Pełny wpis strony po id lub nazwie.",
      schema: { projectId: z.string(), pageId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const { entry } = resolve(rev.bundle, a.pageId as string);
        return { revision: rev.revision, page: JSON.parse(cap(JSON.stringify(entry))) };
      },
    },
    {
      name: "plasmic_read_component",
      annotations: A_READ,
      description: "Pełny wpis komponentu po id lub nazwie.",
      schema: { projectId: z.string(), componentId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const { entry } = resolve(rev.bundle, a.componentId as string);
        return { revision: rev.revision, component: JSON.parse(cap(JSON.stringify(entry))) };
      },
    },
    {
      name: "plasmic_read_component_tree",
      annotations: A_READ,
      description: "Komponent + wpisy referencjonowane (depth 1-2).",
      schema: {
        projectId: z.string(),
        componentId: z.string(),
        depth: z.number().min(1).max(2).optional(),
        branchId: z.string().optional(),
      },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const { entry, iid } = resolve(rev.bundle, a.componentId as string);
        const depth = (a.depth as number | undefined) ?? 1;
        const seen = new Set([iid]);
        let frontier = [JSON.stringify(entry.raw)];
        const children: Record<string, unknown> = {};
        for (let d = 0; d < depth; d++) {
          const next: string[] = [];
          const text = frontier.join(" ");
          for (const key of Object.keys(rev.bundle.map)) {
            if (!seen.has(key) && text.includes(key)) {
              seen.add(key);
              children[key] = rev.bundle.map[key];
              next.push(JSON.stringify(rev.bundle.map[key]));
            }
          }
          frontier = next;
        }
        return {
          revision: rev.revision,
          root: JSON.parse(cap(JSON.stringify(entry))),
          children: JSON.parse(cap(JSON.stringify(children))),
        };
      },
    },
    {
      name: "plasmic_create_page",
      annotations: A_WRITE,
      description:
        "Nowa strona z fixture wygenerowanego kodem WAB (podgraf Component+Arena+tpl + patch Site).",
      schema: {
        projectId: z.string(),
        name: z.string(),
        path: z.string(),
        branchId: z.string().optional(),
        ...idKey,
        ...dry,
      },
      handler: async (a) => {
        const key = `create_page:${a.projectId}:${(a.idempotencyKey as string | undefined) ?? `${a.name}:${a.path}`}`;
        const { result } = await idempotentLive(ctx.stateDir + "/idempotency", key, a.dryRun as boolean | undefined, () =>
          writeOp(ctx, "plasmic_create_page", a.projectId as string, a.name as string,
            key,
            async () => {
              const fixture = loadFixture("page-template.json");
              const out = await c.mutate(
                a.projectId as string,
                a.branchId as string | undefined,
                (bundle) => {
                  const { map, rootComponentIid, arenaIid } = cloneFixture(fixture, {
                    name: a.name as string,
                    path: a.path as string,
                  });
                  // Dopnij do Site (tak jak TplMgr.addComponent).
                  const siteEntry = Object.entries(bundle.map).find(
                    ([, v]) => (v as Record<string, unknown>).__type === "Site",
                  );
                  if (!siteEntry) throw new Error("NO_SITE: bundle bez wpisu Site");
                  const [siteIid, siteRaw] = siteEntry as [string, Record<string, unknown>];
                  const pushRef = (field: string, iid: string) => {
                    const arr = Array.isArray(siteRaw[field]) ? [...(siteRaw[field] as unknown[])] : [];
                    arr.push({ __ref: iid });
                    return arr;
                  };
                  map[siteIid] = {
                    ...siteRaw,
                    components: pushRef("components", rootComponentIid),
                    ...(arenaIid ? { pageArenas: pushRef("pageArenas", arenaIid) } : {}),
                  };
                  return { map };
                },
                { dryRun: a.dryRun as boolean | undefined, saveMode: "full" },
              );
              return out;
            }),
        );
        return result;
      },
    },
    {
      name: "plasmic_create_component",
      annotations: A_WRITE,
      description: "Nowy komponent z fixture wygenerowanego kodem WAB (podgraf + patch Site).",
      schema: {
        projectId: z.string(),
        name: z.string(),
        branchId: z.string().optional(),
        ...idKey,
        ...dry,
      },
      handler: async (a) => {
        const key = `create_component:${a.projectId}:${(a.idempotencyKey as string | undefined) ?? (a.name as string)}`;
        const { result } = await idempotentLive(ctx.stateDir + "/idempotency", key, a.dryRun as boolean | undefined, () =>
          writeOp(ctx, "plasmic_create_component", a.projectId as string, a.name as string,
            key,
            async () => {
              const fixture = loadFixture("comp-template.json");
              let createdId: string | null = null;
              const out = await c.mutate(
                a.projectId as string,
                a.branchId as string | undefined,
                (bundle) => {
                  const { map, rootComponentIid, arenaIid, arenaType } = cloneFixture(fixture, {
                    name: a.name as string,
                  });
                  createdId = rootComponentIid;
                  const siteEntry = Object.entries(bundle.map).find(
                    ([, v]) => (v as Record<string, unknown>).__type === "Site",
                  );
                  if (!siteEntry) throw new Error("NO_SITE: bundle bez wpisu Site");
                  const [siteIid, siteRaw] = siteEntry as [string, Record<string, unknown>];
                  const pushRef = (field: string, iid: string) => {
                    const arr = Array.isArray(siteRaw[field]) ? [...(siteRaw[field] as unknown[])] : [];
                    arr.push({ __ref: iid });
                    return arr;
                  };
                  map[siteIid] = {
                    ...siteRaw,
                    components: pushRef("components", rootComponentIid),
                    ...(arenaIid && arenaType
                      ? {
                        [arenaType === "PageArena" ? "pageArenas" : "componentArenas"]: pushRef(
                          arenaType === "PageArena" ? "pageArenas" : "componentArenas",
                          arenaIid,
                        ),
                      }
                      : {}),
                  };
                  return { map };
                },
                { dryRun: a.dryRun as boolean | undefined, saveMode: "full" },
              );
              return { ...out, id: createdId };
            }),
        );
        return result;
      },
    },
    {
      name: "plasmic_insert",
      annotations: A_OVERWRITE,
      description: "Upsert surowego wpisu mapy bundle (tokeny, warianty, węzły). Wpięcie w rodzica przez plasmic_update.",
      schema: {
        projectId: z.string(),
        entry: z.record(z.string(), z.unknown()),
        elementId: z.string().optional().describe("iid; domyślnie generowane"),
        branchId: z.string().optional(),
        ...idKey,
        ...dry,
      },
      handler: async (a) => {
        const entry = a.entry as Record<string, unknown>;
        if (!entry.__type) throw new Error("entry wymaga pola __type");
        const iid = (a.elementId as string | undefined) ?? (entry.uuid as string) ?? newIid();
        const key = `insert:${a.projectId}:${(a.idempotencyKey as string | undefined) ?? iid}`;
        const { result } = await idempotentLive(ctx.stateDir + "/idempotency", key, a.dryRun as boolean | undefined, () =>
          writeOp(ctx, "plasmic_insert", a.projectId as string, iid, key, () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, () => ({
              map: { [iid]: { ...entry } },
            }), { dryRun: a.dryRun as boolean | undefined }),
          ),
        );
        return { ...result, id: iid };
      },
    },
    {
      name: "plasmic_update",
      annotations: A_OVERWRITE,
      description: "Scal pola wpisu (merge). Target odczytywany ponownie przed zapisem.",
      schema: {
        projectId: z.string(),
        elementId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        patch: z.record(z.string(), z.unknown()),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async (a) =>
        writeOp(ctx, "plasmic_update", a.projectId as string, a.elementId as string,
          JSON.stringify(a.patch),
          () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, (bundle) => {
              const { iid, entry } = resolve(bundle, a.elementId as string);
              assertPageAncestry(bundle.map as Record<string, unknown>, iid, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              return { map: { [iid]: { ...entry.raw, ...(a.patch as object) } } };
            }, { dryRun: a.dryRun as boolean | undefined }),
        ),
    },
    {
      name: "plasmic_delete",
      annotations: A_DELETE,
      description: "Usuń wpis. Bez force odmawia przy wiszących referencjach.",
      schema: {
        projectId: z.string(),
        elementId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        force: z.boolean().optional(),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async (a) =>
        writeOp(ctx, "plasmic_delete", a.projectId as string, a.elementId as string,
          a.elementId as string,
          () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, (bundle) => {
              const { iid } = resolve(bundle, a.elementId as string);
              assertPageAncestry(bundle.map as Record<string, unknown>, iid, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              if (!a.force) {
                const refs = Object.entries(bundle.map)
                  .filter(([k, v]) => k !== iid && JSON.stringify(v).includes(iid))
                  .map(([k]) => k);
                if (refs.length) {
                  throw new Error(`DANGLING_REFS from ${refs.join(", ")} — użyj force:true`);
                }
              }
              return { toDeleteIids: [iid] };
            }, { dryRun: a.dryRun as boolean | undefined }),
        ),
    },
    {
      name: "plasmic_set_props",
      annotations: A_ADD,
      description: "Scal props wpisu.",
      schema: {
        projectId: z.string(),
        elementId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        props: z.record(z.string(), z.unknown()),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async (a) =>
        writeOp(ctx, "plasmic_set_props", a.projectId as string, a.elementId as string,
          JSON.stringify(a.props),
          () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, (bundle) => {
              const { iid, entry } = resolve(bundle, a.elementId as string);
              // Model WAB nie ma pola `props` — propsy TplTag żyją w VariantSetting.attrs.
              if (entry.type !== "TplTag") {
                throw new Error(
                  `MODEL_LIMIT: set_props wspiera tylko TplTag (attrs), a ${iid} to ${entry.type}. ` +
                  `Pola modelu ${entry.type} sprawdź przez read.`,
                );
              }
              assertPageAncestry(bundle.map as Record<string, unknown>, iid, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              const vsRef = (entry.raw.vsettings as Array<{ __ref: string }> | undefined)?.[0];
              if (!vsRef) throw new Error(`MODEL_LIMIT: ${iid} nie ma vsettings`);
              const vs = bundle.map[vsRef.__ref] as Record<string, unknown> | undefined;
              if (!vs || typeof vs !== "object") throw new Error(`MODEL_LIMIT: brak wpisu ${vsRef.__ref}`);
              // Wartości attrs to xrefy do osobnych wpisów Expr (nie inline).
              const prev = (vs.attrs as Record<string, unknown> | undefined) ?? {};
              const nextAttrs: Record<string, unknown> = { ...prev };
              const newEntries: Record<string, Record<string, unknown>> = {};
              for (const [k, v] of Object.entries(a.props as Record<string, unknown>)) {
                if (!["string", "number", "boolean"].includes(typeof v)) {
                  throw new Error(
                    `MODEL_LIMIT: set_props przyjmuje tylko string/number/boolean, a '${k}' to ${typeof v}.`,
                  );
                }
                const exprIid = newIid();
                newEntries[exprIid] = {
                  __type: "CustomCode",
                  code: JSON.stringify(v),
                  fallback: null,
                };
                nextAttrs[k] = { __ref: exprIid };
              }
              return {
                map: {
                  ...newEntries,
                  [vsRef.__ref]: { ...vs, attrs: nextAttrs },
                },
              };
            }, { dryRun: a.dryRun as boolean | undefined }),
        ),
    },
    {
      name: "plasmic_set_link_destination",
      annotations: A_ADD,
      description: "Set a static string destination on an existing native anchor TplTag.",
      schema: {
        projectId: z.string(),
        elementId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        href: z.string(),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async (a) => {
        if (typeof a.href !== "string") {
          throw new Error("INVALID_HREF: expected a string");
        }
        return writeOp(ctx, "plasmic_set_link_destination", a.projectId as string, a.elementId as string,
          JSON.stringify(a.href),
          () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, (bundle) => {
              const { iid, entry } = resolve(bundle, a.elementId as string);
              if (entry.type !== "TplTag" || entry.raw.tag !== "a") {
                throw new Error(`MODEL_LIMIT: link destination requires a native anchor TplTag, got ${entry.type}`);
              }
              assertPageAncestry(bundle.map as Record<string, unknown>, iid, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              const vsRef = (entry.raw.vsettings as Array<{ __ref: string }> | undefined)?.[0];
              if (!vsRef) throw new Error(`MODEL_LIMIT: ${iid} has no VariantSetting`);
              const vs = bundle.map[vsRef.__ref];
              if (!vs || typeof vs !== "object") throw new Error(`MODEL_LIMIT: missing VariantSetting ${vsRef.__ref}`);
              const exprIid = newIid();
              return {
                map: {
                  [exprIid]: { __type: "CustomCode", code: JSON.stringify(a.href), fallback: null },
                  [vsRef.__ref]: {
                    ...vs,
                    attrs: {
                      ...((vs.attrs as Record<string, unknown> | undefined) ?? {}),
                      href: { __ref: exprIid },
                    },
                  },
                },
              };
            }, { dryRun: a.dryRun as boolean | undefined }),
        );
      },
    },
    {
      name: "plasmic_set_variant_text",
      annotations: A_OVERWRITE,
      description: "Set an existing RawText entry through exactly one named VariantSetting; no default-variant fallback.",
      schema: {
        projectId: z.string().min(1),
        componentId: z.string().min(1),
        rawTextId: z.string().min(1).describe("Exact iid of an existing RawText entry"),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        variantName: z.string().min(1).refine(value => value.trim().length > 0)
          .describe("Exact non-empty name of one variant in componentId"),
        text: z.string().max(5000),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async a => {
        if (typeof a.text !== "string") throw new Error("INVALID_TEXT: expected a string");
        if (typeof a.variantName !== "string" || !a.variantName.trim()) {
          throw new Error("INVALID_VARIANT_NAME: expected a non-empty exact name");
        }
        return writeOp(ctx, "plasmic_set_variant_text", a.projectId as string,
          a.rawTextId as string,
          JSON.stringify({ componentId: a.componentId, variantName: a.variantName, text: a.text }),
          () => c.mutate(a.projectId as string, a.branchId as string | undefined, bundle => {
            const map = bundle.map;
            const component = map[a.componentId as string];
            if (component?.__type !== "Component") {
              throw new Error(`COMPONENT_NOT_FOUND_OR_INVALID "${a.componentId}"`);
            }
            const rawText = map[a.rawTextId as string];
            if (rawText?.__type !== "RawText") {
              throw new Error(`WRONG_NODE_TYPE "${a.rawTextId}": expected RawText`);
            }
            assertPageAncestry(map as Record<string, unknown>, a.rawTextId as string, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
            if (typeof rawText.text !== "string") {
              throw new Error(`RAW_TEXT_INVALID "${a.rawTextId}": text must be a string`);
            }
            const refId = (value: unknown, label: string, expectedType?: string): string => {
              const iid = value && typeof value === "object" && !Array.isArray(value)
                ? (value as { __ref?: unknown }).__ref
                : undefined;
              if (typeof iid !== "string" || !iid ||
                  !map[iid] || (expectedType && map[iid]!.__type !== expectedType)) {
                throw new Error(`MALFORMED_REFERENCE "${label}"`);
              }
              return iid;
            };
            const componentVariants = component.variants;
            if (!Array.isArray(componentVariants)) {
              throw new Error(`VARIANTS_INVALID "${a.componentId}"`);
            }
            const namedVariants = componentVariants
              .map(ref => refId(ref, `${a.componentId}.variants`, "Variant"))
              .filter(iid => map[iid]!.name === a.variantName);
            if (namedVariants.length === 0) {
              throw new Error(`VARIANT_NOT_FOUND "${a.variantName}" in "${a.componentId}"`);
            }
            if (namedVariants.length !== 1) {
              throw new Error(`VARIANT_AMBIGUOUS "${a.variantName}" in "${a.componentId}"`);
            }
            const variantId = namedVariants[0]!;
            const rootId = refId(component.tplTree, `${a.componentId}.tplTree`);
            if (!["TplTag", "TplComponent"].includes(map[rootId]!.__type as string)) {
              throw new Error(`WRONG_COMPONENT_ROOT_TYPE "${a.componentId}"`);
            }
            const stack = [rootId];
            const visited = new Set<string>();
            let targetSettings = 0;
            while (stack.length) {
              const iid = stack.pop()!;
              if (visited.has(iid)) throw new Error(`TPL_TREE_CYCLE_OR_SHARED_NODE "${iid}"`);
              visited.add(iid);
              const node = map[iid]!;
              if (node.__type === "TplComponent") continue;
              if (node.__type !== "TplTag") throw new Error(`WRONG_NODE_TYPE "${iid}": expected TplTag`);
              if (!Array.isArray(node.vsettings) || !Array.isArray(node.children)) {
                throw new Error(`TPL_TAG_INVALID "${iid}"`);
              }
              for (const settingRef of node.vsettings) {
                const settingId = refId(settingRef, `${iid}.vsettings`, "VariantSetting");
                const setting = map[settingId]!;
                if (!Array.isArray(setting.variants)) {
                  throw new Error(`VARIANT_SETTING_INVALID "${settingId}"`);
                }
                const settingVariants = setting.variants.map(ref =>
                  refId(ref, `${settingId}.variants`, "Variant"));
                if (settingVariants.length === 1 && settingVariants[0] === variantId) {
                  if (setting.text !== null && setting.text !== undefined) {
                    const settingRawTextId = refId(setting.text, `${settingId}.text`, "RawText");
                    if (settingRawTextId === a.rawTextId) targetSettings += 1;
                  }
                }
              }
              for (const childRef of node.children) {
                const childId = refId(childRef, `${iid}.children`);
                if (!["TplTag", "TplComponent"].includes(map[childId]!.__type as string)) {
                  throw new Error(`WRONG_CHILD_TYPE "${childId}"`);
                }
                stack.push(childId);
              }
            }
            if (targetSettings === 0) {
              throw new Error(`VARIANT_SETTING_NOT_FOUND "${a.variantName}" for "${a.rawTextId}"`);
            }
            if (targetSettings !== 1) {
              throw new Error(`VARIANT_SETTING_AMBIGUOUS "${a.variantName}" for "${a.rawTextId}"`);
            }
            const rawTextOwners = Object.values(map).filter(entry =>
              entry.__type === "VariantSetting" &&
              entry.text && typeof entry.text === "object" &&
              (entry.text as { __ref?: unknown }).__ref === a.rawTextId);
            if (rawTextOwners.length !== 1) {
              throw new Error(`RAW_TEXT_SHARED "${a.rawTextId}"`);
            }
            return { map: { [a.rawTextId as string]: { ...rawText, text: a.text as string } } };
          }, { dryRun: a.dryRun as boolean | undefined }),
        );
      },
    },
    {
      name: "plasmic_set_styles",
      annotations: A_WRITE,
      description: "Scal style CSS (RuleSet.values) przez base VariantSetting węzła Tpl.",
      schema: {
        projectId: z.string(),
        elementId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, target must belong to this Page"),
        styles: z.record(z.string(), z.unknown()),
        branchId: z.string().optional(),
        ...dry,
      },
      handler: async (a) =>
        writeOp(ctx, "plasmic_set_styles", a.projectId as string, a.elementId as string,
          JSON.stringify(a.styles),
          () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined, (bundle) => {
              const { iid, entry } = resolve(bundle, a.elementId as string);
              // Style żyją w RuleSet.values wskazywanym przez VariantSetting.rs.
              if (entry.type !== "TplTag" && entry.type !== "TplComponent") {
                throw new Error(
                  `MODEL_LIMIT: set_styles wspiera TplTag/TplComponent, a ${iid} to ${entry.type}.`,
                );
              }
              assertPageAncestry(bundle.map as Record<string, unknown>, iid, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
              const vsRef = (entry.raw.vsettings as Array<{ __ref: string }> | undefined)?.[0];
              if (!vsRef) throw new Error(`MODEL_LIMIT: ${iid} nie ma vsettings`);
              const vs = bundle.map[vsRef.__ref] as Record<string, unknown> | undefined;
              if (!vs || typeof vs !== "object") throw new Error(`MODEL_LIMIT: brak wpisu ${vsRef.__ref}`);
              const rs = vs.rs as { __ref: string } | Record<string, unknown> | undefined;
              if (!rs || typeof rs !== "object") throw new Error(`MODEL_LIMIT: ${vsRef.__ref} nie ma rs`);
              if (typeof (rs as { __ref?: string }).__ref === "string") {
                const rsIid = (rs as { __ref: string }).__ref;
                const rsEntry = bundle.map[rsIid] as Record<string, unknown> | undefined;
                if (!rsEntry) throw new Error(`MODEL_LIMIT: brak RuleSet ${rsIid}`);
                const prev = (rsEntry.values as Record<string, unknown> | undefined) ?? {};
                return {
                  map: {
                    [rsIid]: { ...rsEntry, values: { ...prev, ...(a.styles as object) } },
                  },
                };
              }
              const prev = ((rs as Record<string, unknown>).values as Record<string, unknown> | undefined) ?? {};
              return {
                map: {
                  [vsRef.__ref]: {
                    ...vs,
                    rs: { ...(rs as object), values: { ...prev, ...(a.styles as object) } },
                  },
                },
              };
            }, { dryRun: a.dryRun as boolean | undefined }),
        ),
    },
    {
      name: "plasmic_use_component",
      annotations: A_WRITE,
      description:
        "Wstaw instancję komponentu przez klon istniejącej instancji. Klon dostaje własne VariantSetting/RuleSet/attrs (bez współdzielenia ze wzorcem) i jest podpinany do children rodzica, więc jest widoczny i renderowany.",
      schema: {
        projectId: z.string(),
        componentId: z.string(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, parent must belong to this Page"),
        parentElementId: z.string().optional().describe(
          "Kontener (TplTag), do którego children dopinamy instancję; domyślnie rodzic wzorcowej instancji",
        ),
        index: z.number().int().min(0).optional().describe("Pozycja w children rodzica; domyślnie na końcu"),
        branchId: z.string().optional(),
        ...idKey,
        ...dry,
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const componentId = a.componentId as string;
        const key = `use:${projectId}:${(a.idempotencyKey as string | undefined) ?? componentId}`;
        const { result } = await idempotentLive(ctx.stateDir + "/idempotency", key, a.dryRun as boolean | undefined, () =>
          writeOp(ctx, "plasmic_use_component", projectId, componentId, key,
            async () => {
              let createdId: string | null = null;
              let parentAttached = false;
              const out = await c.mutate(
                projectId,
                a.branchId as string | undefined,
                (bundle) => {
                  const map = bundle.map;
                  const { iid } = resolve(bundle, componentId);
                  const template = Object.entries(map).find(([, value]) => {
                    if (!value || typeof value !== "object") return false;
                    const entry = value as Record<string, unknown>;
                    const component = entry.component as Record<string, unknown> | undefined;
                    return entry.__type === "TplComponent" && component?.__ref === iid;
                  });
                  if (!template) {
                    throw new Error(
                      "NO_INSTANCE: brak instancji tego komponentu do sklonowania — wstaw pierwszą w Studio, potem klonuj przez MCP",
                    );
                  }
                  // Sharing the template's VariantSetting/RuleSet/attrs made every
                  // later style or prop edit mutate the template instance too.
                  const cloned = cloneInstanceAsPrivate(map, template[0], key);
                  createdId = cloned.instanceIid;
                  const patch: Record<string, Record<string, unknown>> = { ...cloned.patch };
                  const templateParent = (template[1].parent as { __ref?: string } | undefined)?.__ref;
                  const targetParent = (a.parentElementId as string | undefined) ?? templateParent;
                  if (targetParent) {
                    const parent = map[targetParent] as Record<string, unknown> | undefined;
                    const children = parent?.children;
                    if (!parent || !Array.isArray(children)) {
                      throw new Error(
                        `PARENT_NOT_A_CONTAINER "${targetParent}" — pass the iid of an existing TplTag container`,
                      );
                    }
                    assertPageAncestry(map as Record<string, unknown>, targetParent, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
                    const index = (a.index as number | undefined) ?? children.length;
                    if (!Number.isInteger(index) || index < 0 || index > children.length) {
                      throw new Error(`INDEX_OUT_OF_RANGE ${index} — parent has ${children.length} children`);
                    }
                    const next = [...children];
                    next.splice(index, 0, { __ref: cloned.instanceIid });
                    patch[targetParent] = { ...parent, children: next };
                    patch[cloned.instanceIid] = { ...patch[cloned.instanceIid]!, parent: { __ref: targetParent } };
                    parentAttached = true;
                  }
                  return { map: patch };
                },
                { dryRun: a.dryRun as boolean | undefined, saveMode: "full" },
              );
              return {
                ...out,
                id: createdId,
                parentAttached,
                ...(parentAttached
                  ? {}
                  : {
                    warning:
                      "INSTANCE_NOT_ATTACHED: klon nie jest w children żadnego rodzica — dodaj parentElementId, inaczej nie będzie renderowany",
                  }),
              };
            }),
        );
        return result;
      },
    },
    {
      name: "plasmic_validate",
      annotations: A_READ,
      description: "Lokalna walidacja bundle: parsowanie, __type, dangling refs.",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const problems: string[] = [];
        const keys = new Set(Object.keys(rev.bundle.map));
        for (const [iid, v] of Object.entries(rev.bundle.map)) {
          if (!v || typeof v !== "object") {
            problems.push(`${iid}: not an object`);
            continue;
          }
          if (!("__type" in (v as object))) problems.push(`${iid}: missing __type`);
        }
        // Prosty skan wiszących referencji: wartości string równe iid, którego brak w mapie.
        const text = JSON.stringify(rev.bundle.map);
        const cands = new Set<string>();
        const re = /"([A-Za-z0-9_-]{10,})"/g;
        let m: RegExpExecArray | null;
        while ((m = re.exec(text)) !== null) {
          const v = m[1]!;
          if (!keys.has(v) && /^[A-Z]/.test(v)) cands.add(v);
        }
        return {
          revision: rev.revision,
          entries: keys.size,
          hash: sha256(text),
          problems: problems.slice(0, 50),
          suspectRefs: [...cands].slice(0, 20),
          valid: problems.length === 0,
        };
      },
    },
    {
      name: "plasmic_get_changes",
      // Tylko odczyt danych Plasmic — narzędzie cache'uje lokalny hash
      // ostatnio widzianej rewizji, nie zmienia projektu.
      annotations: A_READ,
      description: "Numer rewizji + hash vs ostatnio widziane (wykrywanie zmian).",
      schema: { projectId: z.string(), branchId: z.string().optional() },
      handler: async (a) => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const hash = sha256(JSON.stringify(rev.bundle.map));
        const { readFile, writeFile } = await import("node:fs/promises");
        const { join } = await import("node:path");
        const dir = ctx.stateDir + "/seen";
        // Zapis znacznika "seen" jest jedynym miejscem, które realnie zawiodło
        // produkcyjnie (EACCES na /state/seen/<project>__main.json).
        await requireWritableStateDir(dir, "plasmic_get_changes seen marker");
        const cacheKey = `${String(a.projectId)}__${String(a.branchId ?? "main")}`.replace(/[^a-zA-Z0-9_-]/g, "_");
        const f = join(dir, `${cacheKey}.json`);
        const prev = JSON.parse((await readFile(f, "utf8").catch(() => "null")) as string) as {
          revision: number;
          hash: string;
        } | null;
        await writeFile(f, JSON.stringify({ revision: rev.revision, hash }));
        return {
          revision: rev.revision,
          hash,
          lastSeen: prev,
          changed: !prev || prev.revision !== rev.revision || prev.hash !== hash,
        };
      },
    },
  ];
}
