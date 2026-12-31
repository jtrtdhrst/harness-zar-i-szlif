import { createServer } from "node:http";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import {
  ListToolsRequestSchema,
  CallToolRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import {
  authorized,
  hasDuplicateTokens,
  startupToken,
  productHostToken,
  resolveBinding,
  PRODUCT_HOST_ALLOWED_TOOLS,
  validateProductHostArgs,
  mauticScopedToken,
  MAUTIC_READ_ALLOWED_TOOLS,
  MAUTIC_EDIT_ALLOWED_TOOLS,
  MAUTIC_READ_ALLOWED_ARGS,
  MAUTIC_EDIT_ALLOWED_ARGS,
  validateMauticArgs,
} from "./bridge-auth.mjs";

// mantic-mcp (stdio) -> MCP Streamable HTTP bridge.
// Lets Paperclip "Connect with a link" talk to the Mautic MCP server:
// Paperclip POSTs JSON-RPC (initialize / tools/list / tools/call) to /mcp,
// this bridge forwards everything to a long-lived mantic-mcp child process.
//
// NOTE: one facade Server + transport is created PER HTTP request (fully
// isolated, like Paperclip's own MCP gateway). Sharing a single
// StreamableHTTPServerTransport across requests breaks after `initialize`.

const PORT = Number(process.env.BRIDGE_PORT || 8090);
const HOST = process.env.BRIDGE_HOST || "0.0.0.0";
const BRIDGE_TOKEN = startupToken(process.env.BRIDGE_TOKEN);
const RAW_PRODUCT_HOST_TOKEN =
  (process.env.PRODUCT_HOST_TOKEN ?? process.env.PRODUCT_HOST_BRIDGE_TOKEN ?? "").trim();
// Reject an identical scoped bearer at startup so it can never resolve as the
// unrestricted bridge binding.
if (BRIDGE_TOKEN && RAW_PRODUCT_HOST_TOKEN && RAW_PRODUCT_HOST_TOKEN === BRIDGE_TOKEN) {
  console.error("mantic-bridge refuses to start: PRODUCT_HOST_TOKEN must differ from BRIDGE_TOKEN");
  process.exit(1);
}
const RAW_MAUTIC_READ_TOKEN = startupToken(process.env.MAUTIC_READ_TOKEN);
const RAW_MAUTIC_EDIT_TOKEN = startupToken(process.env.MAUTIC_EDIT_TOKEN);
if (hasDuplicateTokens([BRIDGE_TOKEN, RAW_PRODUCT_HOST_TOKEN, RAW_MAUTIC_READ_TOKEN, RAW_MAUTIC_EDIT_TOKEN])) {
  console.error("mantic-bridge refuses to start: configured bearer bindings must be unique");
  process.exit(1);
}
const PRODUCT_HOST_TOKEN = productHostToken(RAW_PRODUCT_HOST_TOKEN, BRIDGE_TOKEN);
const MAUTIC_READ_TOKEN = mauticScopedToken(process.env.MAUTIC_READ_TOKEN, [BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, process.env.MAUTIC_EDIT_TOKEN]);
const MAUTIC_EDIT_TOKEN = mauticScopedToken(process.env.MAUTIC_EDIT_TOKEN, [BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, process.env.MAUTIC_READ_TOKEN]);
const CHILD_PATH = process.env.MANTIC_ENTRYPOINT || "/app/build/index.js";
const TOOL_CACHE_TTL_MS = 60_000;

// Fail closed: an HTTP bridge without a bearer token would expose /mcp to
// anyone who can reach the port, so refuse to start instead.
if (!BRIDGE_TOKEN) {
  console.error("mantic-bridge refuses to start: BRIDGE_TOKEN must be set and nonempty");
  process.exit(1);
}

function childEnv() {
  const env = { ...process.env };
  delete env.BRIDGE_TOKEN;
  delete env.PRODUCT_HOST_TOKEN;
  delete env.PRODUCT_HOST_BRIDGE_TOKEN;
  delete env.MAUTIC_READ_TOKEN;
  delete env.MAUTIC_EDIT_TOKEN;
  return env;
}

let upstream = null; // SDK Client or null
let upstreamConnecting = null;
let toolCache = { at: 0, tools: [] };

async function connectUpstream() {
  const transport = new StdioClientTransport({
    command: "node",
    args: [CHILD_PATH],
    env: childEnv(),
  });
  const client = new Client(
    { name: "mantic-bridge-upstream", version: "1.0.0" },
    { capabilities: {} },
  );
  client.fallbackNotificationHandler = async () => {};
  transport.onclose = () => {
    if (upstream === client) upstream = null;
  };
  await client.connect(transport);
  upstream = client;
  await refreshTools(true);
  return client;
}

async function getUpstream() {
  if (upstream) return upstream;
  if (!upstreamConnecting) {
    upstreamConnecting = connectUpstream().finally(() => {
      upstreamConnecting = null;
    });
  }
  return upstreamConnecting;
}

function dropUpstream() {
  const current = upstream;
  upstream = null;
  toolCache = { at: 0, tools: [] };
  if (current) {
    void current.close().catch(() => {});
  }
}

async function refreshTools(force = false) {
  if (!force && Date.now() - toolCache.at < TOOL_CACHE_TTL_MS && toolCache.tools.length > 0) {
    return toolCache.tools;
  }
  const client = await getUpstream();
  const result = await client.listTools();
  toolCache = { at: Date.now(), tools: result.tools ?? [] };
  return toolCache.tools;
}

async function forward(name, args) {
  const client = await getUpstream();
  const result = await client.callTool({
    name,
    arguments: args ?? {},
  });
  const out = { content: result.content ?? [] };
  if (result.isError !== undefined) out.isError = result.isError;
  if (result._meta !== undefined) out._meta = result._meta;
  return out;
}

async function callUpstreamTool(name, args, retry = true) {
  try {
    return await forward(name, args);
  } catch (error) {
    dropUpstream();
    if (!retry) throw new Error("Mautic write outcome is unknown. Verify the contact before retrying.");
    return await forward(name, args);
  }
}

function createFacade(scope = "bridge") {
  const productHost = scope === "product-host";
  const mauticRead = scope === "mautic-read";
  const mauticEdit = scope === "mautic-edit";
  const allowedTools = productHost ? new Set(PRODUCT_HOST_ALLOWED_TOOLS) : mauticRead ? new Set(MAUTIC_READ_ALLOWED_TOOLS) : mauticEdit ? new Set(MAUTIC_READ_ALLOWED_TOOLS.concat(MAUTIC_EDIT_ALLOWED_TOOLS)) : null;
  const facade = new Server(
    { name: "mantic-bridge", version: "1.0.0" },
    { capabilities: { tools: {} } },
  );

  facade.setRequestHandler(ListToolsRequestSchema, async () => {
    const tools = await refreshTools();
    return {
      tools: allowedTools
        ? tools.filter((tool) => allowedTools.has(tool.name))
        : tools,
    };
  });

  facade.setRequestHandler(CallToolRequestSchema, async (request) => {
    const toolName = request.params.name;
    if (allowedTools && !allowedTools.has(toolName)) {
      return {
        content: [
          {
            type: "text",
            text: `Tool not allowed for ${scope} binding: ${toolName}`,
          },
        ],
        isError: true,
      };
    }
    if (productHost) {
      const argCheck = validateProductHostArgs(toolName, request.params.arguments);
      if (!argCheck.ok) {
        return {
          content: [
            {
              type: "text",
              text: `Arguments not allowed for Product Host binding: ${toolName} (${(argCheck.unknown || []).join(", ")})`,
            },
          ],
          isError: true,
        };
      }
    }
    if (mauticRead || mauticEdit) {
      const allowedArgs = mauticRead ? MAUTIC_READ_ALLOWED_ARGS : Object.assign({}, MAUTIC_READ_ALLOWED_ARGS, MAUTIC_EDIT_ALLOWED_ARGS);
      const argCheck = validateMauticArgs(allowedArgs, toolName, request.params.arguments);
      if (!argCheck.ok) return { content: [{ type: "text", text: "Arguments not allowed for Mautic binding: " + toolName + " (" + argCheck.unknown.join(", ") + ")" }], isError: true };
    }
    try {
      const retry = !(mauticEdit && MAUTIC_EDIT_ALLOWED_TOOLS.includes(toolName));
      return await callUpstreamTool(toolName, request.params.arguments, retry);
    } catch (error) {
      return {
        content: [
          {
            type: "text",
            text: `Mautic bridge error: ${error instanceof Error ? error.message : String(error)}`,
          },
        ],
        isError: true,
      };
    }
  });

  return facade;
}

function sendJson(res, status, body, headers = {}) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(payload),
    ...headers,
  });
  res.end(payload);
}

