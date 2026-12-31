import fs from "node:fs";
import http from "node:http";
import { pathToFileURL } from "node:url";

import { loadConfig, normalizeIp, ROUTES } from "./config.mjs";

const MAX_BODY_BYTES = 1024 * 1024;
const GITHUB_TIMEOUT_MS = 120_000;
const UPSTREAM_TIMEOUT_MS = 30_000;
const REPOSITORY_BYPASS_PARAMETER = "use_repository_bypass";
const REPOSITORY_BYPASS_DESCRIPTION = "; optional verified Harness PR-only bypass";

function sendJson(res, status, body) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

function rpcError(id, code, message) {
  return { jsonrpc: "2.0", id, error: { code, message } };
}

function agentSafeGitHubTool(tool) {
  if (!tool || typeof tool !== "object" || Array.isArray(tool)) return tool;
  const copy = structuredClone(tool);
  if (copy.inputSchema && typeof copy.inputSchema === "object" && !Array.isArray(copy.inputSchema)) {
    if (copy.inputSchema.properties && typeof copy.inputSchema.properties === "object" && !Array.isArray(copy.inputSchema.properties)) {
      delete copy.inputSchema.properties[REPOSITORY_BYPASS_PARAMETER];
    }
    if (Array.isArray(copy.inputSchema.required)) {
      copy.inputSchema.required = copy.inputSchema.required.filter((name) => name !== REPOSITORY_BYPASS_PARAMETER);
    }
  }
  if (typeof copy.description === "string") {
    copy.description = copy.description.replace(REPOSITORY_BYPASS_DESCRIPTION, "");
  }
  return copy;
}

function filterAgentGitHubToolsList(reply) {
  if (!reply || typeof reply !== "object" || Array.isArray(reply)) return null;
  if (!reply.result || typeof reply.result !== "object" || !Array.isArray(reply.result.tools)) return null;
  reply.result.tools = reply.result.tools.map(agentSafeGitHubTool);
  return reply;
}

function isRepositoryBypassRequest(message) {
  if (!message || typeof message !== "object" || Array.isArray(message) || message.method !== "tools/call") return false;
  const args = message.params?.arguments;
  return Boolean(args && typeof args === "object" && !Array.isArray(args) &&
    Object.hasOwn(args, REPOSITORY_BYPASS_PARAMETER));
}

async function readBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) return null;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function requestPath(req) {
  try {
    return new URL(req.url, "http://broker.invalid").pathname;
  } catch {
    return null;
  }
}

function githubToken(file) {
  if (!file) return null;
  try {
    const data = JSON.parse(fs.readFileSync(file, "utf8"));
    if (typeof data.token === "string" && data.token.length > 40) {
      return data.token;
    }
  } catch {
    // Missing, unreadable, malformed or rotating files fail closed.
  }
  return null;
}

async function proxyGitHub(req, res, config, path) {
  const tokenFile =
    path === ROUTES.GITHUB_AV ? config.githubAvTokenFile : config.githubTokenFile;
  const token = githubToken(tokenFile);
  if (!token) {
    sendJson(res, 503, { error: "github token unavailable" });
    return;
  }

  let body;
  if (req.method !== "GET" && req.method !== "DELETE") {
    body = await readBody(req);
    if (body === null) {
      res.writeHead(413);
      res.end();
      return;
    }
  }

  let message = null;
  if (body) {
    try {
      message = JSON.parse(body.toString("utf8"));
    } catch {
      message = null;
    }
  }
  if (isRepositoryBypassRequest(message)) {
    sendJson(res, 200, rpcError(message?.id ?? null, -32602, "Repository bypass is not available to agents"));
    return;
  }
  const toolsList = message?.method === "tools/list";
  const headers = {
    accept: toolsList
      ? "application/json"
      : req.headers.accept || "application/json, text/event-stream",
    authorization: `Bearer ${token}`,
  };
  if (body) {
    headers["content-type"] = req.headers["content-type"] || "application/json";
  }
  for (const name of ["mcp-protocol-version", "mcp-session-id"]) {
    if (req.headers[name]) headers[name] = req.headers[name];
  }

  try {
    const upstream = await fetch(config.githubUpstream, {
      method: req.method,
      headers,
      body,
      signal: AbortSignal.timeout(GITHUB_TIMEOUT_MS),
    });
    let buffer = Buffer.from(await upstream.arrayBuffer());
    const out = {
      "content-type": upstream.headers.get("content-type") || "application/json",
    };
    const session = upstream.headers.get("mcp-session-id");
    if (session) out["mcp-session-id"] = session;
    if (toolsList && upstream.ok) {
      let reply;
      try {
        reply = JSON.parse(buffer.toString("utf8"));
      } catch {
        reply = null;
      }
      const filtered = filterAgentGitHubToolsList(reply);
      if (!filtered) {
        sendJson(res, 502, rpcError(message?.id ?? null, -32000, "Upstream MCP unavailable"));
        return;
      }
      buffer = Buffer.from(JSON.stringify(filtered), "utf8");
      out["content-type"] = "application/json";
    }
    res.writeHead(upstream.status, out);
    res.end(buffer);
  } catch {
    sendJson(res, 502, { error: "github upstream unavailable" });
  }
}

