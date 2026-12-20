// Minimal streamable-HTTP MCP backend used only by the idle-proxy regression
// suite. It models the two things the proxy must not destroy implicitly:
//   * a per-session browser context (surfaced as `state`: pid + url)
//   * a backend process identity (a restart shows up as a different pid)
//
// Tools: state, navigate{url}, boom (drops the socket mid-request), slow{ms}.
import { createServer } from "node:http";
import { appendFileSync, existsSync } from "node:fs";
import { randomUUID } from "node:crypto";

const argv = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = argv.indexOf(name);
  return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : fallback;
};
const port = Number(argOf("--port", "0"));
const host = argOf("--host", "127.0.0.1");

if (process.env.STUB_STARTS_FILE) {
  try {
    appendFileSync(process.env.STUB_STARTS_FILE, `${process.pid}\n`);
  } catch {
    /* evidence file is best-effort */
  }
}

const sessions = new Map(); // sid -> { url, initialized }
// Lifecycle-ordering controls for the shared-session initialization regression:
// a delayed acceptance, a rejected notification, and (opt-in) a backend that
// refuses normal operations until the initialized notification was accepted.
const requireInit = process.env.STUB_REQUIRE_INIT === "1";
const initNotifyDelayMs = Number(process.env.STUB_INIT_NOTIFY_DELAY_MS || 0);
let initNotifyFailures = Number(process.env.STUB_INIT_NOTIFY_FAIL || 0);

const tools = [
  { name: "state", description: "backend pid + session browser url" },
  { name: "navigate", description: "set browser url", inputSchema: { type: "object" } },
  { name: "boom", description: "drop the socket without a response" },
  { name: "crash", description: "exit the backend process" },
  { name: "slow", description: "respond after N ms", inputSchema: { type: "object" } },
];

// Test-only: hold SIGTERM so a regression can observe a replacement backend
// while the old child is still exiting. Bounded by the hold, or released
// early when the file appears.
const sigtermHoldMs = Number(process.env.STUB_SIGTERM_HOLD_MS || 0);
const sigtermReleaseFile = process.env.STUB_SIGTERM_RELEASE_FILE || "";
process.on("SIGTERM", () => {
  if (!sigtermHoldMs) process.exit(0);
  const started = Date.now();
  const wait = () => {
    if ((sigtermReleaseFile && existsSync(sigtermReleaseFile)) || Date.now() - started >= sigtermHoldMs) process.exit(0);
    setTimeout(wait, 25);
  };
  wait();
});

const json = (res, status, body, extraHeaders = {}) => {
  const payload = Buffer.from(JSON.stringify(body));
  res.writeHead(status, {
    "content-type": "application/json",
    "content-length": payload.length,
    ...extraHeaders,
  });
  res.end(payload);
};

const rpcError = (res, status, id, message) =>
  json(res, status, { jsonrpc: "2.0", id: id ?? null, error: { code: -32000, message } });

async function readBody(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  return Buffer.concat(chunks).toString("utf8");
}

async function handlePost(req, res) {
  let msg;
  try {
    msg = JSON.parse((await readBody(req)) || "{}");
  } catch {
    return json(res, 400, { error: "bad json" });
  }
  if (
    process.env.STUB_REJECT_CLOSED_TOOL_LIST === "1" &&
    msg.method === "tools/list" &&
    req.headers.connection === "close"
  ) {
    return json(res, 400, { error: "upstream closed session transport" });
  }
  if (msg.method === "initialize") {
    const sid = randomUUID();
    sessions.set(sid, { url: "about:blank", initialized: false });
    return json(
      res,
      200,
      {
        jsonrpc: "2.0",
        id: msg.id,
        result: {
          protocolVersion: "2025-06-18",
          capabilities: { tools: {} },
          serverInfo: { name: "stub-playwright-mcp", version: "1.0.0" },
        },
      },
      { "mcp-session-id": sid },
    );
  }
  if (msg.method === "notifications/initialized") {
    const session = sessions.get(String(req.headers["mcp-session-id"] || ""));
    if (initNotifyFailures > 0) {
      initNotifyFailures--;
      return json(res, 500, { error: "initialized notification rejected" });
    }
    const accept = () => {
      if (session) session.initialized = true;
      res.writeHead(202).end();
    };
    if (initNotifyDelayMs > 0) return void setTimeout(accept, initNotifyDelayMs);
    return accept();
  }
  const sid = req.headers["mcp-session-id"];
  const session = sid ? sessions.get(String(sid)) : undefined;
  if (!session) return rpcError(res, 404, msg.id, "Session not found");
  if (requireInit && !session.initialized) return rpcError(res, 409, msg.id, "initialized notification not accepted");

  if (msg.method === "tools/list") {
    return json(res, 200, { jsonrpc: "2.0", id: msg.id, result: { tools } });
  }
  if (msg.method !== "tools/call") {
    return rpcError(res, 400, msg.id, `unknown method ${msg.method}`);
  }
  const name = msg.params?.name;
  const args = msg.params?.arguments ?? {};
  if (name === "boom") {
    req.socket.destroy();
    return;
  }
  if (name === "crash") {
    req.socket.destroy();
    process.exit(1);
  }
  if (name === "slow") {
    await new Promise((r) => setTimeout(r, Number(args.ms ?? 0)));
  }
  if (name === "navigate") session.url = String(args.url ?? "about:blank");
  const value =
    name === "state"
      ? { pid: process.pid, sessionId: String(sid), url: session.url }
      : { ok: true, pid: process.pid, url: session.url };
  return json(res, 200, {
    jsonrpc: "2.0",
    id: msg.id,
    result: { content: [{ type: "text", text: JSON.stringify(value) }] },
  });
}

function handleGet(req, res) {
  const sid = req.headers["mcp-session-id"];
  if (!sid || !sessions.has(String(sid))) return rpcError(res, 404, null, "Session not found");
  // STUB_SILENT models the case the proxy must survive: headers, one comment,
  // then no traffic at all for the rest of the stream's life.
  const silent = process.env.STUB_SILENT === "1";
  res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
  res.write(silent ? ":\n\n" : `: stub stream ${String(sid).slice(0, 8)}\n\n`);
  // Teardown is keyed on the RESPONSE closing, not the request: IncomingMessage
  // 'close' fires when the request body is done, which is not the end of a
  // client-held stream. Keying on it here would end the stream immediately and
  // make the suite's "held stream" assertion vacuous.
  const keepAlive = silent ? null : setInterval(() => res.write(": keepalive\n\n"), 2000);
  res.on("close", () => {
    if (keepAlive) clearInterval(keepAlive);
  });
}

const server = createServer((req, res) => {
  const path = new URL(req.url ?? "/", "http://x").pathname;
  if (path !== "/mcp") return json(res, 404, { error: "not found" });
  // Test-only observation: expose the presence, never the value, of a leaked credential.
  res.setHeader("x-stub-auth-present", String(Boolean(req.headers.authorization)));
  res.setHeader("x-stub-token-env-present", String(Object.hasOwn(process.env, "MCP_AUTH_TOKEN")));
  if (req.method === "POST") {
    handlePost(req, res).catch(() => {
      if (!res.headersSent) json(res, 500, { error: "internal" });
    });
    return;
  }
  if (req.method === "GET") return handleGet(req, res);
  if (req.method === "DELETE") return json(res, 200, { ok: true });
  return json(res, 405, { error: "method not allowed" });
});

server.listen(port, host, () => {
  const actual = server.address();
  // The proxy discovers the backend port from this exact line.
  process.stderr.write(`Listening on http://${host}:${actual.port}\n`);
});
