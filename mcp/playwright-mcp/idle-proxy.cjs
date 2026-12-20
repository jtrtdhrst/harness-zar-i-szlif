// Playwright MCP idle proxy: serves LISTEN_PORTS, spawns the real MCP server
// on 127.0.0.1:8933 on demand, kills it after IDLE_SECONDS without traffic.
// Session-less clients (Paperclip Apps check: bare tools/list) get a shared
// backend session created on their behalf. Logs to stderr only.
const http = require("http");
const { timingSafeEqual } = require("node:crypto");
const { spawn } = require("child_process");
const sessionUpstreamAgent = new http.Agent({ keepAlive: true });

const IDLE_SECONDS = (() => {
  const v = parseInt(process.env.IDLE_SECONDS || "600", 10);
  return Number.isFinite(v) && v >= 10 ? v : 600; // cannot be disabled, min 10s (tests)
})();
const LISTEN_PORTS = (process.env.LISTEN_PORTS || "8932,8761").split(",").map((s) => Number(s.trim())).filter(Boolean);
// Inactivity deadline for client-facing POST requests (ms). Only POST is
// bounded: it is a request/response exchange and must not hang forever.
// A GET/DELETE is a client-held SSE channel whose only traffic may be an event
// sent much later, so this deadline is deliberately NOT applied to it.
const REQUEST_TIMEOUT_MS = (() => {
  const v = parseInt(process.env.REQUEST_TIMEOUT_MS || "120000", 10);
  return Number.isFinite(v) && v > 0 ? v : 120000;
})();
// Entry point of the real MCP server. Overridable only so the lifecycle
// regression suite can drive a stub backend; the shipped default is unchanged.
const BACKEND_ENTRY = process.env.BACKEND_ENTRY || "/app/cli.js";
// Fail-closed transport authentication. The app must provision a strong,
 // separate token before /healthz can report ready or an MCP request may spawn
 // a browser backend. Keep the secret out of logs and response bodies.
const AUTH_TOKEN = (process.env.MCP_AUTH_TOKEN || "").trim();
const AUTH_EXPECTED = Buffer.from(AUTH_TOKEN, "utf8");
const AUTH_CONFIGURED = AUTH_EXPECTED.length >= 32;
function authorized(header) {
  if (!AUTH_CONFIGURED || typeof header !== "string" || !header.startsWith("Bearer ")) return false;
  const actual = Buffer.from(header.slice("Bearer ".length), "utf8");
  return actual.length === AUTH_EXPECTED.length && timingSafeEqual(actual, AUTH_EXPECTED);
}

// --isolated: one browser process serves every HTTP client and each MCP
// session gets its own in-memory context. Without it each client launches a
// persistent-profile browser at the same user-data dir, so a second client
// fails with "Browser is already in use ... use --isolated". Tradeoff: the
// profile is not persisted across a backend restart (see README).
const BACKEND_ARGS = ["--headless", "--browser", "chromium", "--no-sandbox", "--isolated",
  "--port", "0", "--host", "127.0.0.1", "--allowed-hosts", "*"];

const log = (...a) => console.error("[proxy]", ...a);

let backend = null;      // { child, port } while running
let sharedSid = null;    // backend session for session-less clients
let lastActive = Date.now();
let starting = null;     // queued callbacks while backend boots
let closing = false;
let inFlight = 0;        // MCP requests currently proxied to the backend
let openStreams = 0;     // client-held GET/DELETE channels (SSE)

// A request in flight, or a client-held stream, means the session is in use:
// tearing the backend down underneath it destroys live browser state.
const busy = () => inFlight > 0 || openStreams > 0;

const touch = () => { lastActive = Date.now(); };

function markDead(be, code, sig) {
  // killBackend() detaches the old child before it exits, and a request may
  // already have booted a replacement. Only the CURRENT backend may clear the
  // shared state; a stale child's exit must not erase its successor.
  if (backend !== be) return;
  log(`backend exited code=${code} sig=${sig}`);
  backend = null;
  sharedSid = null;
}

