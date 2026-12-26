/**
 * Published-revision read and guarded publish for the Plasmic MCP.
 *
 * The published revision is the latest WAB PkgVersion of a design branch; its
 * `revisionId` maps to the exact ProjectRevision that was shipped. Publishing
 * pins `revisionNum`, so a concurrent Studio save can never be included
 * implicitly, and it is refused unless the whole diff against the published
 * revision is inside the caller's explicit expected components.
 */
import { withProjectLock } from "@design-stack/contracts/locks";
import { auditLog } from "@design-stack/contracts/audit";
import { requireWritableStateDir } from "@design-stack/contracts/state";
import { sha256 } from "@design-stack/contracts/sync";
import type {
  BundleDoc,
  PlasmicClient,
  ProjectRev,
  ProjectVersionMeta,
} from "@design-stack/plasmic-client";
import type { ToolDef } from "@design-stack/mcp-server";
import { dirname } from "node:path";
import { z } from "zod";
import type { PlasmicCtx } from "./tools.ts";

const DEFAULT_SITE_LIMIT = 100;
const MAX_SITE_LIMIT = 100;
const MAX_BUNDLE_ENTRIES = 50_000;
const MAX_ERROR_ENTRIES = 100;

export interface SiteChangePageOptions {
  offset?: number;
  limit?: number;
  expectedRevision?: number | string;
  expectedRevisionId?: string;
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);

