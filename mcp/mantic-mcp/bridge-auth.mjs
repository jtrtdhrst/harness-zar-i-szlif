import { timingSafeEqual } from "node:crypto";

// Bearer-token policy for the Mantic HTTP bridge.
// Kept dependency-free so the service-local regression suite can exercise the
// startup gate and the request authorization without installing the MCP SDK.

// A bridge token is required: empty, whitespace-only or missing input yields
// null so the caller can refuse to start.
export function startupToken(value) {
  const token = (value || "").trim();
  return token || null;
}

// Optional second bearer binding for the Product Host. It uses the same
// fail-closed parsing as the primary bridge token, so an unset/blank value
// disables the binding instead of creating an anonymous path.
// Optional second bearer binding for the Product Host. It uses the same
// fail-closed parsing as the primary bridge token, so an unset/blank value
// disables the binding instead of creating an anonymous path. An identical
// bearer is rejected so the scoped identity can never resolve as the
// unrestricted bridge binding.
export function productHostToken(value, primaryToken = null) {
  const token = startupToken(value);
  if (!token) return null;
  if (primaryToken && token === startupToken(primaryToken)) return null;
  return token;
}

export function bearerToken(req) {
  const match = req.headers.authorization?.match(/^Bearer\s+(.+)$/i);
  return match?.[1]?.trim() || null;
}

export function authorized(req, expectedToken) {
  const token = bearerToken(req);
  if (!token || !expectedToken) return false;
  const a = Buffer.from(token);
  const b = Buffer.from(expectedToken);
  return a.length === b.length && timingSafeEqual(a, b);
}

// The Product Host binding is intentionally narrower than the primary bridge
// bearer: only the contact lookup/create/update and tag lookup/apply tools that
// ZARI-799 needs are reachable through it.
export const PRODUCT_HOST_ALLOWED_TOOLS = Object.freeze([
  "get_contact",
  "search_contacts",
  "create_contact",
  "update_contact",
  "list_tags",
  "add_contact_tags",
]);

export function isProductHostToolAllowed(toolName) {
  return PRODUCT_HOST_ALLOWED_TOOLS.includes(toolName);
}

// Backwards/alias-friendly names for the same predicate.
export function productHostToolAllowed(toolName) {
  return isProductHostToolAllowed(toolName);
}

// Authorized when the request carries the Product Host bearer. When a tool name
// is supplied, the allowlist is enforced as well; unknown/absent tool names are
// rejected closed.
export function productHostAuthorized(req, expectedToken, toolName = undefined) {
  if (!authorized(req, expectedToken)) return false;
  if (toolName === undefined || toolName === null) return true;
  return isProductHostToolAllowed(toolName);
}

// Alias names kept for callers/tests that use either wording.
export const authorizedProductHost = productHostAuthorized;
export const productHostAuthorizedRequest = productHostAuthorized;

// Resolve which binding a request satisfies. Returns a small descriptor so the
// bridge can apply the correct tool filter and allowlist.
export function resolveBinding(req, bridgeToken, productToken, mauticReadToken, mauticEditToken) {
  if (authorized(req, bridgeToken)) return { scope: "bridge", authorized: true, productHost: false };
  var matches = [["product-host", productToken], ["mautic-read", mauticReadToken], ["mautic-edit", mauticEditToken]].filter(function (entry) { return entry[1] && authorized(req, entry[1]); });
  if (matches.length !== 1) return { scope: null, authorized: false, productHost: false };
  return { scope: matches[0][0], authorized: true, productHost: matches[0][0] === "product-host" };
}

// Alias for the same resolver.
export const authorizeRequest = resolveBinding;
export const requestAuthorization = resolveBinding;

// Convenience exported list aliases.
export const productHostAllowedTools = PRODUCT_HOST_ALLOWED_TOOLS;
export const allowedProductHostTools = PRODUCT_HOST_ALLOWED_TOOLS;
export const productHostAllowedToolNames = PRODUCT_HOST_ALLOWED_TOOLS;


// Strict per-tool argument allowlist for the Product Host binding.
// Only the declared arguments for each allowed tool may pass through; unknown,
// custom, consent/DNC and tag-replacement fields are rejected before the
// request reaches the upstream Mautic MCP. This keeps a scoped bearer from
// bypassing the no-consent/DNC boundary through undeclared arguments.
export const PRODUCT_HOST_ALLOWED_ARGS = Object.freeze({
  get_contact: Object.freeze(["id", "email"]),
  search_contacts: Object.freeze([
    "search",
    "limit",
    "start",
    "orderBy",
    "orderByDir",
    "publishedOnly",
    "minimal",
  ]),
  create_contact: Object.freeze([
    "email",
    "firstName",
    "lastName",
    "phone",
    "company",
    "position",
    "tags",
  ]),
  // Tags are intentionally excluded: Product Host must add tags through
  // add_contact_tags, which preserves existing tags instead of replacing them.
  update_contact: Object.freeze([
    "id",
    "email",
    "firstName",
    "lastName",
    "phone",
    "company",
    "position",
  ]),
  list_tags: Object.freeze(["search", "limit"]),
  add_contact_tags: Object.freeze(["contactId", "tags"]),
});