function spawnBackend() {
  // Random port per spawn (--port 0): no EADDRINUSE races with a previous
  // backend that is still shutting down. Port discovered from stderr.
  const env = { ...process.env };
  delete env.MCP_AUTH_TOKEN;
  const child = spawn("node", [BACKEND_ENTRY, ...BACKEND_ARGS], { env, stdio: ["ignore", "pipe", "pipe"] });
  let port = 0;
  const be = { child, get port() { return port; } };
  child.stderr.on("data", (d) => {
    process.stderr.write(`[pw] ${d}`);
    const m = String(d).match(/Listening on http:\/\/[^:]+:(\d+)/);
    if (m) port = Number(m[1]);
  });
  child.on("exit", (c, s) => { if (!closing) markDead(be, c, s); });
  return be;
}

function backendRequest(be, options, body, timeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port: be.port, timeout: timeoutMs, ...options }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on("timeout", () => { req.destroy(new Error("backend timeout")); });
    req.on("error", reject);
    if (body) req.write(body);
    req.end();
  });
}

async function backendInitialize(be) {
  const payload = JSON.stringify({ jsonrpc: "2.0", id: "proxy-shared-init",
    method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "playwright-idle-proxy", version: "1.0.0" } } });
  const r = await backendRequest(be, { method: "POST", path: "/mcp",
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream", "content-length": Buffer.byteLength(payload) } }, payload, 60000);
  const sid = r.headers["mcp-session-id"];
  if (!sid) throw new Error("backend gave no session id");
  // MCP lifecycle: the initialized notification must be accepted before the
  // session serves normal operations. Await it (bounded retries) so a delayed
  // or failed acceptance never publishes the session to waiting requests.
  const n = JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" });
  let lastError = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const nr = await backendRequest(be, { method: "POST", path: "/mcp",
        headers: { "content-type": "application/json", accept: "application/json, text/event-stream", "content-length": Buffer.byteLength(n), "mcp-session-id": sid } }, n, 15000);
      if (nr.status >= 200 && nr.status < 300) return sid;
      lastError = new Error(`initialized notification rejected: HTTP ${nr.status}`);
    } catch (e) {
      lastError = e;
    }
    log(`initialized notification attempt ${attempt} failed: ${lastError.message}`);
    if (attempt < 3) await new Promise((r) => setTimeout(r, 250 * attempt));
  }
  throw lastError;
}

function ensureBackend(cb) {
  if (starting) return starting.push(cb);
  if (backend) {
    if (!backend.port || !sharedSid) return cb(new Error("backend is not ready"));
    return cb(null);
  }
  starting = [cb];
  touch(); // a spawn counts as activity
  const be = spawnBackend();
  backend = be;
  log("spawning backend...");
  const t0 = Date.now();
  const tryInit = async () => {
    if (backend !== be) return done(new Error("backend replaced during boot"));
    if (!be.port) {
      if (Date.now() - t0 > 90000) { killBackend(); return done(new Error("backend boot timeout: no port")); }
      return setTimeout(tryInit, 500);
    }
    try {
      sharedSid = await backendInitialize(be);
      log(`backend ready in ${((Date.now() - t0) / 1000).toFixed(1)}s, shared session ${String(sharedSid).slice(0, 8)}`);
      done(null);
    } catch (e) {
      if (Date.now() - t0 > 90000) { killBackend(); return done(new Error("backend boot timeout: " + e.message)); }
      setTimeout(tryInit, 1000);
    }
  };
  const done = (err) => { const q = starting; starting = null; if (err) { if (backend === be) { backend = null; sharedSid = null; } } q.forEach((f) => f(err)); };
  setTimeout(tryInit, 1500);
}

