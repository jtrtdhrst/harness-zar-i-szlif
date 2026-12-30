/** Guarded Plasmic design-branch and published-version lifecycle operations.
 * WAB merge itself creates package versions; a merge into main publishes as part of its transaction.
 */
import { idempotent } from "@design-stack/contracts/idempotency";
import { withProjectLock } from "@design-stack/contracts/locks";
import { auditLog } from "@design-stack/contracts/audit";
import { requireWritableStateDir } from "@design-stack/contracts/state";
import { sha256 } from "@design-stack/contracts/sync";
import type { ProjectVersionMeta } from "@design-stack/plasmic-client";
import type { ToolDef } from "@design-stack/mcp-server";
import { dirname } from "node:path";
import { z } from "zod";
import { stableStringify } from "./publish-tools.ts";
import type { PlasmicCtx } from "./tools.ts";

const A_READ = { readOnlyHint: true } as const;
const A_DESTRUCTIVE = { readOnlyHint: false, destructiveHint: true, idempotentHint: true } as const;
const VERSION_DEFAULT_LIMIT = 50;
const VERSION_MAX_LIMIT = 100;

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function branchForWab(branchId?: string): string | undefined {
  return branchId === "main" ? undefined : branchId;
}

async function assertBranchInProject(ctx: PlasmicCtx, projectId: string, branchId: string): Promise<void> {
  if (branchId === "main") return;
  const { branches } = await ctx.client.listBranches(projectId);
  if (!branches.some((branch) => branch.id === branchId)) {
    throw new Error("BRANCH_NOT_FOUND: " + branchId);
  }
}

function assertProjectOrBranchId(value: string, label: string): void {
  if (!value || value.trim() !== value || value.includes("@")) {
    throw new Error("INVALID_" + label + "_ID");
  }
}