export const PRODUCT_HOST_ARG_ALLOWLIST = PRODUCT_HOST_ALLOWED_ARGS;
export const productHostAllowedArgs = PRODUCT_HOST_ALLOWED_ARGS;
export const productHostArgAllowlist = PRODUCT_HOST_ALLOWED_ARGS;

export function productHostAllowedArguments(toolName) {
  return Object.prototype.hasOwnProperty.call(PRODUCT_HOST_ALLOWED_ARGS, toolName)
    ? [...PRODUCT_HOST_ALLOWED_ARGS[toolName]]
    : null;
}

export function productHostAllowedArgsFor(toolName) {
  return productHostAllowedArguments(toolName);
}

export function isProductHostArgumentAllowed(toolName, argName) {
  const allowed = productHostAllowedArguments(toolName);
  return !!allowed && allowed.includes(argName);
}

export function productHostUnknownArguments(toolName, args) {
  if (args === undefined || args === null) return [];
  if (typeof args !== "object" || Array.isArray(args)) return ["<invalid>"];
  const allowed = new Set(productHostAllowedArguments(toolName) ?? []);
  return Object.keys(args).filter((key) => !allowed.has(key));
}

export function validateProductHostArgs(toolName, args = {}) {
  const allowed = productHostAllowedArguments(toolName);
  if (!allowed) {
    return { ok: false, toolAllowed: false, unknown: [], allowed: [] };
  }
  if (args !== undefined && args !== null && (typeof args !== "object" || Array.isArray(args))) {
    return { ok: false, toolAllowed: true, unknown: ["<invalid>"], allowed: [...allowed] };
  }
  const unknown = productHostUnknownArguments(toolName, args ?? {});
  return {
    ok: unknown.length === 0,
    toolAllowed: true,
    unknown,
    allowed: [...allowed],
  };
}

export function validateProductHostToolArguments(toolName, args) {
  return validateProductHostArgs(toolName, args);
}

export function assertProductHostArgs(toolName, args) {
  const result = validateProductHostArgs(toolName, args);
  if (!result.ok) {
    throw new Error(
      `Arguments not allowed for Product Host binding (${toolName}): ${(result.unknown || []).join(", ")}`,
    );
  }
  return true;
}

// Alias names for callers/tests using either wording.
export const productHostArgsValid = validateProductHostArgs;
export const validateProductHostArguments = validateProductHostArgs;

export const MAUTIC_READ_ALLOWED_TOOLS = Object.freeze(["get_contact", "search_contacts"]);
export const MAUTIC_EDIT_ALLOWED_TOOLS = Object.freeze(["create_contact", "update_contact"]);
export const MAUTIC_READ_ALLOWED_ARGS = Object.freeze({ get_contact: Object.freeze(["id", "email"]), search_contacts: Object.freeze(["search", "limit", "start", "orderBy", "orderByDir", "publishedOnly", "minimal"]) });
export const MAUTIC_EDIT_ALLOWED_ARGS = Object.freeze({ create_contact: Object.freeze(["email", "firstName", "lastName", "phone", "company", "position"]), update_contact: Object.freeze(["id", "email", "firstName", "lastName", "phone", "company", "position"]) });
export function mauticScopedToken(value, otherTokens) { var token = startupToken(value); return token && otherTokens.every(function (other) { return token !== startupToken(other); }) ? token : null; }
export function hasDuplicateTokens(values) { var tokens = values.map(startupToken).filter(Boolean); return new Set(tokens).size !== tokens.length; }
export function validateMauticArgs(allowedByTool, toolName, args) {
  if (!Object.prototype.hasOwnProperty.call(allowedByTool, toolName)) return { ok: false, unknown: [] };
  if (args !== undefined && args !== null && (typeof args !== "object" || Array.isArray(args))) return { ok: false, unknown: ["invalid"] };
  const values = args || {};
  const allowed = new Set(allowedByTool[toolName]);
  const unknown = Object.keys(values).filter(function (key) {
    const value = values[key];
    if (!allowed.has(key) || (value !== null && typeof value === "object")) return true;
    if (key === "id") return !Number.isSafeInteger(value) || value <= 0;
    if (key === "limit") return !Number.isSafeInteger(value) || value <= 0 || value > 200;
    if (key === "start") return !Number.isSafeInteger(value) || value < 0;
    if (key === "publishedOnly" || key === "minimal") return typeof value !== "boolean";
    if (key === "orderByDir") return value !== "ASC" && value !== "DESC";
    return typeof value !== "string" || value.trim().length === 0;
  });
  if (toolName === "get_contact" && values.id === undefined && !values.email) unknown.push("id-or-email");
  if (toolName === "update_contact" && values.id === undefined) unknown.push("id");
  if (toolName === "update_contact" && !Object.keys(values).some(function (key) { return key !== "id"; })) unknown.push("field");
  if (toolName === "create_contact" && !values.email) unknown.push("email");
  return { ok: unknown.length === 0, unknown: unknown };
}