/** JSON with sorted object keys, so equal content always hashes equally. */
export function stableStringify(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(",")}]`;
  if (isObj(value)) {
    return `{${Object.keys(value)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stableStringify(value[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function collectRefs(value: unknown, out: Set<string>): void {
  if (Array.isArray(value)) {
    for (const item of value) collectRefs(item, out);
    return;
  }
  if (!isObj(value)) return;
  if (typeof value.__ref === "string") out.add(value.__ref);
  for (const nested of Object.values(value)) collectRefs(nested, out);
}

function entryType(raw: Record<string, unknown>): string {
  return String(raw.__type ?? "unknown");
}

function entryName(raw: Record<string, unknown>, iid: string): string {
  return String(raw.name ?? iid);
}

/** WAB model roots: `Component` covers both pages and components. */
function componentRoots(
  map: Record<string, Record<string, unknown>>,
): Array<{ iid: string; name: string }> {
  return Object.entries(map)
    .filter(([, raw]) => isObj(raw) && raw.__type === "Component")
    .map(([iid, raw]) => ({ iid, name: entryName(raw, iid) }));
}

export interface ComponentChange {
  name: string;
  change: "modified" | "added" | "removed";
}

export interface EntryChange {
  iid: string;
  type: string;
  name: string;
  change: "modified" | "added" | "removed";
}

export interface BundleDiff {
  /** False when there is no published baseline to compare against. */
  identical: boolean;
  changedComponents: ComponentChange[];
  /** Changed entries that belong to no component (site, tokens, arenas, ...). */
  siteChanges: EntryChange[];
  truncated: boolean;
  bundleVersions: { published: string | null; current: string | null };
  /** A differing bundle version can make entries incomparable after a WAB upgrade. */
  bundleVersionsMatch: boolean;
  /** Total number of site-level changes in the complete (unpaginated) diff. */
  totalSiteChanges: number;
  /** Zero-based offset of the first entry in `siteChanges`. */
  siteOffset: number;
  /** Maximum number of site entries requested for this page. */
  siteLimit: number;
  /** True when more site entries remain after this page. */
  hasMore: boolean;
  /** Next offset to request, or null when complete. */
  nextSiteOffset: number | null;
}

interface ComponentDigest {
  iid: string;
  digest: string;
  reachable: Set<string>;
}

function componentDigests(
  map: Record<string, Record<string, unknown>>,
): Map<string, ComponentDigest> {
  const out = new Map<string, ComponentDigest>();
  for (const root of componentRoots(map)) {
    const reachable = new Set<string>();
    const stack = [root.iid];
    while (stack.length) {
      const iid = stack.pop()!;
      if (reachable.has(iid) || !map[iid]) continue;
      reachable.add(iid);
      const refs = new Set<string>();
      collectRefs(map[iid], refs);
      for (const ref of refs) if (!reachable.has(ref)) stack.push(ref);
    }
    const material = [...reachable]
      .sort()
      .map((iid) => `${iid}:${sha256(stableStringify(map[iid]))}`)
      .join("\n");
    const key = out.has(root.name) ? `${root.name}#${root.iid}` : root.name;
    out.set(key, { iid: root.iid, digest: sha256(material), reachable });
  }
  return out;
}

function union(sets: Array<Set<string>>): Set<string> {
  const all = new Set<string>();
  for (const set of sets) for (const iid of set) all.add(iid);
  return all;
}

function sameEntry(
  a: Record<string, unknown> | undefined,
  b: Record<string, unknown> | undefined,
): boolean {
  if (!a || !b) return a === b;
  return stableStringify(a) === stableStringify(b);
}

function normalizePageLimit(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return DEFAULT_SITE_LIMIT;
  const n = Math.trunc(value);
  if (n <= 0) return DEFAULT_SITE_LIMIT;
  return Math.min(n, MAX_SITE_LIMIT);
}

function normalizePageOffset(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return 0;
  return Math.max(0, Math.trunc(value));
}

/**
 * Attribute every entry difference to its owning component, or to the site
 * bucket when no component reaches it. A change shared by two components is
 * attributed to both, so the publish guard cannot misattribute it.
 *
 * Returns the complete diff (all site changes). Use `pageBundleDiff` for a
 * bounded read view; the publish guard must validate the full diff.
 */
export function diffBundles(
  published: BundleDoc | null,
  current: BundleDoc,
): BundleDiff {
  const currentMap = current.map;
  const publishedMap = published?.map ?? null;
  for (const map of [currentMap, publishedMap]) {
    if (map && Object.keys(map).length > MAX_BUNDLE_ENTRIES) {
      throw new Error(`DIFF_BUNDLE_TOO_LARGE: more than ${MAX_BUNDLE_ENTRIES} entries`);
    }
  }

  const pubDigests = publishedMap ? componentDigests(publishedMap) : new Map<string, ComponentDigest>();
  const curDigests = componentDigests(currentMap);

  const changedComponents: ComponentChange[] = [];
  for (const name of [...new Set([...pubDigests.keys(), ...curDigests.keys()])].sort()) {
    const before = pubDigests.get(name);
    const after = curDigests.get(name);
    if (before && !after) changedComponents.push({ name, change: "removed" });
    else if (!before && after) changedComponents.push({ name, change: "added" });
    else if (before && after && before.digest !== after.digest) {
      changedComponents.push({ name, change: "modified" });
    }
  }

  const owned = union([
    ...pubDigests.values(),
    ...curDigests.values(),
  ].map((d) => d.reachable));

  const siteChanges: EntryChange[] = [];
  for (const [iid, raw] of Object.entries(currentMap)) {
    if (owned.has(iid)) continue;
    const before = publishedMap?.[iid];
    if (!before) {
      siteChanges.push({ iid, type: entryType(raw), name: entryName(raw, iid), change: "added" });
    } else if (!sameEntry(before, raw)) {
      siteChanges.push({ iid, type: entryType(raw), name: entryName(raw, iid), change: "modified" });
    }
  }
  for (const [iid, raw] of Object.entries(publishedMap ?? {})) {
    if (owned.has(iid) || currentMap[iid]) continue;
    siteChanges.push({ iid, type: entryType(raw), name: entryName(raw, iid), change: "removed" });
  }

  const publishedVersion = typeof published?.version === "string" ? published.version : null;
  const currentVersion = typeof current.version === "string" ? current.version : null;

  return {
    identical: !!publishedMap && changedComponents.length === 0 && siteChanges.length === 0,
    changedComponents,
    siteChanges,
    truncated: false,
    bundleVersions: { published: publishedVersion, current: currentVersion },
    bundleVersionsMatch: publishedVersion !== null && publishedVersion === currentVersion,
    totalSiteChanges: siteChanges.length,
    siteOffset: 0,
    siteLimit: siteChanges.length,
    hasMore: false,
    nextSiteOffset: null,
  };
}

/** Bounded page view over a complete diff. Does not mutate the source diff. */
export function pageBundleDiff(
  diff: BundleDiff,
  options?: SiteChangePageOptions,
): BundleDiff {
  const offset = normalizePageOffset(options?.offset);
  const limit = normalizePageLimit(options?.limit);
  const page = diff.siteChanges.slice(offset, offset + limit);
  const hasMore = offset + page.length < diff.siteChanges.length;
  return {
    ...diff,
    siteChanges: page,
    truncated: hasMore,
    siteOffset: offset,
    siteLimit: limit,
    hasMore,
    nextSiteOffset: hasMore ? offset + page.length : null,
  };
}

export interface PublishedState {
  published: {
    pkgVersionId: string;
    version: string;
    revisionId: string | null;
    revision: number | null;
    createdAt: string;
  } | null;
  publishedRev: ProjectRev | null;
  current: ProjectRev;
}

/** WAB ids are opaque path segments; reject empty/untrimmed/"@" (project@branch separator). */
function assertProjectBranch(projectId: string, branchId?: string): void {
  const invalid = (v: string) => !v.trim() || v.trim() !== v || v.includes("@");
  if (invalid(projectId)) throw new Error("INVALID_PROJECT_ID");
  if (branchId !== undefined && invalid(branchId)) throw new Error("INVALID_BRANCH_ID");
}

/** Read the latest published version and the current revision of one branch. */
export async function readPublishedState(
  client: PlasmicClient,
  projectId: string,
  branchId?: string,
): Promise<PublishedState> {
  assertProjectBranch(projectId, branchId);
  const current = await client.getProjectRev(projectId, branchId);
  const latest: ProjectVersionMeta | null = await client.getLatestPublishedVersion(
    projectId,
    branchId,
  );
  if (!latest) return { published: null, publishedRev: null, current };
  const base = {
    pkgVersionId: latest.id,
    version: latest.version,
    revisionId: latest.revisionId ?? null,
    createdAt: String(latest.createdAt),
  };
  if (!latest.revisionId) {
    return { published: { ...base, revision: null }, publishedRev: null, current };
  }
  const publishedRev = await client.getProjectRevisionById(projectId, latest.revisionId);
  return {
    published: { ...base, revision: publishedRev.revision },
    publishedRev,
    current,
  };
}

export interface PublishedRevisionRead {
  projectId: string;
  branchId: string;
  published: PublishedState["published"];
  current: { revision: number; revisionId: string };
  diff: BundleDiff | { available: false; reason: string };
  /** Total site-level changes in the complete diff (when diff is available). */
  siteTotal?: number;
  siteOffset?: number;
  siteLimit?: number;
  hasMore?: boolean;
  nextSiteOffset?: number | null;
}

/** Read-only: published revision of a project plus its diff against the current revision. */
export async function readPublishedRevision(
  client: PlasmicClient,
  projectId: string,
  branchId?: string,
  options?: SiteChangePageOptions,
): Promise<PublishedRevisionRead> {
  const opts = options ?? {};
  const state = await readPublishedState(client, projectId, branchId);

  // Optional revision pinning: a concurrent revision change must be reported,
  // never silently treated as the same pinned revision.
  if (opts.expectedRevision !== undefined && Number(opts.expectedRevision) !== state.current.revision) {
    throw new Error(
      `PUBLISHED_REVISION_DRIFT: current revision ${state.current.revision} (${state.current.revId}) ` +
        `does not match pinned revision ${opts.expectedRevision} (concurrent revision change)`,
    );
  }
  if (opts.expectedRevisionId !== undefined && String(opts.expectedRevisionId) !== state.current.revId) {
    throw new Error(
      `PUBLISHED_REVISION_DRIFT: current revision id ${state.current.revId} ` +
        `does not match pinned revision id ${opts.expectedRevisionId} (concurrent revision change)`,
    );
  }

  if (state.published && !state.publishedRev) {
    return {
      projectId,
      branchId: branchId ?? "main",
      published: state.published,
      current: { revision: state.current.revision, revisionId: state.current.revId },
      diff: { available: false, reason: "PUBLISHED_REVISION_UNMAPPED" },
    };
  }

  const full = state.publishedRev
    ? diffBundles(state.publishedRev.bundle, state.current.bundle)
    : diffBundles(null, state.current.bundle);
  const diff = pageBundleDiff(full, { offset: opts.offset, limit: opts.limit });

  return {
    projectId,
    branchId: branchId ?? "main",
    published: state.published,
    current: { revision: state.current.revision, revisionId: state.current.revId },
    diff,
    siteTotal: full.totalSiteChanges,
    siteOffset: diff.siteOffset,
    siteLimit: diff.siteLimit,
    hasMore: diff.hasMore,
    nextSiteOffset: diff.nextSiteOffset,
  };
}

interface PublishPlan {
  state: PublishedState;
  diff: BundleDiff;
  alreadyPublished: boolean;
}

function formatEntryList(entries: EntryChange[], max: number): string {
  const shown = entries.slice(0, max).map((e) => `${e.iid}:${e.type}:${e.change}`);
  const extra = entries.length - shown.length;
  return extra > 0 ? `${shown.join(", ")} ... (+${extra} more)` : shown.join(", ");
}

function formatIidList(iids: string[], max: number): string {
  const shown = iids.slice(0, max);
  const extra = iids.length - shown.length;
  return extra > 0 ? `${shown.join(", ")} ... (+${extra} more)` : shown.join(", ");
}

async function planPublish(
  client: PlasmicClient,
  projectId: string,
  expected: string[],
  expectedSite: string[],
): Promise<PublishPlan> {
  const state = await readPublishedState(client, projectId);
  if (state.published?.revisionId && state.published.revisionId === state.current.revId) {
    return { state, diff: diffBundles(state.publishedRev!.bundle, state.current.bundle), alreadyPublished: true };
  }
  // A published version whose revision cannot be read has no comparable
  // baseline: removed entries would be invisible, so nothing can be proven.
  if (state.published && !state.publishedRev) {
    throw new Error(
      `PUBLISH_BASELINE_UNMAPPED: published version ${state.published.version} (${state.published.pkgVersionId}) ` +
      "has no mapped revision; the pending diff cannot be proven. Nothing was published",
    );
  }
  const diff = diffBundles(state.publishedRev?.bundle ?? null, state.current.bundle);
  if (state.publishedRev && !diff.bundleVersionsMatch) {
    throw new Error(
      `PUBLISH_DIFF_BUNDLE_VERSION_MISMATCH: published ${diff.bundleVersions.published} != current ${diff.bundleVersions.current}; ` +
      "entries may be incomparable after a WAB upgrade, publish explicitly outside this guard",
    );
  }
  const allowed = new Set(expected);
  const unexpected = diff.changedComponents.filter((c) => !allowed.has(c.name));
  // Every site-level change needs an explicit iid allowlist entry, on both the
  // first publish and against a published baseline; absent/empty refuses all.
  // Validates the complete diff (all entries), not a paginated view.
  const allowedSite = new Set(expectedSite);
  const unexpectedSite = diff.siteChanges.filter((e) => !allowedSite.has(e.iid));
  if (unexpected.length || unexpectedSite.length) {
    throw new Error(
      "PUBLISH_DIFF_REFUSED: the pending diff is not only the expected components; nothing was published. " +
      `expected=[${expected.join(", ")}] ` +
      `unexpectedComponents=[${unexpected.map((c) => `${c.name}:${c.change}`).join(", ")}] ` +
      `siteChanges=[${formatEntryList(diff.siteChanges, MAX_ERROR_ENTRIES)}]` +
      (unexpectedSite.length
        ? ` unexpectedSiteEntries=[${formatIidList(unexpectedSite.map((e) => e.iid), MAX_ERROR_ENTRIES)}]`
        : ""),
    );
  }
  return { state, diff, alreadyPublished: false };
}

export interface PublishResult {
  status: "published" | "already-published";
  projectId: string;
  version: string | null;
  revision: number;
  revisionId: string;
  pkgVersionId: string | null;
  previousPublished: { version: string; revision: number | null; pkgVersionId: string } | null;
  diff: BundleDiff;
  deduped: boolean;
}

/** Guarded live publish of the current main revision; idempotent by revision. */
export async function publishProjectRevision(
  ctx: PlasmicCtx,
  input: {
    projectId: string;
    expectedComponents: string[];
    expectedSiteEntries?: string[];
    confirm?: boolean;
    description?: string;
    tags?: string[];
    dryRun?: boolean;
  },
): Promise<PublishResult | { dryRun: true; projectId: string; revision: number; diff: BundleDiff }> {
  const expected = [...new Set(input.expectedComponents.map((s) => s.trim()).filter(Boolean))];
  const expectedSite = [...new Set((input.expectedSiteEntries ?? []).map((s) => s.trim()).filter(Boolean))];
  if (expected.length === 0) throw new Error("PUBLISH_EXPECTED_COMPONENTS_REQUIRED");
  if (!input.dryRun && input.confirm !== true) {
    throw new Error("PUBLISH_CONFIRMATION_REQUIRED: pass confirm:true to publish");
  }
  const c = ctx.client;

  if (input.dryRun) {
    const plan = await planPublish(c, input.projectId, expected, expectedSite);
    return { dryRun: true, projectId: input.projectId, revision: plan.state.current.revision, diff: plan.diff };
  }

  await requireWritableStateDir(ctx.stateDir + "/locks", "plasmic_publish_project project lock");
  await requireWritableStateDir(dirname(ctx.auditFile), "plasmic_publish_project audit log");
  return withProjectLock(ctx.stateDir + "/locks", input.projectId, async () => {
    const plan = await planPublish(c, input.projectId, expected, expectedSite);
    const { state } = plan;
    const previousPublished = state.published
      ? {
          version: state.published.version,
          revision: state.published.revision,
          pkgVersionId: state.published.pkgVersionId,
        }
      : null;
    if (plan.alreadyPublished) {
      return {
        status: "already-published" as const,
        projectId: input.projectId,
        version: state.published!.version,
        revision: state.current.revision,
        revisionId: state.current.revId,
        pkgVersionId: state.published!.pkgVersionId,
        previousPublished,
        diff: plan.diff,
        deduped: true,
      };
    }

    const response = await c.publishProject(input.projectId, {
      revisionNum: state.current.revision,
      description: input.description,
      tags: input.tags,
      hostLessPackage: false,
      waitPrefill: false,
    });
    if (response.paywall !== "pass") {
      throw new Error(
        `PUBLISH_REFUSED_BY_WAB: ${String(response.paywall)}${response.description ? ` (${response.description})` : ""}; WAB rolled the publish back`,
      );
    }
    const pkgVersionId = response.response?.pkg?.id ?? null;

    // Read back the actual published version: the recorded revision must be
    // exactly the revision we pinned, not a newer concurrent save.
    const pkg = await c.getProjectPkg(input.projectId);
    const versions = pkg ? await c.listPkgVersions(pkg.id) : [];
    const readback =
      (pkgVersionId ? versions.find((v) => v.id === pkgVersionId) : undefined) ??
      versions
        .slice()
        .sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))[0];
    if (!readback || readback.revisionId !== state.current.revId) {
      throw new Error(
        `PUBLISH_READBACK_UNVERIFIED: expected revision ${state.current.revision} (${state.current.revId}), ` +
        `got ${readback ? `${readback.version} -> ${readback.revisionId ?? "no revision"}` : "no pkg version"}. Inspect WAB before retrying`,
      );
    }

    await auditLog(ctx.auditFile, {
      agent: ctx.agent,
      run: ctx.run,
      project: input.projectId,
      tool: "plasmic_publish_project",
      target: `revision:${state.current.revision}`,
      beforeHash: sha256(state.published?.revisionId ?? "none"),
      afterHash: sha256(`${readback.id}:${readback.revisionId}`),
      ok: true,
    });

    return {
      status: "published" as const,
      projectId: input.projectId,
      version: readback.version,
      revision: state.current.revision,
      revisionId: state.current.revId,
      pkgVersionId: readback.id,
      previousPublished,
      diff: plan.diff,
      deduped: false,
    };
  });
}

export function plasmicPublishTools(ctx: PlasmicCtx): ToolDef[] {
  return [
    {
      name: "plasmic_get_published_revision",
      annotations: { readOnlyHint: true },
      description:
        "Read the latest published revision of a project/branch (version, revision id/number) and diff it against the current revision, attributed per component and per site entry. Read-only; bounded paginated site diff (default/max 100 entries per page); no publish.",
      schema: {
        projectId: z.string(),
        branchId: z.string().optional().describe("Design branch id; omit for main"),
        offset: z.number().int().min(0).optional().describe("Zero-based site-change offset"),
        limit: z.number().int().min(1).max(MAX_SITE_LIMIT).optional().describe(`Site changes per page (default ${DEFAULT_SITE_LIMIT}, max ${MAX_SITE_LIMIT})`),
        expectedRevision: z.number().int().optional().describe("Pinned current revision number; errors on drift"),
        expectedRevisionId: z.string().optional().describe("Pinned current revision id; errors on drift"),
      },
      handler: async (a) =>
        readPublishedRevision(ctx.client, a.projectId as string, a.branchId as string | undefined, {
          offset: a.offset as number | undefined,
          limit: a.limit as number | undefined,
          expectedRevision: a.expectedRevision as number | undefined,
          expectedRevisionId: a.expectedRevisionId as string | undefined,
        }),
    },
    {
      name: "plasmic_publish_project",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      description:
        "Publish the current main revision, pinned by revision number, only when the entire diff against the published revision is inside expectedComponents and every changed site-level entry is listed in expectedSiteEntries. Requires confirm:true; refuses unrelated changes or an unprovable baseline; a retry after success returns already-published without a second publish; reads back the published revision.",
      schema: {
        projectId: z.string(),
        expectedComponents: z
          .array(z.string().min(1))
          .min(1)
          .describe("Exact component/page names allowed to differ from the published revision"),
        expectedSiteEntries: z
          .array(z.string().min(1))
          .optional()
          .describe(
            "Exact site-level entry iids allowed to differ from the published revision; absent/empty or any unlisted site-level change is refused",
          ),
        confirm: z.boolean().describe("Must be true for a live publish"),
        description: z.string().max(500).optional(),
        tags: z.array(z.string().max(50)).max(10).optional(),
        dryRun: z.boolean().optional().describe("true = diff and guard only, no publish"),
      },
      handler: async (a) =>
        publishProjectRevision(ctx, {
          projectId: a.projectId as string,
          expectedComponents: a.expectedComponents as string[],
          expectedSiteEntries: a.expectedSiteEntries as string[] | undefined,
          confirm: a.confirm as boolean | undefined,
          description: a.description as string | undefined,
          tags: a.tags as string[] | undefined,
          dryRun: a.dryRun as boolean | undefined,
        }),
    },
  ];
}