function killBackend() {
  const be = backend;
  backend = null;
  sharedSid = null;
  if (be) {
    // SIGTERM now, SIGKILL after grace; the handle is retained so a lingerer
    // can still be reaped (no orphaned browsers holding resources).
    try { be.child.kill("SIGTERM"); } catch {}
    setTimeout(() => { try { be.child.kill("SIGKILL"); } catch {} }, 10000).unref();
  }
}

function relay(clientRes, bRes, stripSession) {
  const h = { ...bRes.headers };
  delete h["connection"]; delete h["transfer-encoding"];
  if (stripSession) delete h["mcp-session-id"];
  clientRes.writeHead(bRes.status, h);
  clientRes.end(bRes.body);
}

async function handleMcp(clientReq, clientRes, chunks) {
  const bodyRaw = Buffer.concat(chunks).toString();
  let msg = null;
  try { msg = JSON.parse(bodyRaw); } catch { clientRes.writeHead(400).end('{"error":"bad json"}'); return; }
  const sid = clientReq.headers["mcp-session-id"];
  const isInit = msg && msg.method === "initialize";
  if (isInit || sid) {
    // transparent: client owns the session
    ensureBackend((err) => {
      if (err || !backend) { clientRes.writeHead(502).end('{"error":"backend unavailable"}'); return; }
      const be = backend;
      const headers = { ...clientReq.headers, host: `127.0.0.1:${be.port}` };
      delete headers["connection"];
      delete headers["content-length"];
      // Consume transport authentication at the proxy trust boundary only.
      delete headers.authorization;
      delete headers["proxy-authorization"];
      inFlight++;
      let released = false;
      const release = () => { if (released) return; released = true; inFlight--; };
      const proxy = http.request({ host: "127.0.0.1", port: be.port, method: "POST", path: "/mcp", headers, agent: sessionUpstreamAgent, timeout: REQUEST_TIMEOUT_MS },
        (bRes) => {
          const h = { ...bRes.headers };
          delete h["connection"]; delete h["transfer-encoding"];
          clientRes.writeHead(bRes.statusCode, h);
          bRes.on("end", release);
          bRes.on("close", release);
          bRes.pipe(clientRes);
        });
      proxy.on("timeout", () => { proxy.destroy(); release(); if (!clientRes.headersSent) clientRes.writeHead(504).end('{"error":"backend timeout"}'); });
      // A single failed call is isolated to that call: killing the backend here
      // would erase every other client's live browser session and force a fresh
      // process (fresh context = about:blank) on the next request. If the
      // backend actually died, its exit handler clears `backend` and the next
      // request respawns it.
      proxy.on("error", (e) => {
        release();
        log(`backend request failed: ${e.message}`);
        if (!clientRes.headersSent) clientRes.writeHead(502).end('{"error":"backend unavailable"}');
        else clientRes.end();
      });
      clientRes.on("close", release);
      proxy.end(bodyRaw);
    });
    return;
  }
  // session-less: use shared backend session
  ensureBackend(async (err) => {
    if (err || !sharedSid) { clientRes.writeHead(502).end('{"error":"backend unavailable"}'); return; }
    inFlight++;
    try {
      if (!backend) { clientRes.writeHead(502).end('{"error":"backend unavailable"}'); return; }
      const bRes = await backendRequest(backend, { method: "POST", path: "/mcp",
        headers: { "content-type": "application/json", accept: "application/json, text/event-stream", "mcp-session-id": sharedSid } }, bodyRaw, REQUEST_TIMEOUT_MS);
      relay(clientRes, bRes, true);
    } catch (e) {
      // Same isolation rule as above: one failed shared-session request must
      // not tear down the backend for every other client.
      log(`shared tools request failed: ${e.message}`);
      if (!clientRes.headersSent) clientRes.writeHead(502).end('{"error":"backend unavailable"}');
      else clientRes.end();
    } finally {
      inFlight--;
    }
  });
}

