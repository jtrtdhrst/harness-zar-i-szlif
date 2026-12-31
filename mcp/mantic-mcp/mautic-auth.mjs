export const MAUTIC_READ_ALLOWED_TOOLS = Object.freeze(["get_contact", "search_contacts", "get_instance_identity", "list_segments"]);
export const MAUTIC_EDIT_ALLOWED_TOOLS = Object.freeze(["create_contact", "update_contact", "list_tags", "create_tag", "add_contact_tags", "add_contact_points"]);
export const MAUTIC_READ_ALLOWED_ARGS = Object.freeze({
  get_contact: Object.freeze(["id", "email"]),
  search_contacts: Object.freeze(["search", "limit", "start", "orderBy", "orderByDir", "publishedOnly", "minimal"]),
  get_instance_identity: Object.freeze([]),
  list_segments: Object.freeze(["search", "limit", "start", "publishedOnly"]),
});
export const MAUTIC_EDIT_ALLOWED_ARGS = Object.freeze({
  create_contact: Object.freeze(["email", "firstName", "lastName", "phone", "company", "position"]),
  update_contact: Object.freeze(["id", "email", "firstName", "lastName", "phone", "company", "position"]),
  list_tags: Object.freeze(["search", "limit"]),
  create_tag: Object.freeze(["tag"]),
  add_contact_tags: Object.freeze(["contactId", "tags"]),
  add_contact_points: Object.freeze(["contactId", "points", "eventName", "actionName"]),
});

function startupToken(value) {
  const token = (value || "").trim();
  return token || null;
}

const canonicalToken = (process.env.MAUTIC_MCP_TOKEN || "").trim();
const legacyConfigured = Boolean(process.env.MAUTIC_READ_TOKEN || process.env.MAUTIC_EDIT_TOKEN);
if (!canonicalToken && legacyConfigured) {
  console.error("mantic-bridge refuses to start: MAUTIC_MCP_TOKEN is required; legacy MAUTIC_READ_TOKEN and MAUTIC_EDIT_TOKEN are not accepted");
  process.exit(1);
}
if (canonicalToken) {
  process.env.MAUTIC_READ_TOKEN = canonicalToken;
  process.env.MAUTIC_EDIT_TOKEN = canonicalToken;
} else {
  delete process.env.MAUTIC_READ_TOKEN;
  delete process.env.MAUTIC_EDIT_TOKEN;
}
delete process.env.MAUTIC_MCP_TOKEN;

export function mauticScopedToken(value, otherTokens) {
  const token = startupToken(value);
  if (!token) return null;
  const others = otherTokens.map(startupToken).filter(Boolean);
  const conflicts = others.filter(function (other) { return other === token; });
  if (otherTokens.length === 3 && conflicts.length === 1 && startupToken(otherTokens[2]) === token && startupToken(otherTokens[0]) !== token && startupToken(otherTokens[1]) !== token) return token;
  return conflicts.length === 0 ? token : null;
}

export function hasDuplicateTokens(values) {
  const tokens = values.map(startupToken).filter(Boolean);
  if (values.length === 4) {
    const shared = startupToken(values[2]);
    const edit = startupToken(values[3]);
    if (shared && shared === edit && startupToken(values[0]) !== shared && startupToken(values[1]) !== shared) {
      const rest = [values[0], values[1]].map(startupToken).filter(Boolean);
      return new Set(rest).size !== rest.length;
    }
  }
  return new Set(tokens).size !== tokens.length;
}

export function validateMauticArgs(allowedByTool, toolName, args) {
  if (!Object.prototype.hasOwnProperty.call(allowedByTool, toolName)) return { ok: false, unknown: [] };
  if (args !== undefined && args !== null && (typeof args !== "object" || Array.isArray(args))) return { ok: false, unknown: ["invalid"] };
  const values = args || {};
  const allowed = new Set(allowedByTool[toolName]);
  const unknown = Object.keys(values).filter(function (key) {
    const value = values[key];
    if (!allowed.has(key)) return true;
    if (key === "tags") return !Array.isArray(value) || value.length === 0 || value.some(function (tag) { return typeof tag !== "string" || tag.trim().length === 0; });
    if (value !== null && typeof value === "object") return true;
    if (key === "id" || key === "contactId" || key === "points") return !Number.isSafeInteger(value) || value <= 0;
    if (key === "limit") return !Number.isSafeInteger(value) || value <= 0 || 200 < value;
    if (key === "start") return !Number.isSafeInteger(value) || value < 0;
    if (key === "publishedOnly" || key === "minimal") return typeof value !== "boolean";
    if (key === "orderByDir") return value !== "ASC" && value !== "DESC";
    return typeof value !== "string" || value.trim().length === 0;
  });
  if (toolName === "get_contact" && values.id === undefined && !values.email) unknown.push("id-or-email");
  if (toolName === "update_contact" && values.id === undefined) unknown.push("id");
  if (toolName === "update_contact" && !Object.keys(values).some(function (key) { return key !== "id"; })) unknown.push("field");
  if (toolName === "create_contact" && !values.email) unknown.push("email");
  if (toolName === "create_tag" && !values.tag) unknown.push("tag");
  if ((toolName === "add_contact_tags" || toolName === "add_contact_points") && values.contactId === undefined) unknown.push("contactId");
  if (toolName === "add_contact_tags" && values.tags === undefined) unknown.push("tags");
  if (toolName === "add_contact_points" && values.points === undefined) unknown.push("points");
  return { ok: unknown.length === 0, unknown: unknown };
}