async function handleRoute(req, res, route) {
  if (req.method !== "POST") {
    res.writeHead(405, { allow: "POST" });
    res.end();
    return;
  }

  const buffer = await readBody(req);
  if (buffer === null) {
    res.writeHead(413);
    res.end();
    return;
  }

  let message;
  try {
    message = JSON.parse(buffer.toString("utf8"));
  } catch {
    sendJson(res, 400, rpcError(null, -32700, "Parse error"));
    return;
  }
  if (
    !message ||
    Array.isArray(message) ||
    message.jsonrpc !== "2.0" ||
    typeof message.method !== "string"
  ) {
    sendJson(res, 400, rpcError(null, -32600, "Invalid JSON-RPC request"));
    return;
  }

  const method = message.method;
  if (!Object.hasOwn(message, "id") && method.startsWith("notifications/")) {
    res.writeHead(202);
    res.end();
    return;
  }
  if (method === "ping") {
    sendJson(res, 200, { jsonrpc: "2.0", id: message.id, result: {} });
    return;
  }
  if (!["initialize", "tools/list", "tools/call"].includes(method)) {
    sendJson(res, 200, rpcError(message.id, -32601, "Method not available"));
    return;
  }
  if (method === "tools/call" && !route.tools.has(message.params?.name)) {
    sendJson(res, 200, rpcError(message.id, -32601, "Tool not available"));
    return;
  }

  try {
    const headers = {
      "content-type": "application/json",
      accept: "application/json",
    };
    const protocol = req.headers["mcp-protocol-version"];
    if (protocol) headers["mcp-protocol-version"] = protocol;
    if (route.token) headers.authorization = `Bearer ${route.token}`;

    const upstream = await fetch(route.upstreamUrl, {
      method: "POST",
      headers,
      body: JSON.stringify(message),
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    const text = await upstream.text();
    if (!upstream.ok) {
      res.writeHead(upstream.status, {
        "content-type": upstream.headers.get("content-type") || "application/json",
      });
      res.end(text);
      return;
    }

    const reply = JSON.parse(text);
    if (
      method === "initialize" &&
      reply.result &&
      typeof reply.result === "object"
    ) {
      reply.result.instructions = route.instructions;
    }
    if (
      method === "tools/list" &&
      reply.result &&
      typeof reply.result === "object"
    ) {
      // A tool table that is not an array cannot be filtered safely. Fail
      // closed instead of forwarding an unfiltered upstream catalogue.
      if (!Array.isArray(reply.result.tools)) {
        sendJson(res, 502, rpcError(message.id, -32000, "Upstream MCP unavailable"));
        return;
      }
      reply.result.tools = reply.result.tools.filter((tool) =>
        route.tools.has(tool?.name),
      );
    }
    sendJson(res, 200, reply);
  } catch {
    sendJson(res, 502, rpcError(message.id, -32000, "Upstream MCP unavailable"));
  }
}

/**
 * Build the broker HTTP server for one loaded configuration.
 *
 * Peer identity comes only from the socket remote address. Forwarded headers
 * are never trusted for authorization.
 */
export function createBroker(config) {
  const knownRoutes = new Set([
    ROUTES.GITHUB,
    ROUTES.GITHUB_AV,
    ...Object.keys(config.routes),
  ]);
  const recognizedPeers = new Set();
  for (const peers of Object.values(config.peers)) {
    for (const peer of peers) recognizedPeers.add(peer);
  }

  return http.createServer(async (req, res) => {
    try {
      const path = requestPath(req);
      const peer = normalizeIp(req.socket.remoteAddress);

      // The liveness endpoint stays loopback-only, as in the existing runtime.
      if (req.method === "GET" && path === "/health" && peer === "127.0.0.1") {
        res.writeHead(200);
        res.end("ok");
        return;
      }

      if (!knownRoutes.has(path)) {
        res.writeHead(recognizedPeers.has(peer) ? 404 : 403);
        res.end();
        return;
      }

      const allowed = config.peers[path];
      if (!allowed || !allowed.has(peer)) {
        res.writeHead(403);
        res.end();
        return;
      }

      if (path === ROUTES.GITHUB || path === ROUTES.GITHUB_AV) {
        await proxyGitHub(req, res, config, path);
        return;
      }
      await handleRoute(req, res, config.routes[path]);
    } catch {
      if (!res.headersSent) {
        sendJson(res, 500, { error: "broker failure" });
      } else {
        res.end();
      }
    }
  });
}

function isMain() {
  return (
    Boolean(process.argv[1]) &&
    import.meta.url === pathToFileURL(process.argv[1]).href
  );
}

if (isMain()) {
  const config = loadConfig();
  const server = createBroker(config);
  server.listen(config.port, "0.0.0.0", () => {
    const address = server.address();
    if (address && typeof address === "object" && address.port !== config.port) {
      console.log(`hermes-mcp-broker listening on ${address.port}`);
    }
  });
}
