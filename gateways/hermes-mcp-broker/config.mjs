import net from "node:net";

// Route identities are part of the existing runtime contract. Peer addresses,
// upstream URLs and credential mount paths are deployment inputs below.
export const ROUTES = Object.freeze({
  GITHUB: "/github/mcp",
  GITHUB_AV: "/github-av/mcp",
  OPENSHORTS: "/openshorts/mcp",
  OPENPOST: "/openpost/mcp/code",
});

// Tool allowlists are authorization policy, not deployment input. They stay in
// reviewed source so a runtime environment cannot widen them.
export const OPENSHORTS_TOOLS = Object.freeze([
  "get_job_status",
  "list_clips",
  "get_quota",
]);
export const OPENPOST_TOOLS = Object.freeze([
  "search_operations",
  "query_operation",
]);

export const OPENSHORTS_INSTRUCTIONS =
  "Read-only OpenShorts access. Only job status, clip listing, and quota tools are available.";
export const OPENPOST_INSTRUCTIONS =
  "Read-only OpenPost access. Use search_operations to discover data, then query_operation for read-only operations. Mutations are not available through this proxy.";

const PEER_ENV = Object.freeze({
  [ROUTES.GITHUB]: "BROKER_GITHUB_PEERS",
  [ROUTES.GITHUB_AV]: "BROKER_GITHUB_AV_PEERS",
  [ROUTES.OPENSHORTS]: "BROKER_OPENSHORTS_PEERS",
  [ROUTES.OPENPOST]: "BROKER_OPENPOST_PEERS",
});

function text(value) {
  return typeof value === "string" && value.trim() !== "" ? value.trim() : null;
}

/** Normalize a socket address so IPv4-mapped and zoned forms compare equally. */
export function normalizeIp(value) {
  let ip = typeof value === "string" ? value.trim() : "";
  const zone = ip.indexOf("%");
  if (zone !== -1) ip = ip.slice(0, zone);
  if (ip.toLowerCase().startsWith("::ffff:")) ip = ip.slice(7);
  return ip;
}

function parsePeers(name, raw, errors) {
  const peers = new Set();
  if (!text(raw)) return peers;
  for (const part of raw.split(",")) {
    const value = part.trim();
    if (!value) continue;
    const ip = normalizeIp(value);
    if (net.isIP(ip) === 0) {
      errors.push(`${name} contains an invalid peer address`);
      continue;
    }
    peers.add(ip);
  }
  return peers;
}

function parseUrl(name, raw, errors) {
  if (!text(raw)) return null;
  try {
    const url = new URL(raw.trim());
    if (url.protocol !== "http:" && url.protocol !== "https:") {
      throw new Error("unsupported protocol");
    }
    return url.href;
  } catch {
    errors.push(`${name} must be an absolute http(s) URL`);
    return null;
  }
}

function parsePort(raw, errors) {
  if (!text(raw)) return 8080;
  const port = Number(raw);
  if (!Number.isInteger(port) || port < 0 || port > 65535) {
    errors.push("PORT must be an integer between 0 and 65535");
    return 8080;
  }
  return port;
}

/**
 * Read the broker configuration from the deployment environment.
 *
 * Every peer allowlist fails closed when it is absent. GitHub and GitHub AV
 * peers are disjoint so one container cannot silently hold both GitHub
 * identities, preserving the original two-peer separation.
 */
export function loadConfig(env = process.env) {
  const errors = [];
  const port = parsePort(env.PORT, errors);

  const peers = {};
  for (const [route, name] of Object.entries(PEER_ENV)) {
    peers[route] = parsePeers(name, env[name], errors);
  }

  const githubUpstream = parseUrl(
    "BROKER_GITHUB_UPSTREAM_URL",
    env.BROKER_GITHUB_UPSTREAM_URL,
    errors,
  );
  const openshortsUpstream = parseUrl(
    "BROKER_OPENSHORTS_UPSTREAM_URL",
    env.BROKER_OPENSHORTS_UPSTREAM_URL,
    errors,
  );
  const openpostUpstream = parseUrl(
    "BROKER_OPENPOST_UPSTREAM_URL",
    env.BROKER_OPENPOST_UPSTREAM_URL,
    errors,
  );

  const githubTokenFile = text(env.BROKER_GITHUB_TOKEN_FILE);
  const githubAvTokenFile = text(env.BROKER_GITHUB_AV_TOKEN_FILE);
  const openpostToken = text(env.OPENPOST_MCP_TOKEN);

  if ([...peers[ROUTES.GITHUB]].some((ip) => peers[ROUTES.GITHUB_AV].has(ip))) {
    errors.push("BROKER_GITHUB_PEERS and BROKER_GITHUB_AV_PEERS must be disjoint");
  }
  if (peers[ROUTES.GITHUB].size > 0 && (!githubUpstream || !githubTokenFile)) {
    errors.push(
      "BROKER_GITHUB_PEERS requires BROKER_GITHUB_UPSTREAM_URL and BROKER_GITHUB_TOKEN_FILE",
    );
  }
  if (peers[ROUTES.GITHUB_AV].size > 0 && (!githubUpstream || !githubAvTokenFile)) {
    errors.push(
      "BROKER_GITHUB_AV_PEERS requires BROKER_GITHUB_UPSTREAM_URL and BROKER_GITHUB_AV_TOKEN_FILE",
    );
  }
  if (peers[ROUTES.OPENSHORTS].size > 0 && !openshortsUpstream) {
    errors.push("BROKER_OPENSHORTS_PEERS requires BROKER_OPENSHORTS_UPSTREAM_URL");
  }
  if (peers[ROUTES.OPENPOST].size > 0 && !openpostUpstream) {
    errors.push("BROKER_OPENPOST_PEERS requires BROKER_OPENPOST_UPSTREAM_URL");
  }
  if (!openpostToken || openpostToken === "UNSET") {
    errors.push("OPENPOST_MCP_TOKEN is required");
  }

  if (errors.length > 0) {
    throw new Error(`invalid broker configuration: ${errors.join("; ")}`);
  }

  return Object.freeze({
    port,
    peers,
    githubUpstream,
    githubTokenFile,
    githubAvTokenFile,
    openpostToken,
    routes: Object.freeze({
      [ROUTES.OPENSHORTS]: Object.freeze({
        upstreamUrl: openshortsUpstream,
        token: null,
        tools: new Set(OPENSHORTS_TOOLS),
        instructions: OPENSHORTS_INSTRUCTIONS,
      }),
      [ROUTES.OPENPOST]: Object.freeze({
        upstreamUrl: openpostUpstream,
        token: openpostToken,
        tools: new Set(OPENPOST_TOOLS),
        instructions: OPENPOST_INSTRUCTIONS,
      }),
    }),
  });
}