function handler(clientReq, clientRes) {
  const url = new URL(clientReq.url || "/", "http://x");
  if (url.pathname === "/healthz") {
    clientRes.writeHead(AUTH_CONFIGURED ? 200 : 503, { "content-type": "application/json" });
    clientRes.end(JSON.stringify({ ok: AUTH_CONFIGURED, backend: !!backend, idleSeconds: Math.round((Date.now() - lastActive) / 1000), inFlight, openStreams }));
    return;
  }
  if (url.pathname !== "/mcp") { clientRes.writeHead(404).end('{"error":"not found"}'); return; }
  if (!authorized(clientReq.headers.authorization)) {
    clientRes.writeHead(401, { "content-type": "application/json", "cache-control": "no-store" });
    clientRes.end('{"error":"unauthorized"}');
    return;
  }
  if (clientReq.method === "POST") {
    touch(); // only real MCP traffic keeps the backend alive
    const chunks = [];
    let size = 0;
    clientReq.on("data", (c) => { size += c.length; if (size > 10 * 1024 * 1024) clientReq.destroy(); else chunks.push(c); });
    clientReq.on("end", () => handleMcp(clientReq, clientRes, chunks));
    return;
  }
  if (clientReq.method === "GET" || clientReq.method === "DELETE") {
    const sid = clientReq.headers["mcp-session-id"];
    if (!sid) { clientRes.writeHead(404).end('{"error":"unknown session"}'); return; }
    touch(); // an SSE channel held by a client is live session traffic
    ensureBackend((err) => {
      if (err || !backend) { clientRes.writeHead(502).end('{"error":"backend unavailable"}'); return; }
      const be = backend;
      openStreams++;
      let released = false;
      const release = () => { if (released) return; released = true; openStreams--; };
      const proxy = http.request({ host: "127.0.0.1", port: be.port, method: clientReq.method, path: "/mcp",
        // No `timeout` here on purpose. A GET stream is client-held and may stay
        // silent for as long as the server has no event to send; imposing the
        // POST deadline on it severed live event channels and dropped
        // `openStreams` to 0, which then let the idle watcher kill a backend
        // whose browser context was still in use.
        headers: (() => {
          const headers = { ...clientReq.headers, host: `127.0.0.1:${be.port}`, connection: "close" };
          delete headers.authorization;
          delete headers["proxy-authorization"];
          return headers;
        })() },
        (bRes) => {
          const h = { ...bRes.headers }; delete h["connection"]; delete h["transfer-encoding"];
          clientRes.writeHead(bRes.statusCode, h);
          bRes.on("data", touch);
          bRes.on("end", release);
          bRes.on("close", release);
          bRes.pipe(clientRes);
        });
      proxy.on("error", () => { release(); if (!clientRes.headersSent) clientRes.writeHead(502).end(); else clientRes.end(); });
      clientRes.on("close", release);
      proxy.end();
    });
    return;
  }
  clientRes.writeHead(405).end('{"error":"method not allowed"}');
}

for (const p of LISTEN_PORTS) {
  http.createServer(handler).listen(p, "0.0.0.0", () => log(`listening on :${p}/mcp (idle ${IDLE_SECONDS}s)`));
}

// idle watcher: kill ONLY the backend (proxy stays, respawns on demand).
// Never while a request is in flight or a client holds a stream: that would
// terminate a live MCP session and reset its browser context to about:blank.
setInterval(() => {
  if (closing || !backend || busy()) return;
  const idle = (Date.now() - lastActive) / 1000;
  if (idle > IDLE_SECONDS) {
    log(`idle ${Math.round(idle)}s > ${IDLE_SECONDS}s, stopping backend`);
    killBackend();
  }
}, 5000).unref();

function shutdown(sig) {
  if (closing) return;
  closing = true;
  log(`received ${sig}`);
  killBackend();
  setTimeout(() => process.exit(0), 500).unref();
}
process.on("SIGTERM", () => shutdown("SIGTERM"));
process.on("SIGINT", () => shutdown("SIGINT"));
