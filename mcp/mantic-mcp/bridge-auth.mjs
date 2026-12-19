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