async function auditedWrite<T>(
  ctx: PlasmicCtx,
  tool: string,
  projectId: string,
  target: string,
  before: string,
  fn: () => Promise<T>,
): Promise<T> {
  await requireWritableStateDir(ctx.stateDir + "/locks", tool + " project lock");
  await requireWritableStateDir(dirname(ctx.auditFile), tool + " audit log");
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

async function idempotentWrite<T extends Record<string, unknown>>(
  ctx: PlasmicCtx,
  tool: string,
  projectId: string,
  target: string,
  key: string,
  input: unknown,
  fn: () => Promise<T>,
): Promise<T & { deduped: boolean }> {
  const payloadDigest = sha256(stableStringify(input));
  const cached = await idempotent(ctx.stateDir + "/idempotency", "live:" + key, async () => ({
    payloadDigest,
    value: await auditedWrite(ctx, tool, projectId, target, stableStringify(input), fn),
  }));
  if (cached.result.payloadDigest !== payloadDigest) {
    throw new Error("IDEMPOTENCY_CONFLICT: same idempotencyKey with different inputs");
  }
  return { ...cached.result.value, deduped: cached.deduped };
}

function findVersion(versions: ProjectVersionMeta[], version: string): ProjectVersionMeta {
  const matches = versions.filter((item) => item.version === version);
  if (matches.length === 0) throw new Error("VERSION_NOT_FOUND: " + version);
  if (matches.length > 1) throw new Error("VERSION_AMBIGUOUS: " + version);
  if (!matches[0]?.revisionId) throw new Error("VERSION_REVISION_UNMAPPED: " + version);
  return matches[0];
}

async function projectVersions(ctx: PlasmicCtx, projectId: string, branchId?: string) {
  const pkg = await ctx.client.getProjectPkg(projectId);
  if (!pkg) return { pkgId: "", versions: [] as ProjectVersionMeta[] };
  return {
    pkgId: pkg.id,
    versions: await ctx.client.listPkgVersions(pkg.id, branchForWab(branchId)),
  };
}

export function plasmicBranchLifecycleTools(ctx: PlasmicCtx): ToolDef[] {
  const c = ctx.client;
  return [
    {
      name: "plasmic_list_versions",
      annotations: A_READ,
      description: "List bounded published Plasmic package-version metadata for main or one design branch. No bundle download or mutation.",
      schema: {
        projectId: z.string().min(1),
        branchId: z.string().min(1).optional().describe("Design branch id; omit or use main for the main branch"),
        offset: z.number().int().min(0).optional(),
        limit: z.number().int().min(1).max(VERSION_MAX_LIMIT).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = (a.branchId as string | undefined) ?? "main";
        assertProjectOrBranchId(projectId, "PROJECT");
        assertProjectOrBranchId(branchId, "BRANCH");
        await assertBranchInProject(ctx, projectId, branchId);
        await assertBranchInProject(ctx, projectId, branchId);
        const offset = (a.offset as number | undefined) ?? 0;
        const limit = (a.limit as number | undefined) ?? VERSION_DEFAULT_LIMIT;
        const { versions } = await projectVersions(ctx, projectId, branchId);
        const sorted = versions.slice().sort((left, right) =>
          String(right.createdAt).localeCompare(String(left.createdAt)));
        const page = sorted.slice(offset, offset + limit);
        return {
          projectId, branchId, total: sorted.length, offset, limit, versions: page,
          hasMore: offset + page.length < sorted.length,
          nextOffset: offset + page.length < sorted.length ? offset + page.length : null,
        };
      },
    },
    {
      name: "plasmic_delete_branch",
      annotations: A_DESTRUCTIVE,
      description: "Delete one existing non-main Plasmic design branch. dryRun defaults true; a live delete requires confirm:true and an idempotencyKey, then verifies the branch is gone. Not a GitHub branch operation.",
      schema: {
        projectId: z.string().min(1), branchId: z.string().min(1),
        confirm: z.boolean().optional().describe("Must be true for a live delete"),
        dryRun: z.boolean().optional().describe("Defaults to true"),
        idempotencyKey: z.string().min(1).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const branchId = a.branchId as string;
        assertProjectOrBranchId(projectId, "PROJECT");
        assertProjectOrBranchId(branchId, "BRANCH");
        await assertBranchInProject(ctx, projectId, branchId);
        if (branchId === "main") throw new Error("INVALID_BRANCH_DELETE_TARGET");
        const branch = (await c.listBranches(projectId)).branches.find((item) => item.id === branchId);
        if (!branch) return { status: "already-deleted", projectId, branchId };
        if (a.dryRun !== false) return { dryRun: true, projectId, branchId, branch };
        if (a.confirm !== true) throw new Error("BRANCH_DELETE_CONFIRMATION_REQUIRED");
        const idempotencyKey = a.idempotencyKey as string | undefined;
        if (!idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        return idempotentWrite(ctx, "plasmic_delete_branch", projectId, branchId,
          "delete_branch:" + projectId + ":" + idempotencyKey, { projectId, branchId }, async () => {
            await c.deleteBranch(projectId, branchId);
            if ((await c.listBranches(projectId)).branches.some((item) => item.id === branchId)) {
              throw new Error("BRANCH_DELETE_UNVERIFIED: inspect WAB before retrying: " + branchId);
            }
            return { status: "deleted", projectId, branchId };
          });
      },
    },
    {
      name: "plasmic_merge_branch",
      annotations: A_DESTRUCTIVE,
      description: "Merge a reviewed Plasmic design branch. dryRun defaults true and uses WAB pretend=true. Live calls require confirm:true, idempotencyKey, and exact expected source/target revision numbers. WAB merge creates package versions; a merge into main publishes as part of that transaction. Conflicts and uncommitted destination changes are refused. GitHub PR merge is separate.",
      schema: {
        projectId: z.string().min(1),
        fromBranchId: z.string().min(1).describe("Existing source design branch id; main is not accepted as source"),
        toBranchId: z.string().min(1).describe("Target design branch id, or main"),
        expectedSourceRevision: z.number().int().min(1),
        expectedTargetRevision: z.number().int().min(1),
        confirm: z.boolean().optional().describe("Must be true for live merge; obtain independent review first"),
        dryRun: z.boolean().optional().describe("Defaults to true"),
        idempotencyKey: z.string().min(1).optional(),
        description: z.string().max(500).optional(),
        tags: z.array(z.string().max(50)).max(10).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const fromBranchId = a.fromBranchId as string;
        const toBranchId = a.toBranchId as string;
        assertProjectOrBranchId(projectId, "PROJECT");
        assertProjectOrBranchId(fromBranchId, "BRANCH");
        assertProjectOrBranchId(toBranchId, "BRANCH");
        if (fromBranchId === "main" || fromBranchId === toBranchId) throw new Error("INVALID_MERGE_BRANCHES");
        const branches = (await c.listBranches(projectId)).branches;
        if (!branches.some((item) => item.id === fromBranchId)) throw new Error("SOURCE_BRANCH_NOT_FOUND: " + fromBranchId);
        if (toBranchId !== "main" && !branches.some((item) => item.id === toBranchId)) {
          throw new Error("TARGET_BRANCH_NOT_FOUND: " + toBranchId);
        }
        const preview = await c.previewMerge(projectId, fromBranchId, toBranchId);
        if (a.dryRun !== false) return { dryRun: true, projectId, fromBranchId, toBranchId, preview };
        if (a.confirm !== true) throw new Error("MERGE_CONFIRMATION_REQUIRED");
        const idempotencyKey = a.idempotencyKey as string | undefined;
        if (!idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const expectedSourceRevision = a.expectedSourceRevision as number;
        const expectedTargetRevision = a.expectedTargetRevision as number;
        const description = (a.description as string | undefined) ??
          "Reviewed MCP merge " + fromBranchId + " -> " + toBranchId;
        const tags = (a.tags as string[] | undefined) ?? [];
        const input = { projectId, fromBranchId, toBranchId, expectedSourceRevision, expectedTargetRevision, description, tags };
        return idempotentWrite(ctx, "plasmic_merge_branch", projectId, fromBranchId + " -> " + toBranchId,
          "merge_branch:" + projectId + ":" + idempotencyKey, input, async () => {
            const sourceNow = await c.getProjectRev(projectId, branchForWab(fromBranchId));
            const targetNow = await c.getProjectRev(projectId, branchForWab(toBranchId));
            if (sourceNow.revision !== expectedSourceRevision) {
              throw new Error("MERGE_SOURCE_REVISION_DRIFT: expected " + expectedSourceRevision + ", got " + sourceNow.revision);
            }
            if (targetNow.revision !== expectedTargetRevision) {
              throw new Error("MERGE_TARGET_REVISION_DRIFT: expected " + expectedTargetRevision + ", got " + targetNow.revision);
            }
            const latestPreview = await c.previewMerge(projectId, fromBranchId, toBranchId);
            if (!isRecord(latestPreview) || latestPreview.status !== "can be merged" ||
            latestPreview.fromHasOutstandingChanges !== false ||
            latestPreview.toHasOutstandingChanges !== false) {
              throw new Error("MERGE_PREVIEW_REFUSED: " +
                (isRecord(latestPreview) ? String(latestPreview.status) : "invalid WAB response"));
            }
            const merged = await c.mergeBranch(projectId, fromBranchId, toBranchId, {
              expectedSourceRevision, expectedTargetRevision, description, tags,
            });
            if (!isRecord(merged) || merged.status !== "resolution accepted") {
              throw new Error("MERGE_NOT_COMMITTED: " +
                (isRecord(merged) ? String(merged.status) : "invalid WAB response") + "; inspect WAB before retrying");
            }
            const after = await c.getProjectRev(projectId, branchForWab(toBranchId));
            if (after.revision !== targetNow.revision + 1) {
              throw new Error("MERGE_READBACK_UNVERIFIED: target revision did not advance; inspect WAB before retrying");
            }
            const published = await c.getLatestPublishedVersion(projectId, branchForWab(toBranchId));
            if (!published || published.revisionId !== after.revId) {
              throw new Error("MERGE_PUBLISH_READBACK_UNVERIFIED: latest package version does not match merged revision; inspect WAB before retrying");
            }
            return {
              status: "merged-and-published", projectId, fromBranchId, toBranchId,
              sourceRevision: sourceNow.revision, previousTargetRevision: targetNow.revision,
              revision: after.revision, revisionId: after.revId,
              version: published.version, pkgVersionId: published.id,
            };
          });
      },
    },
    {
      name: "plasmic_restore_version",
      annotations: A_DESTRUCTIVE,
      description: "Restore one exact published version into a new current main/design-branch revision using WAB's native revert-to-version route. This is a draft restore and does not publish the restored revision. dryRun defaults true; live calls require confirm:true, expectedCurrentRevision and idempotencyKey, then verify the restored bundle.",
      schema: {
        projectId: z.string().min(1), version: z.string().min(1).describe("Exact version from plasmic_list_versions"),
        branchId: z.string().min(1).optional().describe("Design branch id; omit or use main for the main branch"),
        expectedCurrentRevision: z.number().int().min(1).optional(),
        confirm: z.boolean().optional().describe("Must be true for live restore"),
        dryRun: z.boolean().optional().describe("Defaults to true"),
        idempotencyKey: z.string().min(1).optional(),
      },
      handler: async (a) => {
        const projectId = a.projectId as string;
        const version = a.version as string;
        const branchId = (a.branchId as string | undefined) ?? "main";
        const targetBranch = branchForWab(branchId);
        assertProjectOrBranchId(projectId, "PROJECT");
        assertProjectOrBranchId(branchId, "BRANCH");
        await assertBranchInProject(ctx, projectId, branchId);
        await assertBranchInProject(ctx, projectId, branchId);
        const current = await c.getProjectRev(projectId, targetBranch);
        const { pkgId, versions } = await projectVersions(ctx, projectId, branchId);
        if (!pkgId) throw new Error("PROJECT_PACKAGE_NOT_FOUND");
        const target = findVersion(versions, version);
        if (a.dryRun !== false) {
          return { dryRun: true, projectId, branchId, version, targetRevisionId: target.revisionId,
            currentRevision: current.revision, currentRevisionId: current.revId };
        }
        if (a.confirm !== true) throw new Error("RESTORE_CONFIRMATION_REQUIRED");
        const expectedCurrentRevision = a.expectedCurrentRevision as number | undefined;
        if (expectedCurrentRevision === undefined) throw new Error("EXPECTED_CURRENT_REVISION_REQUIRED");
        if (current.revision !== expectedCurrentRevision) {
          throw new Error("RESTORE_REVISION_DRIFT: expected " + expectedCurrentRevision + ", got " + current.revision);
        }
        const idempotencyKey = a.idempotencyKey as string | undefined;
        if (!idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const input = { projectId, branchId, version, expectedCurrentRevision };
        return idempotentWrite(ctx, "plasmic_restore_version", projectId, branchId + ":" + version,
          "restore_version:" + projectId + ":" + idempotencyKey, input, async () => {
            const before = await c.getProjectRev(projectId, targetBranch);
            if (before.revision !== expectedCurrentRevision) {
              throw new Error("RESTORE_REVISION_DRIFT: expected " + expectedCurrentRevision + ", got " + before.revision);
            }
            const currentPackage = await c.getProjectPkg(projectId);
            if (!currentPackage || currentPackage.id !== pkgId) throw new Error("RESTORE_PACKAGE_CHANGED");
            const latestVersions = await c.listPkgVersions(pkgId, targetBranch);
            const pinnedTarget = findVersion(latestVersions, version);
            if (pinnedTarget.revisionId !== target.revisionId) throw new Error("RESTORE_VERSION_CHANGED");
            await c.restoreVersion(projectId, pkgId, version, targetBranch);
            const after = await c.getProjectRev(projectId, targetBranch);
            if (after.revision !== before.revision + 1) {
              throw new Error("RESTORE_READBACK_UNVERIFIED: revision did not advance exactly once; inspect WAB before retrying");
            }
            const targetRevision = await c.getProjectRevisionById(projectId, pinnedTarget.revisionId!);
            if (stableStringify(after.bundle.map) !== stableStringify(targetRevision.bundle.map)) {
              throw new Error("RESTORE_READBACK_UNVERIFIED: restored bundle differs from pinned version; inspect WAB before retrying");
            }
            return { status: "restored-to-draft", projectId, branchId, version,
              targetRevisionId: pinnedTarget.revisionId, previousRevision: before.revision,
              revision: after.revision, revisionId: after.revId };
          });
      },
    },
  ];
}