async function readBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    const buffer = Buffer.from(chunk);
    size += buffer.length;
    if (size > 4_000_000) throw new Error("Request body exceeds 4 MB");
    chunks.push(buffer);
  }
  const raw = Buffer.concat(chunks).toString("utf8").trim();
  return raw ? JSON.parse(raw) : undefined;
}

const httpServer = createServer((req, res) => {
  void (async () => {
    const url = new URL(req.url || "/", "http://localhost");
    if (req.method === "GET" && url.pathname === "/health") {
      sendJson(res, 200, {
        ok: true,
        service: "mantic-bridge",
        upstream: upstream ? "connected" : "pending",
        cachedTools: toolCache.tools.length,
      });
      return;
    }
    const scopedPath = url.pathname === "/mcp/mautic-read" ? "mautic-read"
      : url.pathname === "/mcp/mautic-edit" ? "mautic-edit" : null;
    if (url.pathname !== "/mcp" && !scopedPath) {
      sendJson(res, 404, { error: "Not found" });
      return;
    }
    if (req.method !== "POST") {
      sendJson(res, 405, { error: "Method not allowed; use POST" }, { allow: "POST" });
      return;
    }
    const binding = resolveBinding(req, BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, MAUTIC_READ_TOKEN, MAUTIC_EDIT_TOKEN);
    const scopeMatchesPath = scopedPath ? binding.scope === scopedPath
      : binding.scope !== "mautic-read" && binding.scope !== "mautic-edit";
    if (!binding.authorized || !scopeMatchesPath) {
      sendJson(
        res,
        401,
        {
          jsonrpc: "2.0",
          error: { code: -32001, message: "Unauthorized" },
          id: null,
        },
        { "www-authenticate": "Bearer" },
      );
      return;
    }
    const requestScope = binding.scope;
    let body;
    try {
      body = await readBody(req);
    } catch (error) {
      sendJson(res, 400, {
        jsonrpc: "2.0",
        error: { code: -32700, message: error instanceof Error ? error.message : "Parse error" },
        id: null,
      });
      return;
    }

    const facade = createFacade(requestScope);
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined, // stateless: each POST stands alone
    });
    res.on("close", () => {
      void transport.close();
      void facade.close();
    });
    await facade.connect(transport);
    await transport.handleRequest(req, res, body);
  })().catch((error) => {
    console.error("Bridge request failed", error);
    if (!res.headersSent) sendJson(res, 500, { error: "Internal bridge error" });
    else res.end();
  });
});

httpServer.listen(PORT, HOST, () => {
  console.log(`mantic-bridge listening on http://${HOST}:${PORT}/mcp`);
});

// Warm up the upstream child so the first Paperclip probe is fast.
void getUpstream()
  .then(() => console.log(`Upstream mantic-mcp connected (${toolCache.tools.length} tools)`))
  .catch((error) => console.error("Upstream warm-up failed (will retry on demand)", error));
