// Production Cloudflare Worker replacement: host-isolated routing with fail-closed credentials.
// The engine URLs remain unchanged during cutover; only the edge execution moves to Coolify.
export const SERVICES = Object.freeze({
  "supabase-mcp.zariszlif.pl": { id: "supabase", upstream: "https://supabase-engine.zariszlif.pl/mcp", auth: true, upstreamAuth: true },
  "ubuntu-mcp.zariszlif.pl": { id: "ubuntu", upstream: "https://ubuntu-engine.zariszlif.pl/mcp", auth: true, upstreamAuth: true },
  "plasmic-mcp.zariszlif.pl": { id: "plasmic", upstream: "https://plasmic-engine.zariszlif.pl/mcp", auth: true, upstreamAuth: true },
  "emailens-mcp.zariszlif.pl": { id: "emailens", upstream: "https://emailens-engine.zariszlif.pl/mcp", auth: true, upstreamAuth: true },
  "langfuse-mcp.zariszlif.pl": { id: "langfuse", upstream: "https://langfuse-engine.zariszlif.pl/api/public/mcp", auth: true },
  "mcp-comfy.kompaszbiorek.pl": { id: "comfyui", upstream: "https://comfy-engine.zariszlif.pl/mcp" }
});
// Dedicated per-service Coolify apps are reached via their own Coolify URL,
// whose Host is not a production service hostname. EDGE_SERVICE_ID pins the
// service explicitly; unknown IDs fail closed. When unset, production Host
// routing below applies unchanged.
const SERVICE_BY_ID = Object.freeze(Object.fromEntries(Object.values(SERVICES).map(r => [r.id, r])));
export function resolveService(host, env = process.env) {
  const pinned = String(env.EDGE_SERVICE_ID || "").toLowerCase().trim();
  if (pinned && !SERVICE_BY_ID[pinned]) return { error: "unknown_host" };
  const hostname = String(host || "").toLowerCase().split(":")[0].replace(/\.$/, "");
  const record = pinned ? SERVICE_BY_ID[pinned] : SERVICES[hostname];
  if (!record) return { error: "unknown_host" };
  const tag = record.id.toUpperCase();
  const auth = env["MCP_AUTH_TOKEN_" + tag] || "";
  const upstreamToken = env["UPSTREAM_TOKEN_" + tag] || "";
  // Never expose an unauthenticated endpoint when the old Worker required a token.
  if ((record.auth && !auth) || (record.upstreamAuth && !upstreamToken)) {
    return { error: "credentials_not_provisioned", id: record.id };
  }
  return { id: record.id, config: {
    UPSTREAM_URL: record.upstream,
    MCP_AUTH_TOKEN: auth || undefined,
    UPSTREAM_TOKEN: upstreamToken || undefined,
  } };
}
