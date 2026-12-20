import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { accessSync, constants } from "node:fs";
import { createServer } from "node:http";
import { once } from "node:events";
import { chromium } from "playwright";

// The default headless shell can launch even if MCP's full Chrome is missing.
accessSync(chromium.executablePath(), constants.X_OK);
const page = createServer((req, res) => {
  res.writeHead(200, { "content-type": "text/html" });
  res.end(`<h1>Browser smoke ${req.url === "/b" ? "B" : "A"}</h1>`);
});
page.listen(0, "127.0.0.1");
await once(page, "listening");
const site = "http://127.0.0.1:" + page.address().port;
const token = randomBytes(32).toString("hex");
const proxy = spawn(process.execPath, ["idle-proxy.cjs"], {
  env: { ...process.env, LISTEN_PORTS: "8932", MCP_AUTH_TOKEN: token },
  stdio: ["ignore", "ignore", "pipe"],
});
const endpoint = "http://127.0.0.1:8932/mcp";
const baseHeaders = { "content-type": "application/json", accept: "application/json, text/event-stream", connection: "close", authorization: "Bearer " + token };
let id = 0;

function messages(response, body) {
  return response.headers.get("content-type").includes("text/event-stream")
    ? body.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
    : [JSON.parse(body)];
}

async function post(headers, method, params) {
  const requestId = ++id;
  const response = await fetch(endpoint, {
    method: "POST", headers,
    body: JSON.stringify({ jsonrpc: "2.0", id: requestId, method, ...(params === undefined ? {} : { params }) }),
  });
  const body = await response.text();
  return { requestId, response, replies: body ? messages(response, body) : [] };
}

async function rpc(headers, method, params = {}) {
  const { requestId, response, replies } = await post(headers, method, params);
  assert.equal(response.status, 200, method);
  const reply = replies.find(message => message.id === requestId);
  assert.ok(reply?.result && !reply.result.isError, `${method}: ${JSON.stringify(reply)}`);
  return reply.result;
}

async function initialize(name) {
  const headers = { ...baseHeaders };
  const { response } = await post(headers, "initialize", { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name, version: "1" } });
  assert.equal(response.status, 200, "initialize");
  const sid = response.headers.get("mcp-session-id");
  assert.ok(sid, "initialize returned no session id");
  headers["mcp-session-id"] = sid;
  const initialized = await post(headers, "notifications/initialized");
  assert.ok([200, 202].includes(initialized.response.status), "initialized notification was rejected");
  return headers;
}

const tool = (headers, name, args) => rpc(headers, "tools/call", { name, arguments: args });
const text = (result) => JSON.stringify(result.content);

try {
  for await (const chunk of proxy.stderr.iterator({ destroyOnReturn: false })) {
    if (chunk.toString().includes("listening on")) break;
  }
  proxy.stderr.resume();
  // Coolify generates `curl … /healthz || wget …` when health_check_command is
  // unset, so the effective probe needs the HTTP client present in the image.
  const probe = spawnSync("curl", ["-s", "-X", "GET", "-f", "http://localhost:8932/healthz"], { encoding: "utf8" });
  assert.equal(probe.status, 0, "effective Coolify healthcheck failed: " + (probe.stderr || probe.error));
  assert.equal((await fetch(endpoint, { method: "POST" })).status, 401);
  assert.equal((await fetch(endpoint, { method: "POST", headers: { authorization: "Bearer wrong-" + token } })).status, 401);
  const health = await (await fetch("http://127.0.0.1:8932/healthz")).json();
  assert.equal(health.backend, false);

  // Intended shared session: a session-less caller (Paperclip's app check)
  // uses the proxy-owned backend session and can drive the browser tools.
  const sharedTools = await rpc(baseHeaders, "tools/list");
  assert.ok(sharedTools.tools.some(tool => tool.name === "browser_navigate"));
  await tool(baseHeaders, "browser_tabs", { action: "list" });

  // Two independent MCP clients, like an operator's local session next to the
  // service's own client. Without --isolated each launches a persistent-profile
  // browser at the same user-data dir and the second fails with
  // "Browser is already in use ... use --isolated".
  const [a, b] = await Promise.all([initialize("client-a"), initialize("client-b")]);
  await Promise.all([
    tool(a, "browser_tabs", { action: "list" }),
    tool(b, "browser_tabs", { action: "list" }),
  ]);

  // No cross-session state: each client sees only its own page.
  await Promise.all([
    tool(a, "browser_navigate", { url: site + "/a" }),
    tool(b, "browser_navigate", { url: site + "/b" }),
  ]);
  const [snapA, snapB] = await Promise.all([
    tool(a, "browser_snapshot", {}),
    tool(b, "browser_snapshot", {}),
  ]);
  assert.match(text(snapA), /Browser smoke A/);
  assert.match(text(snapB), /Browser smoke B/);

  // Independent cleanup: closing A's transport must not disturb B's context.
  const closed = await fetch(endpoint, { method: "DELETE", headers: a });
  assert.equal(closed.status, 200);
  assert.match(text(await tool(b, "browser_snapshot", {})), /Browser smoke B/);

  console.log("missing/incorrect bearer 401 before backend, shared session, concurrent independent sessions, isolated state, independent cleanup, navigation and snapshot passed");
} finally {
  proxy.kill();
  page.close();
}
