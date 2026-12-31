export const PRODUCT_HOST_ALLOWED_TOOLS = Object.freeze(["get_contact", "search_contacts", "create_contact", "update_contact", "list_tags", "add_contact_tags"]);
export const PRODUCT_HOST_ALLOWED_ARGS = Object.freeze({
  get_contact: Object.freeze(["id", "email"]),
  search_contacts: Object.freeze(["search", "limit", "start", "orderBy", "orderByDir", "publishedOnly", "minimal"]),
  create_contact: Object.freeze(["email", "firstName", "lastName", "phone", "company", "position", "tags"]),
  update_contact: Object.freeze(["id", "email", "firstName", "lastName", "phone", "company", "position"]),
  list_tags: Object.freeze(["search", "limit"]),
  add_contact_tags: Object.freeze(["contactId", "tags"]),
});

export function productHostAllowedArguments(toolName) {
  return Object.prototype.hasOwnProperty.call(PRODUCT_HOST_ALLOWED_ARGS, toolName) ? [...PRODUCT_HOST_ALLOWED_ARGS[toolName]] : null;
}

export function productHostUnknownArguments(toolName, args) {
  if (args === undefined || args === null) return [];
  if (typeof args !== "object" || Array.isArray(args)) return ["<invalid>"];
  const allowed = new Set(productHostAllowedArguments(toolName) || []);
  return Object.keys(args).filter(function (key) { return !allowed.has(key); });
}

export function validateProductHostArgs(toolName, args = {}) {
  const allowed = productHostAllowedArguments(toolName);
  if (!allowed) return { ok: false, toolAllowed: false, unknown: [], allowed: [] };
  if (args !== undefined && args !== null && (typeof args !== "object" || Array.isArray(args))) {
    return { ok: false, toolAllowed: true, unknown: ["<invalid>"], allowed: [...allowed] };
  }
  const unknown = productHostUnknownArguments(toolName, args || {});
  return { ok: unknown.length === 0, toolAllowed: true, unknown, allowed: [...allowed] };
}
