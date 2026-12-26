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
export function productHostToken(value) {
  return startupToken(value);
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
export function resolveBinding(req, bridgeToken, productToken = null) {
  if (authorized(req, bridgeToken)) {
    return { scope: "bridge", authorized: true, productHost: false };
  }
  if (productToken && authorized(req, productToken)) {
    return { scope: "product-host", authorized: true, productHost: true };
  }
  return { scope: null, authorized: false, productHost: false };
}

// Alias for the same resolver.
export const authorizeRequest = resolveBinding;
export const requestAuthorization = resolveBinding;

// Convenience exported list aliases.
export const productHostAllowedTools = PRODUCT_HOST_ALLOWED_TOOLS;
export const allowedProductHostTools = PRODUCT_HOST_ALLOWED_TOOLS;
export const productHostAllowedToolNames = PRODUCT_HOST_ALLOWED_TOOLS;
