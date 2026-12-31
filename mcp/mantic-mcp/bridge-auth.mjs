import { timingSafeEqual } from "node:crypto";

export function startupToken(value) {
  const token = (value || "").trim();
  return token || null;
}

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

function requestPath(req) {
  try { return new URL(req && req.url ? req.url : "/", "http://localhost").pathname; } catch (error) { return "/"; }
}

export function resolveBinding(req, bridgeToken, productToken, mauticReadToken, mauticEditToken) {
  if (authorized(req, bridgeToken)) return { scope: "bridge", authorized: true, productHost: false };
  const shared = Boolean(mauticReadToken && mauticEditToken && startupToken(mauticReadToken) === startupToken(mauticEditToken));
  const matches = [];
  if (productToken && authorized(req, productToken)) matches.push("product-host");
  if (shared) {
    if (authorized(req, mauticReadToken)) {
      const path = requestPath(req);
      if (path === "/mcp/mautic-read") matches.push("mautic-read");
      if (path === "/mcp/mautic-edit") matches.push("mautic-edit");
    }
  } else {
    if (mauticReadToken && authorized(req, mauticReadToken)) matches.push("mautic-read");
    if (mauticEditToken && authorized(req, mauticEditToken)) matches.push("mautic-edit");
  }
  if (matches.length !== 1) return { scope: null, authorized: false, productHost: false };
  return { scope: matches[0], authorized: true, productHost: matches[0] === "product-host" };
}

export * from "./product-host-allowlist.mjs";
export * from "./mautic-auth.mjs";
