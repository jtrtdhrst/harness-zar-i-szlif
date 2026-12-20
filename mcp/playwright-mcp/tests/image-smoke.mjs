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
  res.end("<h1>Browser smoke ready</h1>");
});
page.listen(0, "127.0.0.1");
await once(page, "listening");
const token = randomBytes(32).toString("hex");
const proxy = spawn(process.execPath, ["idle-proxy.cjs"], {
  env: { ...process.env, LISTEN_PORTS: "8932", MCP_AUTH_TOKEN: token },
  stdio: ["ignore", "ignore", "pipe"],
});
const endpoint = "http://127.0.0.1:8932/mcp";
const headers = { "content-type": "application/json", accept: "application/json, text/event-stream", connection: "close" };
let id = 0;
async function rpc(method, params = {}) {
  const response = await fetch(endpoint, {
    method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id: ++id, method, params }),
  });
  assert.equal(response.status, 200, method);
  if (method === "initialize") {
    const sid = response.headers.get("mcp-session-id");
    assert.ok(sid);
    headers["mcp-session-id"] = sid;
  }
  const body = await response.text();
  const messages = response.headers.get("content-type").includes("text/event-stream")
    ? body.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
    : [JSON.parse(body)];
  const reply = messages.find(message => message.id === id);
  assert.ok(reply?.result && !reply.result.isError, JSON.stringify(reply));
  return reply.result;
}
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
  headers.authorization = "Bearer " + token;
  await rpc("initialize", { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "smoke", version: "1" } });
  for (let i = 0; i < 8; i++) {
    const { tools } = await rpc("tools/list");
    assert.ok(tools.some(tool => tool.name === "browser_navigate"));
  }
  await rpc("tools/call", { name: "browser_navigate", arguments: { url: "http://127.0.0.1:" + page.address().port } });
  const snapshot = await rpc("tools/call", { name: "browser_snapshot", arguments: {} });
  assert.match(JSON.stringify(snapshot.content), /Browser smoke ready/);
  console.log("missing/incorrect bearer 401 before backend, 8 session calls, navigation and snapshot passed");
} finally {
  proxy.kill();
  page.close();
}
