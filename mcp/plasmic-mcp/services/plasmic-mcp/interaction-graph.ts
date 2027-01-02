/**
 * ZARI-1014: typed native Plasmic click interaction graph planning.
 *
 * The installed WAB model stores one connected interaction graph:
 *   VariantSetting.attrs.onClick -> EventHandler
 *   EventHandler.interactions -> Interaction
 *   Interaction.parent -> EventHandler
 *   Interaction.args[NameArg(customFunction)].expr -> FunctionExpr -> CustomCode
 *
 * Every entry is returned as one map patch so the existing UI composition
 * operation can save the complete graph in one native WAB revision. No
 * arbitrary code, external URL or secret is accepted: only the fixed
 * product-contact-action template for the approved same-origin Product action.
 */
import { z } from "zod";

type Entry = Record<string, unknown>;
type EntryMap = Record<string, Entry>;
type Ref = { __ref: string };

export const PRODUCT_CONTACT_ACTION_PATH = "/api/integrations/mautic/contact-action";
export const PRODUCT_CONTACT_ACTION_TEMPLATE = "product-contact-action";

export interface ProductContactActionPayload {
  tags?: string[];
  points?: number;
}

export interface UiInteraction extends ProductContactActionPayload {
  event: "onClick";
  actionName: "customFunction";
  template: typeof PRODUCT_CONTACT_ACTION_TEMPLATE;
}

export interface UiInteractionBinding extends UiInteraction {
  elementId: string;
}

const interactionShape = {
  event: z.literal("onClick"),
  actionName: z.literal("customFunction"),
  template: z.literal(PRODUCT_CONTACT_ACTION_TEMPLATE),
  tags: z.array(z.string()).min(1).max(20).optional(),
  points: z.number().int().min(1).max(1000).optional(),
};

export const interactionSchema = z.object(interactionShape).strict();
export const interactionBindingSchema = z.object({
  elementId: z.string().min(1),
  ...interactionShape,
}).strict();

function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 31 || code === 127) return true;
  }
  return false;
}

/**
 * Validate the only exposed typed action. Rejects raw code, extra fields,
 * other action names, external URLs and malformed tag or point values before
 * any WAB mutation is planned.
 */
export function validateInteractionPayload(
  interaction: unknown,
  opts: { allowElementId?: boolean } = {},
): ProductContactActionPayload {
  if (!isObject(interaction)) throw new Error("INTERACTION_INVALID: expected an object");
  const allowed = new Set(["event", "actionName", "template", "tags", "points"]);
  if (opts.allowElementId) allowed.add("elementId");
  for (const key of Object.keys(interaction)) {
    if (!allowed.has(key)) throw new Error("INTERACTION_FIELD_UNSUPPORTED: " + key);
  }
  if (interaction.event !== "onClick") throw new Error("INTERACTION_EVENT_UNSUPPORTED: only onClick is supported");
  if (interaction.actionName !== "customFunction") {
    throw new Error("INTERACTION_ACTION_UNSUPPORTED: only the native customFunction action is supported");
  }
  if (interaction.template !== PRODUCT_CONTACT_ACTION_TEMPLATE) {
    throw new Error("INTERACTION_TEMPLATE_UNSUPPORTED: only product-contact-action is supported");
  }
  const hasTags = interaction.tags !== undefined;
  const hasPoints = interaction.points !== undefined;
  if (!hasTags && !hasPoints) throw new Error("INTERACTION_PAYLOAD_REQUIRED: pass tags or points");
  let tags: string[] | undefined;
  if (hasTags) {
    if (!Array.isArray(interaction.tags) || interaction.tags.length < 1 || interaction.tags.length> 20) {
      throw new Error("INTERACTION_TAGS_INVALID: tags must contain 1 to 20 names");
    }
    const seen = new Set<string>();
    for (const tag of interaction.tags) {
      if (typeof tag !== "string" || tag.length < 1 || tag.length> 100 || hasControlChars(tag)) {
        throw new Error("INTERACTION_TAG_INVALID: each tag must be 1 to 100 characters without control characters");
      }
      const normalized = tag.toLowerCase();
      if (seen.has(normalized)) throw new Error("INTERACTION_TAG_DUPLICATE: tags must be unique case-insensitively");
      seen.add(normalized);
    }
    tags = interaction.tags as string[];
  }
  let points: number | undefined;
  if (hasPoints) {
    if (typeof interaction.points !== "number" || !Number.isInteger(interaction.points) || interaction.points < 1 || interaction.points> 1000) {
      throw new Error("INTERACTION_POINTS_INVALID: points must be an integer from 1 to 1000");
    }
    points = interaction.points;
  }
  return {
    ...(tags ? { tags } : {}),
    ...(points !== undefined ? { points } : {}),
  };
}

