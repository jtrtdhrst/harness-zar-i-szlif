/**
 * Native, bounded Plasmic UI composition. Not HTML import or codegen.
 * Dry runs are the default. All live writes use WAB revisioned mutate()
 * and are audited + project-serialized by the existing adapter.
 */
import { randomBytes } from "node:crypto";
import { z } from "zod";
import { idempotent } from "@design-stack/contracts/idempotency";
import { sha256 } from "@design-stack/contracts/sync";
import type { ToolDef } from "@design-stack/mcp-server";
import type { BundleDoc } from "@design-stack/plasmic-client";
import { writeOp, type PlasmicCtx } from "./tools.ts";
import { assertPageAncestry } from "./page-ancestry.ts";
import {
  assertPatchRefsResolve,
  buildClickInteractionPatch,
  interactionBindingSchema,
  interactionSchema,
  type UiInteraction,
  type UiInteractionBinding,
} from "./interaction-graph.ts";

type Entry = Record<string, unknown>;
type EntryMap = Record<string, Entry>;
type Ref = { __ref: string };
interface UiNode {
  tag: string;
  name?: string;
  text?: string;
  styles?: Record<string, string>;
  children?: UiNode[];
  interaction?: UiInteraction;
}
const TAGS = [
  "div", "main", "section", "article", "header", "footer", "nav", "aside",
  "h1", "h2", "h3", "h4", "p", "span", "strong", "em", "small", "ul", "ol", "li",
] as const;
const nodeSchema: z.ZodTypeAny = z.lazy(() => z.object({
  tag: z.enum(TAGS),
  name: z.string().min(1).max(80).optional(),
  text: z.string().max(5000).optional(),
  styles: z.record(z.string(), z.string()).optional(),
  children: z.array(nodeSchema).max(20).optional(),
  interaction: interactionSchema.optional(),
}).strict());
const stylesSchema = z.record(z.string(), z.string());
const id = () => "mcp" + randomBytes(10).toString("base64url");
const ref = (iid: string): Ref => ({ __ref: iid });
const refId = (value: unknown): string | undefined =>
  value && typeof value === "object" && typeof (value as Ref).__ref === "string"
    ? (value as Ref).__ref : undefined;
const get = (map: EntryMap, iid: string | undefined): Entry | undefined =>
  iid ? map[iid] : undefined;
