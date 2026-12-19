// Queue/lifecycle regression for the Emailens MCP bridge.
//
// A timed-out mcpRequest must never be dispatched to the stdio child later:
// the caller already received an error and the request may be a tool call with
// side effects. An in-flight timeout or a child exit must fail the pending and
// queued work, and the next request must recover on a fresh child. A local fake
// stdio backend records what was really dispatched; no credential, network
// access or real Emailens server is used.
import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import net from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const BRIDGE = join(root, "bridge.mjs");
const FAKE_BACKEND = join(here, "fixtures", "fake-backend.mjs");
const TOKEN = "local-test-token";
const REQUEST_TIMEOUT_MS = 300;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(predicate, label, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await predicate()) return;
    await sleep(20);
  }
  throw new Error(`timed out waiting for ${label}`);
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function startBridge() {
  const dir = mkdtempSync(join(tmpdir(), "emailens-bridge-"));
  const logPath = join(dir, "backend.log");
  const port = await freePort();
  const child = spawn(process.execPath, [BRIDGE], {
    cwd: root,
    env: {
      ...process.env,
      EMAILENS_BRIDGE_TOKEN: TOKEN,
      PORT: String(port),
      IDLE_SECONDS: "10",
      EMAILENS_ENTRY: FAKE_BACKEND,
      FAKE_BACKEND_LOG: logPath,
      MCP_REQUEST_TIMEOUT_MS: String(REQUEST_TIMEOUT_MS),
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let stderr = "";
  let exited = null;
  child.stderr.on("data", (d) => { stderr += d; });
  child.on("exit", (code, signal) => { exited = { code, signal }; });
  const health = async () => {
    try {
      return (await fetch(`http://127.0.0.1:${port}/healthz`)).ok;
    } catch {
      return false;
    }
  };
  try {
    await waitFor(() => health(), "bridge /healthz", 30000);
    const transport = new StreamableHTTPClientTransport(
      new URL(`http://127.0.0.1:${port}/mcp`),
      { requestInit: { headers: { authorization: `Bearer ${TOKEN}` } } },
    );
    const client = new Client({ name: "emailens-bridge-test", version: "0.0.0" });
    await client.connect(transport);
    const calls = () => {
      if (!existsSync(logPath)) return [];
      return readFileSync(logPath, "utf8").split("\n").filter(Boolean)
        .map((line) => JSON.parse(line))
        .filter((entry) => entry.method === "tools/call");
    };
    const stop = async () => {
      try { await client.close(); } catch {}
      child.kill("SIGTERM");
      await Promise.race([
        new Promise((resolve) => child.once("exit", resolve)),
        sleep(5000),
      ]);
    };
    return { client, calls, stop, stderr: () => stderr };
  } catch (err) {
    child.kill("SIGKILL");
    await Promise.race([
      new Promise((resolve) => child.once("exit", resolve)),
      sleep(5000),
    ]);
    throw new Error(
      `${err.message}; bridge exit=${JSON.stringify(exited)} stderr=${stderr.slice(-2000)}`);
  }
}

const tool = (bridge, name, args) => bridge.client.callTool({ name, arguments: args });

test("in-flight timeout fails queued work and a later request recovers", async () => {
  const bridge = await startBridge();
  try {
    const hung = tool(bridge, "delay", { ms: 5000, marker: "hung" });
    await waitFor(() => bridge.calls().some((c) => c.marker === "hung"), "hung call dispatch");
    const queued = tool(bridge, "echo", { marker: "queued" });
    await assert.rejects(hung, /timeout/i);
    await assert.rejects(queued, /timeout|backend/i);
    await sleep(300);
    assert.deepEqual(bridge.calls().map((c) => c.marker), ["hung"]);
    const recovered = await tool(bridge, "echo", { marker: "recovered" });
    assert.equal(recovered.content[0].text, "echo:recovered");
  } finally {
    await bridge.stop();
  }
});

test("child exit fails pending and queued requests; the next request recovers", async () => {
  const bridge = await startBridge();
  try {
    const crashing = tool(bridge, "crash", { ms: 400, marker: "crash" });
    await waitFor(() => bridge.calls().some((c) => c.marker === "crash"), "crash call dispatch");
    const queued = tool(bridge, "echo", { marker: "queued-at-exit" });
    await assert.rejects(crashing, /backend/i);
    await assert.rejects(queued, /backend/i);
    const recovered = await tool(bridge, "echo", { marker: "recovered" });
    assert.equal(recovered.content[0].text, "echo:recovered");
    assert.deepEqual(bridge.calls().map((c) => c.marker), ["crash", "recovered"]);
  } finally {
    await bridge.stop();
  }
});

test("late response from a timed-out child cannot satisfy a later request", async () => {
  const bridge = await startBridge();
  try {
    const late = tool(bridge, "late", { ms: 800, marker: "late" });
    await waitFor(() => bridge.calls().some((c) => c.marker === "late"), "late call dispatch");
    await assert.rejects(late, /timeout/i);
    // This is pending when the old child answers at ~800ms; the answer must be
    // dropped by request id instead of completing this call.
    const recovered = await tool(bridge, "echo", { marker: "after-late" });
    assert.equal(recovered.content[0].text, "echo:after-late");
    await sleep(800);
    assert.deepEqual(bridge.calls().map((c) => c.marker), ["late", "after-late"]);
  } finally {
    await bridge.stop();
  }
});

test("healthy backend preserves FIFO ordering and read paths", async () => {
  const bridge = await startBridge();
  try {
    const tools = await bridge.client.listTools();
    assert.ok(tools.tools.some((t) => t.name === "echo"));
    const markers = ["m0", "m1", "m2", "m3", "m4"];
    const results = await Promise.all(
      markers.map((marker) => tool(bridge, "echo", { marker })));
    assert.deepEqual(
      results.map((r) => r.content[0].text),
      markers.map((m) => `echo:${m}`));
    assert.deepEqual(bridge.calls().map((c) => c.marker), markers);
  } finally {
    await bridge.stop();
  }
});

// Negative controls: the dispatch log above is not vacuous - a call that is
// really written to the fake backend is recorded and answered there.
test("negative control: a dispatched call is observable in the backend log", async () => {
  const dir = mkdtempSync(join(tmpdir(), "emailens-fake-"));
  const logPath = join(dir, "backend.log");
  const child = spawn(process.execPath, [FAKE_BACKEND], {
    env: { ...process.env, FAKE_BACKEND_LOG: logPath },
    stdio: ["pipe", "pipe", "ignore"],
  });
  try {
    child.stdin.write(JSON.stringify({
      jsonrpc: "2.0", id: 1, method: "initialize", params: {},
    }) + "\n");
    child.stdin.write(JSON.stringify({
      jsonrpc: "2.0", id: 2, method: "tools/call",
      params: { name: "echo", arguments: { marker: "control" } },
    }) + "\n");
    await waitFor(
      () => existsSync(logPath) && readFileSync(logPath, "utf8").includes('"control"'),
      "fake backend dispatch record");
    const calls = readFileSync(logPath, "utf8").trim().split("\n").map(JSON.parse);
    assert.deepEqual(calls.map((c) => c.marker), ["control"]);
  } finally {
    child.kill("SIGTERM");
    await new Promise((resolve) => child.once("exit", resolve));
  }
});