/** Fixed validated template for the approved same-origin Product action. */
export function buildProductContactActionCode(payload: ProductContactActionPayload): string {
  const body = JSON.stringify(payload);
  return [
    `async function () {`,
    `  var accessToken = null;`,
    `  try {`,
    `    for (var i = 0; i < localStorage.length; i += 1) {`,
    `      var key = localStorage.key(i);`,
    `      if (!key || !key.startsWith("sb-") || !key.endsWith("-auth-token")) continue;`,
    `      var raw = JSON.parse(localStorage.getItem(key) || "null");`,
    `      var token = raw && (raw.access_token || (raw.currentSession && raw.currentSession.access_token));`,
    `      if (typeof token === "string" && token) { accessToken = token; break; }`,
    `    }`,
    `  } catch (error) {}`,
    `  if (!accessToken) throw new Error("PRODUCT_ACTION_AUTH_REQUIRED");`,
    `  var response = await fetch("${PRODUCT_CONTACT_ACTION_PATH}", {`,
    `    method: "POST",`,
    `    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + accessToken },`,
    `    body: JSON.stringify(${body})`,
    `  });`,
    `  if (!response.ok) throw new Error("PRODUCT_ACTION_FAILED_" + response.status);`,
    `  return response.json();`,
    `}`,
  ].join(String.fromCharCode(10));
}

export function buildClickInteractionPatch(
  interaction: UiInteraction | UiInteractionBinding,
  newId: () => string,
  opts: { allowElementId?: boolean } = {},
): { patch: EntryMap; created: string[]; eventHandlerRef: Ref; interactionId: string } {
  const payload = validateInteractionPayload(interaction, opts);
  const eventHandlerId = newId();
  const interactionId = newId();
  const functionExprId = newId();
  const customCodeId = newId();
  const patch: EntryMap = {};
  patch[customCodeId] = {
    __type: "CustomCode",
    code: buildProductContactActionCode(payload),
    fallback: null,
  };
  patch[functionExprId] = {
    __type: "FunctionExpr",
    uuid: newId(),
    params: [],
    body: { __ref: customCodeId },
  };
  patch[interactionId] = {
    __type: "Interaction",
    uuid: newId(),
    interactionName: "onClick",
    actionName: "customFunction",
    condExpr: null,
    conditionalMode: "always",
    args: [{ name: "customFunction", expr: { __ref: functionExprId } }],
    parent: { __ref: eventHandlerId },
  };
  patch[eventHandlerId] = {
    __type: "EventHandler",
    uuid: newId(),
    interactions: [{ __ref: interactionId }],
  };
  return {
    patch,
    created: [customCodeId, functionExprId, interactionId, eventHandlerId],
    eventHandlerRef: { __ref: eventHandlerId },
    interactionId,
  };
}

/** Fail closed when any patch reference cannot resolve in the existing map or patch. */
export function assertPatchRefsResolve(map: EntryMap, patch: EntryMap): void {
  const known = new Set([...Object.keys(map), ...Object.keys(patch)]);
  const dangling = new Set<string>();
  const walk = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(walk);
      return;
    }
    if (!isObject(value)) return;
    const target = value.__ref;
    if (typeof target === "string") {
      if (!known.has(target)) dangling.add(target);
      return;
    }
    Object.values(value).forEach(walk);
  };
  Object.values(patch).forEach(walk);
  if (dangling.size> 0) throw new Error("DANGLING_REFS after plan: " + [...dangling].join(", "));
}
