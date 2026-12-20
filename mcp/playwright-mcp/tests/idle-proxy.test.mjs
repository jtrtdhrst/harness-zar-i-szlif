// Regression suite for mcp/playwright-mcp/idle-proxy.cjs.
//
// The reported production failure class was: a single failed MCP call (or an
// idle tick landing on a live session) tore the whole backend down, so the
// next call re-initialized a fresh process with a fresh browser context —
// observed as "Session not found" / "transport session expired" and a page
// reset to about:blank. These tests drive the real proxy against a stub
// streamable-HTTP backend that models a per-session browser context and a
// backend process identity (pid).
//
// PROXY_FILE lets the suite be pointed at a candidate copy of the proxy for
// before/after evidence; the committed default is the shipped file.
import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { createServer, request } from "node:http";
import { once } from "node:events";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { mkdtempSync, readFileSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";

const here = dirname(fileURLToPath(import.meta.url));
const PROXY_FILE = process.env.PROXY_FILE || join(here, "..", "idle-proxy.cjs");
const STUB = join(here, "fixtures", "stub-mcp-backend.mjs");
const TEST_TOKEN = "playwright-fixture-" + "x".repeat(48);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(predicate, { timeout = 30000, interval = 100, what = "condition" } = {}) {
  const deadline = Date.now() + timeout;
  for (;;) {
    if (await predicate()) return;
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`);
    await sleep(interval);
  }
}

async function freePort() {
  const srv = createServer();
  srv.listen(0, "127.0.0.1");
  await once(srv, "listening");
  const { port } = srv.address();
  srv.close();
  await once(srv, "close");
  return port;
}

async function startProxy({ idleSeconds = 600, requestTimeoutMs, stubSilent = false, authToken = TEST_TOKEN, rejectClosedToolList = false, requireInit = false, initNotifyDelayMs, initNotifyFail, sigtermHoldMs } = {}) {
  const port = await freePort();
  const dir = mkdtempSync(join(tmpdir(), "pw-proxy-"));
  const startsFile = join(dir, "backend-starts.log");
  const sigtermReleaseFile = join(dir, "sigterm-release");
  const proxy = spawn(process.execPath, [PROXY_FILE], {
    env: {
      ...process.env,
      IDLE_SECONDS: String(idleSeconds),
      MCP_AUTH_TOKEN: authToken,
      LISTEN_PORTS: String(port),
      BACKEND_ENTRY: STUB,
      STUB_STARTS_FILE: startsFile,
      ...(requestTimeoutMs ? { REQUEST_TIMEOUT_MS: String(requestTimeoutMs) } : {}),
      ...(stubSilent ? { STUB_SILENT: "1" } : {}),
      ...(rejectClosedToolList ? { STUB_REJECT_CLOSED_TOOL_LIST: "1" } : {}),
      ...(requireInit ? { STUB_REQUIRE_INIT: "1" } : {}),
      ...(initNotifyDelayMs ? { STUB_INIT_NOTIFY_DELAY_MS: String(initNotifyDelayMs) } : {}),
      ...(initNotifyFail ? { STUB_INIT_NOTIFY_FAIL: String(initNotifyFail) } : {}),
      ...(sigtermHoldMs ? { STUB_SIGTERM_HOLD_MS: String(sigtermHoldMs), STUB_SIGTERM_RELEASE_FILE: sigtermReleaseFile } : {}),
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let stderr = "";
  proxy.stderr.on("data", (d) => { stderr += String(d); });
  proxy.stdout.on("data", (d) => { stderr += String(d); });

  const deadline = Date.now() + 15000;
  for (;;) {
    try {
      const h = await jsonRequest(port, { method: "GET", path: "/healthz" });
      if (h.status === (authToken.length >= 32 ? 200 : 503)) break;
    } catch {
      /* not listening yet */
    }
    if (Date.now() > deadline) throw new Error(`proxy did not start:\n${stderr}`);
    await sleep(100);
  }
  return {
    port,
    stderr: () => stderr,
    starts: () => (existsSync(startsFile) ? readFileSync(startsFile, "utf8").trim().split("\n").filter(Boolean) : []),
    releaseSigterm: () => writeFileSync(sigtermReleaseFile, "release\n"),
    async stop() {
      writeFileSync(sigtermReleaseFile, "release\n"); // never leave a held stub behind
      proxy.kill("SIGTERM");
      await Promise.race([once(proxy, "exit"), sleep(3000)]);
      try { proxy.kill("SIGKILL"); } catch { /* already gone */ }
    },
  };
}

function jsonRequest(port, { method = "POST", path = "/mcp", headers = {}, body, timeout = 90000 }) {
  return new Promise((resolve, reject) => {
    const effectiveHeaders = path === "/mcp" ? { authorization: "Bearer " + TEST_TOKEN, ...headers } : headers;
    const req = request({ host: "127.0.0.1", port, method, path, headers: effectiveHeaders, timeout, agent: false }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const raw = Buffer.concat(chunks).toString("utf8");
        let parsed = null;
        try { parsed = JSON.parse(raw); } catch { /* SSE or empty */ }
        resolve({ status: res.statusCode, headers: res.headers, raw, json: parsed });
      });
    });
    req.on("timeout", () => req.destroy(new Error("client timeout")));
    req.on("error", reject);
    if (body !== undefined) req.write(JSON.stringify(body));
    req.end();
  });
}

const mcp = (port, { sid, method, params, id = 1, timeout } = {}) =>
  jsonRequest(port, {
    timeout,
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      ...(sid ? { "mcp-session-id": sid } : {}),
    },
    body: { jsonrpc: "2.0", id, method, ...(params ? { params } : {}) },
  });

async function initialize(port) {
  const res = await mcp(port, {
    method: "initialize",
    params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "proxy-test", version: "1" } },
  });
  assert.equal(res.status, 200, `initialize failed: ${res.status} ${res.raw}`);
  const sid = res.headers["mcp-session-id"];
  assert.ok(sid, "initialize returned no mcp-session-id");
  await mcp(port, { method: "notifications/initialized", id: undefined, sid }).catch(() => {});
  return String(sid);
}

const toolCall = (port, sid, name, args = {}, timeout) =>
  mcp(port, { sid, method: "tools/call", params: { name, arguments: args }, timeout });

/** Parsed tool payload, or a descriptive failure. */
function payload(res, name) {
  assert.equal(res.status, 200, `${name} failed: ${res.status} ${res.raw.slice(0, 200)}`);
  const text = res.json?.result?.content?.[0]?.text;
  assert.ok(text, `${name} returned no content: ${res.raw.slice(0, 200)}`);
  return JSON.parse(text);
}

test("sequential calls keep one backend process and one browser state", async () => {
  const p = await startProxy();
  try {
    const sid = await initialize(p.port);
    const before = payload(await toolCall(p.port, sid, "state"), "state");
    assert.equal(before.url, "about:blank");
    await toolCall(p.port, sid, "navigate", { url: "http://example.test/page-a" });
    const after = payload(await toolCall(p.port, sid, "state"), "state");
    assert.equal(after.pid, before.pid, "backend process changed between two successful calls");
    assert.equal(after.url, "http://example.test/page-a", "browser state was lost between calls");
    assert.equal(p.starts().length, 1, "backend was spawned more than once");
  } finally {
    await p.stop();
  }
});

test("concurrent cold-start initialize requests wait for the shared backend to be ready", async () => {
  const p = await startProxy();
  try {
    const initializeRequest = () => mcp(p.port, {
      method: "initialize",
      params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "cold-start-race", version: "1" } },
    });
    const [first, second] = await Promise.all([initializeRequest(), initializeRequest()]);
    assert.equal(first.status, 200, `first initialize failed: ${first.status} ${first.raw}`);
    assert.equal(second.status, 200, `second initialize failed: ${second.status} ${second.raw}`);
    assert.ok(first.headers["mcp-session-id"]);
    assert.ok(second.headers["mcp-session-id"]);
    assert.notEqual(first.headers["mcp-session-id"], second.headers["mcp-session-id"]);
    assert.equal(p.starts().length, 1, "concurrent initialize spawned more than one backend");
  } finally {
    await p.stop();
  }
});

test("one failed call does not reset the session or the browser context", async () => {
  const p = await startProxy();
  try {
    const sid = await initialize(p.port);
    await toolCall(p.port, sid, "navigate", { url: "http://example.test/keep-me" });
    const before = payload(await toolCall(p.port, sid, "state"), "state");

    // Transport-level failure on a single call (socket dropped mid-request).
    const boom = await toolCall(p.port, sid, "boom").catch((e) => ({ status: 0, raw: String(e) }));
    assert.ok(boom.status === 502 || boom.status === 0, `unexpected boom response: ${boom.status}`);

    const after = await toolCall(p.port, sid, "state");
    assert.equal(after.status, 200, `session was destroyed by one failed call: ${after.status} ${after.raw.slice(0, 160)}`);
    const state = payload(after, "state");
    assert.equal(state.pid, before.pid, "backend process was replaced after a single failed call");
    assert.equal(state.url, "http://example.test/keep-me", "browser context was reset to about:blank by an unrelated failure");
    assert.equal(p.starts().length, 1, "backend was respawned after a single failed call");
  } finally {
    await p.stop();
  }
});

test("one failed shared-session call does not reset the shared session", async () => {
  const p = await startProxy();
  try {
    await jsonRequest(p.port, {
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: { jsonrpc: "2.0", id: 1, method: "tools/list" },
    });
    const before = payload(
      await jsonRequest(p.port, {
        headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
        body: { jsonrpc: "2.0", id: 2, method: "tools/call", params: { name: "navigate", arguments: { url: "http://example.test/shared" } } },
      }),
      "shared navigate",
    );
    const boom = await jsonRequest(p.port, {
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: { jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "boom", arguments: {} } },
    }).catch((e) => ({ status: 0, raw: String(e) }));
    assert.ok(boom.status === 502 || boom.status === 0, `unexpected boom response: ${boom.status}`);

    const afterRes = await jsonRequest(p.port, {
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: { jsonrpc: "2.0", id: 4, method: "tools/call", params: { name: "state", arguments: {} } },
    });
    assert.equal(afterRes.status, 200, `shared session was destroyed by one failed call: ${afterRes.status}`);
    const state = payload(afterRes, "shared state");
    assert.equal(state.pid, before.pid, "backend process was replaced after a single failed shared-session call");
    assert.equal(state.url, "http://example.test/shared", "shared browser context was lost after an unrelated failure");
  } finally {
    await p.stop();
  }
});

// Session-less helper: a bare tools/list, exactly what Paperclip's app check sends.
const sessionLess = (port, { method = "tools/list", id = 1 } = {}) =>
  jsonRequest(port, {
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
    body: { jsonrpc: "2.0", id, method },
  });

// Session-less tools/call, served by the shared backend session.
const sharedCall = (port, name, args = {}) =>
  jsonRequest(port, {
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
    body: { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } },
  });

const health = async (port) => (await jsonRequest(port, { method: "GET", path: "/healthz" })).json;

test("the first session-less request waits for the initialized notification to be accepted", async () => {
  // MCP 2025-06-18 lifecycle: the shared session is not usable before the
  // backend accepted notifications/initialized. The proxy used to send that
  // notification fire-and-forget, so a slow backend answered the first
  // tools/list with 409.
  const p = await startProxy({ requireInit: true, initNotifyDelayMs: 350 });
  try {
    const res = await sessionLess(p.port);
    assert.equal(res.status, 200, `first session-less call raced the initialized notification: ${res.status} ${res.raw.slice(0, 160)}`);
    assert.ok(Array.isArray(res.json?.result?.tools), "tools/list returned no tool list");
    assert.equal(p.starts().length, 1, "the shared backend was spawned more than once");
  } finally {
    await p.stop();
  }
});

test("concurrent session-less requests all wait for one shared initialization", async () => {
  const p = await startProxy({ requireInit: true, initNotifyDelayMs: 350 });
  try {
    const replies = await Promise.all([1, 2, 3, 4].map((id) => sessionLess(p.port, { id })));
    replies.forEach((r, i) => assert.equal(r.status, 200, `concurrent request ${i + 1} failed: ${r.status} ${r.raw.slice(0, 160)}`));
    assert.equal(p.starts().length, 1, "concurrent session-less requests spawned more than one backend");
  } finally {
    await p.stop();
  }
});

test("a rejected initialized notification is retried and never serves the session early", async () => {
  const p = await startProxy({ requireInit: true, initNotifyFail: 1 });
  try {
    const res = await sessionLess(p.port);
    assert.equal(res.status, 200, `no recovery after a rejected initialized notification: ${res.status} ${res.raw.slice(0, 160)}`);
    assert.equal(p.starts().length, 1, "recovery spawned a second backend");
    const again = await sessionLess(p.port, { id: 2 });
    assert.equal(again.status, 200, `session unusable after recovery: ${again.status}`);
  } finally {
    await p.stop();
  }
});

test("idle ticks never kill the backend under an in-flight call", async () => {
  const p = await startProxy({ idleSeconds: 10 });
  try {
    const sid = await initialize(p.port);
    const before = payload(await toolCall(p.port, sid, "state"), "state");
    // 18s call against a 10s idle window: the old watcher killed mid-request.
    const slow = await toolCall(p.port, sid, "slow", { ms: 18000 }, 60000);
    assert.equal(slow.status, 200, `in-flight call was terminated by the idle watcher: ${slow.status} ${slow.raw.slice(0, 160)}`);
    const after = payload(await toolCall(p.port, sid, "state"), "state");
    assert.equal(after.pid, before.pid, "backend was replaced during an in-flight call");
    assert.equal(p.starts().length, 1, "backend respawned during an in-flight call");
  } finally {
    await p.stop();
  }
});

test("a held SSE stream counts as live traffic", async () => {
  const p = await startProxy({ idleSeconds: 10 });
  try {
    const sid = await initialize(p.port);
    const before = payload(await toolCall(p.port, sid, "state"), "state");
    const stream = request(
      { host: "127.0.0.1", port: p.port, method: "GET", path: "/mcp", headers: { accept: "text/event-stream", "mcp-session-id": sid, authorization: "Bearer " + TEST_TOKEN }, agent: false },
      (res) => { res.on("data", () => {}); },
    );
    stream.on("error", () => {});
    stream.end();
    await sleep(16000); // longer than the 10s idle window
    const after = await toolCall(p.port, sid, "state");
    assert.equal(after.status, 200, `held stream was not treated as activity: ${after.status} ${after.raw.slice(0, 160)}`);
    const state = payload(after, "state");
    assert.equal(state.pid, before.pid, "backend was killed while a client held a stream");
    stream.destroy();
  } finally {
    await p.stop();
  }
});

test("a SILENT client-held stream is not severed by the POST request timeout", async () => {
  // D1 regression: the proxy used to apply the POST inactivity deadline to the
  // transparent GET path, so a held SSE channel carrying no traffic (normal:
  // the server has no event yet) was destroyed after the deadline. openStreams
  // then dropped to 0 and the idle watcher could kill a backend whose browser
  // context was still live.
  const p = await startProxy({ idleSeconds: 10, requestTimeoutMs: 3000, stubSilent: true });
  try {
    const sid = await initialize(p.port);
    const before = payload(await toolCall(p.port, sid, "state"), "state");

    let ended = false;
    let status = null;
    const stream = request(
      { host: "127.0.0.1", port: p.port, method: "GET", path: "/mcp", headers: { accept: "text/event-stream", "mcp-session-id": sid, authorization: "Bearer " + TEST_TOKEN }, agent: false },
      (res) => {
        status = res.statusCode;
        res.on("data", () => {});
        res.on("end", () => { ended = true; });
        res.on("close", () => { ended = true; });
      },
    );
    stream.on("error", () => { ended = true; });
    stream.end();
    await once(stream, "response");
    assert.equal(status, 200, "the transparent GET stream was not established");

    await sleep(8000); // > 2x the configured 3000 ms POST deadline
    assert.equal(ended, false, "a silent client-held SSE channel was severed by the proxy's request timeout");

    const h = await jsonRequest(p.port, { method: "GET", path: "/healthz" });
    assert.equal(h.status, 200);
    assert.equal(h.json.openStreams, 1, "a held silent stream must still count as an open stream");
    assert.equal(h.json.backend, true, "the backend was stopped while a client held a stream");

    const after = payload(await toolCall(p.port, sid, "state"), "state");
    assert.equal(after.pid, before.pid, "backend process changed while a client held a silent stream");
    stream.destroy();
  } finally {
    await p.stop();
  }
});

test("negative control: the POST request timeout still bounds a slow call", async () => {
  // The D1 fix must not disable request deadlines wholesale: a slow POST is
  // still a hung call and still returns 504 at the configured deadline.
  const p = await startProxy({ requestTimeoutMs: 1500 });
  try {
    const sid = await initialize(p.port);
    const slow = await toolCall(p.port, sid, "slow", { ms: 8000 }, 30000).catch((e) => ({ status: 0, raw: String(e) }));
    assert.equal(slow.status, 504, `a hung POST was not bounded by REQUEST_TIMEOUT_MS: ${slow.status} ${String(slow.raw).slice(0, 160)}`);
  } finally {
    await p.stop();
  }
});

test("negative control: a genuinely idle backend is still stopped", async () => {
  const p = await startProxy({ idleSeconds: 10 });
  try {
    await initialize(p.port);
    await sleep(18000); // no traffic at all
    const h = await jsonRequest(p.port, { method: "GET", path: "/healthz" });
    assert.equal(h.status, 200);
    assert.equal(h.json.backend, false, "idle backend was not stopped; the idle policy was disabled instead of made safe");
    // Diagnostics are additive; assert them only when the proxy exposes them.
    if ("inFlight" in h.json) assert.equal(h.json.inFlight, 0);
    if ("openStreams" in h.json) assert.equal(h.json.openStreams, 0);
  } finally {
    await p.stop();
  }
});


test("valid proxy token is never forwarded to browser backend on POST, GET or DELETE", async () => {
  const p = await startProxy();
  try {
    const init = await mcp(p.port, {
      method: "initialize",
      params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "auth-boundary-fixture", version: "1" } },
    });
    assert.equal(init.status, 200);
    assert.equal(init.headers["x-stub-auth-present"], "false", "POST forwarded the Bearer secret");
    assert.equal(init.headers["x-stub-token-env-present"], "false", "backend inherited MCP_AUTH_TOKEN");
    const sid = init.headers["mcp-session-id"];
    assert.ok(sid);
    const listing = await mcp(p.port, { sid, method: "tools/list" });
    assert.equal(listing.status, 200);
    assert.equal(listing.headers["x-stub-auth-present"], "false", "POST with session leaked secret");
    const get = await new Promise((resolve, reject) => {
      const req = request({ host: "127.0.0.1", port: p.port, method: "GET", path: "/mcp",
        headers: { authorization: "Bearer " + TEST_TOKEN, "mcp-session-id": sid, accept: "text/event-stream" }, agent: false },
        (res) => { const observation = { status: res.statusCode, exposed: res.headers["x-stub-auth-present"] }; res.destroy(); resolve(observation); });
      req.on("error", reject);
      req.end();
    });
    assert.equal(get.status, 200);
    assert.equal(get.exposed, "false", "GET stream leaked the Bearer secret");
    const del = await jsonRequest(p.port, { method: "DELETE", headers: { "mcp-session-id": sid } });
    assert.equal(del.status, 200);
    assert.equal(del.headers["x-stub-auth-present"], "false", "DELETE leaked the Bearer secret");
  } finally { await p.stop(); }
});

test("missing, malformed or incorrect token cannot start a browser backend", async () => {
  const p = await startProxy();
  try {
    const body = { jsonrpc: "2.0", id: 99, method: "tools/list", params: {} };
    for (const authorization of ["", "Bearer wrong", "Basic " + TEST_TOKEN]) {
      const reply = await jsonRequest(p.port, { body, headers: { authorization } });
      assert.equal(reply.status, 401);
      assert.equal(reply.json.error, "unauthorized");
      assert.equal(p.starts().length, 0);
    }
    const ready = await jsonRequest(p.port, { method: "GET", path: "/healthz" });
    assert.equal(ready.status, 200);
  } finally { await p.stop(); }
});

test("missing server-side token fails health and HTTP authorization closed", async () => {
  const p = await startProxy({ authToken: "" });
  try {
    const ready = await jsonRequest(p.port, { method: "GET", path: "/healthz" });
    assert.equal(ready.status, 503);
    assert.equal(ready.json.ok, false);
    const response = await jsonRequest(p.port, { body: { jsonrpc: "2.0", id: 1, method: "tools/list" } });
    assert.equal(response.status, 401);
    assert.equal(p.starts().length, 0);
  } finally { await p.stop(); }
});

test("sessionful tools/list calls reject closed upstream transport across client connections", async () => {
  const p = await startProxy({ rejectClosedToolList: true });
  try {
    const sid = await initialize(p.port);
    const before = payload(await toolCall(p.port, sid, "state"), "state");
    for (let id = 1; id <= 8; id++) {
      const r = await mcp(p.port, { sid, method: "tools/list", id });
      assert.equal(r.status, 200, "tools/list failed after client connection " + id + ": " + r.raw);
      assert.ok(Array.isArray(r.json?.result?.tools), "tools/list returned no tool list");
    }
    const after = payload(await toolCall(p.port, sid, "state"), "state");
    assert.equal(after.pid, before.pid, "backend process changed between sessionful tools/list calls");
    assert.equal(p.starts().length, 1, "the backend was unnecessarily restarted");
  } finally {
    await p.stop();
  }
});

// ZARI-637: killBackend() detaches the old child and SIGTERMs it, but a new
// request can boot a replacement before that child exits. The old child's exit
// handler used to clear `backend`/`sharedSid` unconditionally, erasing the
// live replacement: health reported backend=false and the next call spawned a
// third process. The stub holds SIGTERM until the test releases it.
test("a replaced backend's delayed exit does not clear the replacement session", async () => {
  const p = await startProxy({ idleSeconds: 10, sigtermHoldMs: 30000 });
  try {
    const first = payload(await sharedCall(p.port, "state"), "first state");
    await waitFor(async () => (await health(p.port)).backend === false, { timeout: 25000, what: "the idle watcher to stop the first backend" });

    const replacement = payload(await sharedCall(p.port, "state"), "replacement state");
    assert.notEqual(replacement.pid, first.pid, "no replacement backend was started");
    assert.equal(p.starts().length, 2);

    p.releaseSigterm(); // the detached child now finishes exiting
    await sleep(500);

    assert.equal((await health(p.port)).backend, true, "the stale child's exit cleared the replacement backend");
    const after = payload(await sharedCall(p.port, "state"), "state after the stale exit");
    assert.equal(after.pid, replacement.pid, "the replacement was discarded after the stale child exited");
    assert.equal(p.starts().length, 2, "the stale child's exit caused an extra backend spawn");

    // Client-owned sessions keep working on the replacement too.
    const sid = await initialize(p.port);
    const clientOwned = payload(await toolCall(p.port, sid, "state"), "client-owned state");
    assert.equal(clientOwned.pid, replacement.pid, "a client-owned session landed on a different backend");
    assert.equal(p.starts().length, 2);
  } finally {
    await p.stop();
  }
});

test("a replaced backend's exit during the replacement boot does not fail the waiting request", async () => {
  const p = await startProxy({ idleSeconds: 10, sigtermHoldMs: 30000 });
  try {
    const first = payload(await sharedCall(p.port, "state"), "first state");
    await waitFor(async () => (await health(p.port)).backend === false, { timeout: 25000, what: "the idle watcher to stop the first backend" });

    const pending = sharedCall(p.port, "state");
    // The replacement process has started but is still initializing (the proxy
    // waits 1.5s before its first init attempt), so releasing the old child
    // here deterministically lands its exit inside the boot window.
    await waitFor(() => p.starts().length === 2, { what: "the replacement backend process to start" });
    p.releaseSigterm();

    const res = await pending;
    assert.equal(res.status, 200, `the waiting request failed after the stale exit: ${res.status} ${res.raw.slice(0, 160)}`);
    const replacement = payload(res, "replacement state");
    assert.notEqual(replacement.pid, first.pid);
    assert.equal((await health(p.port)).backend, true);
    assert.equal(p.starts().length, 2, "the stale exit spawned another backend");
  } finally {
    await p.stop();
  }
});

test("a current backend failure still clears state and recovers", async () => {
  const p = await startProxy();
  try {
    const first = payload(await sharedCall(p.port, "state"), "first state");
    await sharedCall(p.port, "crash").catch(() => {});
    await waitFor(async () => (await health(p.port)).backend === false, { timeout: 10000, what: "the crashed backend to be cleared" });

    const after = payload(await sharedCall(p.port, "state"), "recovered state");
    assert.notEqual(after.pid, first.pid, "recovery reused the dead backend");
    assert.equal(p.starts().length, 2, "recovery spawned more than one replacement");
  } finally {
    await p.stop();
  }
});