const styleKey = /^[a-z][a-z0-9-]{0,48}$/;
const forbiddenCss = /(?:expression\s*\(|@import|url\s*\(\s*["\x27]?\s*(?:data|javascript):|[{};])/i;
export function validateUiStyles(styles: Record<string, string>): void {
  if (Object.keys(styles).length > 48) throw new Error("STYLE_LIMIT: max 48 properties per node");
  for (const [key, value] of Object.entries(styles)) {
    if (!styleKey.test(key) || key.startsWith("--") || value.length > 320 || forbiddenCss.test(value)) {
      throw new Error("INVALID_STYLE: use plain CSS declarations without embedded code");
    }
  }
}
function countNodes(nodes: UiNode[], depth = 1): number {
  if (depth > 7) throw new Error("TREE_DEPTH_LIMIT: max 7");
  let count = 0;
  for (const node of nodes) {
    validateUiStyles(node.styles ?? {});
    if (node.text !== undefined && (node.children?.length ?? 0) > 0) {
      throw new Error("TEXT_WITH_CHILDREN: choose one representation");
    }
    count += 1 + countNodes(node.children ?? [], depth + 1);
    if (count > 60) throw new Error("TREE_NODE_LIMIT: max 60 nodes per operation");
  }
  return count;
}
function baseVariants(map: EntryMap, parent: Entry): Ref[] {
  const settings = get(map, refId((parent.vsettings as unknown[] | undefined)?.[0]));
  const variants = settings?.variants;
  if (!Array.isArray(variants) || !variants.length || !variants.every(v => !!get(map, refId(v)))) {
    throw new Error("BASE_VARIANT_UNAVAILABLE: parent must have a valid base VariantSetting");
  }
  return structuredClone(variants) as Ref[];
}
export function planNativeTree(
  map: EntryMap,
  parentIid: string | undefined,
  nodes: UiNode[],
  pageId?: string,
  bindings?: UiInteractionBinding[],
): { patch: EntryMap; created: string[]; interactionCount: number } {
  const patch: EntryMap = {};
  const created: string[] = [];
  const bindingList = bindings ?? [];
  let interactionCount = 0;
  const total = countNodes(nodes);
  if (!total && bindingList.length === 0) throw new Error("EMPTY_TREE");
  if (total > 0) {
    if (!parentIid) throw new Error("PARENT_REQUIRED: parentElementId is required when appending nodes");
    const parent = map[parentIid];
    if (!parent || parent.__type !== "TplTag") {
      throw new Error("PARENT_NOT_TPLTAG: use the iid of an existing native TplTag");
    }
    assertPageAncestry(map, parentIid, pageId ? { pageId } : undefined);
    const childRefs = parent.children;
    if (!Array.isArray(childRefs)) throw new Error("PARENT_CHILDREN_INVALID");
    const variants = baseVariants(map, parent);
    const build = (node: UiNode, parentId: string): string => {
      const tagId = id(), variantId = id(), rulesId = id();
      created.push(tagId);
      const children = (node.children ?? []).map(child => ref(build(child, tagId)));
      const textId = node.text !== undefined ? id() : undefined;
      const attrs: Record<string, unknown> = {};
      if (node.interaction) {
        const graph = buildClickInteractionPatch(node.interaction, id);
        Object.assign(patch, graph.patch);
        created.push(...graph.created);
        interactionCount += 1;
        attrs[node.interaction.event] = graph.eventHandlerRef;
      }
      patch[tagId] = {
        __type: "TplTag", tag: node.tag, name: node.name ?? null,
        children, type: textId ? "text" : "other", codeGenType: null,
        columnsSetting: null, uuid: id(), parent: ref(parentId),
        locked: null, vsettings: [ref(variantId)],
      };
      patch[rulesId] = {
        __type: "RuleSet", values: { ...(node.styles ?? {}) },
        mixins: [], animations: null,
      };
      patch[variantId] = {
        __type: "VariantSetting", variants: structuredClone(variants), args: [],
        attrs, rs: ref(rulesId), dataCond: null, dataRep: null,
        text: textId ? ref(textId) : null, columnsConfig: null,
      };
      if (textId !== undefined) {
        patch[textId] = { __type: "RawText", text: node.text ?? "", markers: [] };
      }
      return tagId;
    };
    const roots = nodes.map(node => ref(build(node, parentIid)));
    patch[parentIid] = { ...parent, children: [...childRefs, ...roots] };
  }
  const seenTargets = new Set<string>();
  for (const binding of bindingList) {
    const targetId = binding.elementId;
    if (typeof targetId !== "string" || !targetId.trim()) throw new Error("INTERACTION_TARGET_INVALID");
    if (seenTargets.has(targetId)) throw new Error("DUPLICATE_INTERACTION_TARGET " + targetId);
    seenTargets.add(targetId);
    const target = map[targetId];
    if (!target) throw new Error("INTERACTION_TARGET_NOT_FOUND " + targetId);
    if (target.__type !== "TplTag") throw new Error("INTERACTION_TARGET_NOT_TPLTAG " + targetId);
    assertPageAncestry(map, targetId, pageId ? { pageId } : undefined);
    const vsRefs = target.vsettings;
    if (!Array.isArray(vsRefs) || vsRefs.length === 0) {
      throw new Error("INTERACTION_TARGET_VARIANT_MISSING " + targetId);
    }
    const vsId = refId(vsRefs[0]);
    const vs = vsId ? map[vsId] : undefined;
    if (!vsId || !vs || vs.__type !== "VariantSetting") {
      throw new Error("INTERACTION_TARGET_VARIANT_MISSING " + targetId);
    }
    const sharedOwners = Object.entries(map).filter(([iid, entry]) =>
      iid !== targetId && (entry.__type === "TplTag" || entry.__type === "TplComponent") &&
      Array.isArray(entry.vsettings) && entry.vsettings.some((r) => refId(r) === vsId));
    if (sharedOwners.length > 0) throw new Error("SHARED_VARIANT_SETTING " + vsId);
    if (binding.event !== "onClick") throw new Error("INTERACTION_EVENT_UNSUPPORTED: only onClick is supported");
    const attrsRaw = vs.attrs;
    if (attrsRaw !== undefined && attrsRaw !== null && (typeof attrsRaw !== "object" || Array.isArray(attrsRaw))) {
      throw new Error("INTERACTION_TARGET_ATTRS_INVALID " + vsId);
    }
    const attrs = (attrsRaw && typeof attrsRaw === "object" ? attrsRaw : {}) as Record<string, unknown>;
    if (Object.prototype.hasOwnProperty.call(attrs, "onClick")) {
      throw new Error("INTERACTION_ALREADY_BOUND " + targetId);
    }
    const graph = buildClickInteractionPatch(binding, id, { allowElementId: true });
    Object.assign(patch, graph.patch);
    created.push(...graph.created);
    interactionCount += 1;
    patch[vsId] = { ...vs, attrs: { ...attrs, onClick: graph.eventHandlerRef } };
  }
  assertPatchRefsResolve(map, patch);
  return { patch, created, interactionCount };
}
function sanitizeOutline(map: EntryMap, rootId: string, depthLimit: number, nodeLimit: number) {
  const seen = new Set<string>();
  let truncated = false;
  const walk = (iid: string, depth: number): unknown => {
    if (depth > depthLimit || seen.size >= nodeLimit || seen.has(iid)) {
      truncated = true;
      return { iid, truncated: true };
    }
    seen.add(iid);
    const entry = get(map, iid);
    if (!entry) return { iid, missing: true };
    if (entry.__type === "TplComponent") {
      return { iid, kind: "component-instance", componentId: refId(entry.component) };
    }
    if (entry.__type !== "TplTag") {
      return { iid, kind: entry.__type ?? "unknown" };
    }
    const vs = get(map, refId((entry.vsettings as unknown[] | undefined)?.[0]));
    const rs = get(map, refId(vs?.rs));
    const raw = get(map, refId(vs?.text));
    const children = (Array.isArray(entry.children) ? entry.children : []).map(refId).filter(Boolean) as string[];
    return {
      iid, kind: "tag", tag: entry.tag, name: entry.name,
      text: raw?.__type === "RawText" ? String(raw.text ?? "").slice(0, 5000) : undefined,
      styles: rs?.__type === "RuleSet" ? rs.values : {},
      children: depth > depthLimit ? [] : children.map(child => walk(child, depth + 1)),
      ...(depth >= depthLimit && children.length ? { moreChildren: children.length } : {}),
    };
  };
  return { tree: walk(rootId, 0), visited: seen.size, truncated };
}
export function plasmicUiTools(ctx: PlasmicCtx): ToolDef[] {
  const c = ctx.client;
  const projectId = z.string().min(1);
  const branchId = z.string().optional();
  const dryRun = z.boolean().optional();
  const key = z.string().min(8).max(120).optional();
  const write = async (
    tool: string, pid: string, target: string, branch: string | undefined,
    payload: unknown, idem: string, preview: boolean,
    perform: () => Promise<{ revision: number; dryRun: boolean; changed: string[]; created?: string[] }>,
  ) => {
    const inputHash = sha256(JSON.stringify({ target, branch: branch ?? null, payload }));
    const op = () => writeOp(ctx, tool, pid, target, JSON.stringify({ tool, target, inputHash }), perform);
    if (preview) return { ...(await op()), deduped: false };
    const cacheKey = ["live", tool, pid, branch ?? "main", idem].join(":");
    const value = await idempotent(ctx.stateDir + "/idempotency", cacheKey,
      async () => ({ inputHash, effect: await op() }));
    if (value.result.inputHash !== inputHash) {
      throw new Error("IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_INPUT");
    }
    return { ...value.result.effect, deduped: value.deduped };
  };
  return [
    {
      name: "plasmic_read_ui_outline",
      description: "Read one editable page/component as a bounded native TplTag tree with text and styles; no raw project secrets.",
      annotations: { readOnlyHint: true },
      schema: {
        projectId, componentId: z.string().min(1), branchId,
        depth: z.number().int().min(1).max(7).optional(),
        maxNodes: z.number().int().min(1).max(120).optional(),
      },
      handler: async a => {
        const rev = await c.getProjectRev(a.projectId as string, a.branchId as string | undefined);
        const map = rev.bundle.map as EntryMap;
        const entry = map[a.componentId as string];
        if (entry?.__type !== "Component") throw new Error("COMPONENT_NOT_FOUND");
        const root = refId(entry.tplTree);
        if (!root) throw new Error("COMPONENT_ROOT_NOT_FOUND");
        return {
          revision: rev.revision, componentId: a.componentId,
          ...sanitizeOutline(map, root, (a.depth as number | undefined) ?? 5,
            (a.maxNodes as number | undefined) ?? 90),
        };
      },
    },
    {
      name: "plasmic_append_ui_tree",
      description: "Append a semantically structured, editable native UI tree and/or bind typed native onClick interactions to existing TplTag elements, in one revisioned WAB mutation. Defaults to dryRun; no arbitrary HTML, JS, external URL or credential. Product contact action uses only the fixed validated same-origin template.",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      schema: {
        projectId, branchId, parentElementId: z.string().min(1).optional(),
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, parent and targets must belong to this Page"),
        nodes: z.array(nodeSchema).max(20),
        interactions: z.array(interactionBindingSchema).max(20).optional(),
        dryRun, idempotencyKey: key,
      },
      handler: async a => {
        const nodes = a.nodes as UiNode[];
        const bindings = (a.interactions as UiInteractionBinding[] | undefined) ?? [];
        countNodes(nodes);
        if (nodes.length === 0 && bindings.length === 0) throw new Error("EMPTY_TREE");
        if (nodes.length > 0 && !a.parentElementId) {
          throw new Error("PARENT_REQUIRED: parentElementId is required when appending nodes");
        }
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        const target = (a.parentElementId as string | undefined) ?? ("interactions:" + bindings.map((b) => b.elementId).join(","));
        return write("plasmic_append_ui_tree", a.projectId as string,
          target, a.branchId as string | undefined,
          { parentElementId: a.parentElementId ?? null, pageId: a.pageId ?? null, nodes, interactions: bindings },
          a.idempotencyKey as string, preview, async () => {
            let created: string[] = [];
            let interactionCount = 0;
            const result = await c.mutate(a.projectId as string,
              a.branchId as string | undefined,
              (bundle: BundleDoc) => {
                const plan = planNativeTree(bundle.map as EntryMap,
                  a.parentElementId as string | undefined, nodes,
                  a.pageId as string | undefined, bindings);
                created = plan.created;
                interactionCount = plan.interactionCount;
                return { map: plan.patch };
              }, { dryRun: preview, saveMode: "full" });
            return { ...result, created, nodeCount: nodes.length, interactionCount };
          });
      },
    },
    {
      name: "plasmic_batch_set_styles",
      description: "Update CSS RuleSet values of several native Plasmic nodes together, in a single revision; rejects shared styles and unsafe CSS. Defaults to dryRun.",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      schema: {
        projectId, branchId, dryRun, idempotencyKey: key,
        pageId: z.string().min(1).optional().describe("Explicit selected Page component iid; when set, targets must belong to this Page"),
        edits: z.array(z.object({
          elementId: z.string().min(1), styles: stylesSchema,
        }).strict()).min(1).max(25),
      },
      handler: async a => {
        const edits = a.edits as Array<{ elementId: string; styles: Record<string, string> }>;
        if (new Set(edits.map(e => e.elementId)).size !== edits.length) {
          throw new Error("DUPLICATE_ELEMENT_ID");
        }
        for (const e of edits) validateUiStyles(e.styles);
        const preview = a.dryRun !== false;
        if (!preview && !a.idempotencyKey) throw new Error("IDEMPOTENCY_KEY_REQUIRED");
        return write("plasmic_batch_set_styles", a.projectId as string,
          "multi:" + edits.length, a.branchId as string | undefined,
          edits, a.idempotencyKey as string, preview, async () =>
            c.mutate(a.projectId as string, a.branchId as string | undefined,
              (bundle: BundleDoc) => {
                const map = bundle.map as EntryMap, patch: EntryMap = {};
                for (const e of edits) {
                  const tag = get(map, e.elementId);
                  if (tag?.__type !== "TplTag") throw new Error("NOT_TPLTAG " + e.elementId);
                  assertPageAncestry(map, e.elementId, (a.pageId as string | undefined) ? { pageId: a.pageId as string } : undefined);
                  const vs = get(map, refId((tag.vsettings as unknown[] | undefined)?.[0]));
                  const rsId = refId(vs?.rs), rs = get(map, rsId);
                  if (!rs || rs.__type !== "RuleSet" || !rsId) throw new Error("RULESET_NOT_FOUND " + e.elementId);
                  const ownerRefs = Object.values(map).filter(x =>
                    x.__type === "VariantSetting" && refId(x.rs) === rsId).length;
                  if (ownerRefs > 1) throw new Error("SHARED_RULESET " + rsId);
                  if (patch[rsId]) throw new Error("DUPLICATE_RULESET " + rsId);
                  patch[rsId] = { ...rs, values: { ...(rs.values as object ?? {}), ...e.styles } };
                }
                return { map: patch };
              }, { dryRun: preview })
        );
      },
    },
  ];
}
