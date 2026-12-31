import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import net from "node:net";
import "./mautic-shared-key-auth.test.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const NL = String.fromCharCode(10);

function getFreePort() {
  return new Promise(function (resolve, reject) {
    const s = net.createServer();
    s.listen(0, "127.0.0.1", function () {
      const { port } = s.address();
      s.close(function (err) { return err ? reject(err) : resolve(port); });
    });
    s.on("error", reject);
  });
}

function waitForLine(proc, needle, timeoutMs = 10000) {
  return new Promise(function (resolve, reject) {
    let out = "";
    const timer = setTimeout(function () { reject(new Error("timeout waiting for " + needle + " | " + out)); }, timeoutMs);
    const onData = function (chunk) {
      out += chunk.toString();
      if (out.includes(needle)) {
        clearTimeout(timer);
        proc.stdout.off("data", onData);
        proc.stderr.off("data", onData);
        resolve(out);
      }
    };
    proc.stdout.on("data", onData);
    proc.stderr.on("data", onData);
    proc.on("exit", function (code) {
      clearTimeout(timer);
      reject(new Error("process exited " + code + " before " + needle + " | " + out));
    });
  });
}

async function postJson(port, token, body, path = "/mcp") {
  const res = await fetch("http://127.0.0.1:" + port + path, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: "Bearer " + token,
    },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  const dataLines = text.split(NL).filter(function (line) { return line.startsWith("data: "); }).map(function (line) { return line.slice(6); });
  if (dataLines.length !== 0) return { status: res.status, body: JSON.parse(dataLines[dataLines.length - 1]) };
  return { status: res.status, body: text ? JSON.parse(text) : null };
}

function readCount(file) {
  try { return JSON.parse(readFileSync(file, "utf8")); } catch (error) { return { calls: [], listTools: 0 }; }
}

test("Product Host bridge denies forbidden tool and argument combinations", async function (t) {
  const dir = mkdtempSync(join(tmpdir(), "mantic-bridge-product-"));
  const countFile = join(dir, "count.json");
  const fakeServer = join(dir, "fake-upstream.mjs");
  const sdkServer = import.meta.resolve("@modelcontextprotocol/sdk/server/index.js");
  const sdkStdio = import.meta.resolve("@modelcontextprotocol/sdk/server/stdio.js");
  const sdkTypes = import.meta.resolve("@modelcontextprotocol/sdk/types.js");
  writeFileSync(fakeServer, `
import { Server } from ${JSON.stringify(sdkServer)};
import { StdioServerTransport } from ${JSON.stringify(sdkStdio)};
import { ListToolsRequestSchema, CallToolRequestSchema } from ${JSON.stringify(sdkTypes)};
import { writeFileSync } from "node:fs";
const countFile = process.env.COUNT_FILE;
const state = { calls: [], listTools: 0 };
const save = function () { writeFileSync(countFile, JSON.stringify(state)); };
save();
const server = new Server({ name: "fake-mautic", version: "1.0.0" }, { capabilities: { tools: {} } });
server.setRequestHandler(ListToolsRequestSchema, async function () {
  state.listTools += 1;
  save();
  return { tools: [
    { name: "get_contact", description: "get", inputSchema: { type: "object", properties: {} } },
    { name: "search_contacts", description: "search", inputSchema: { type: "object", properties: {} } },
    { name: "create_contact", description: "create", inputSchema: { type: "object", properties: {} } },
    { name: "update_contact", description: "update", inputSchema: { type: "object", properties: {} } },
    { name: "list_tags", description: "list tags", inputSchema: { type: "object", properties: {} } },
    { name: "add_contact_tags", description: "add tags", inputSchema: { type: "object", properties: {} } },
    { name: "delete_contact", description: "delete", inputSchema: { type: "object", properties: {} } },
    { name: "send_email", description: "send", inputSchema: { type: "object", properties: {} } },
  ] };
});
server.setRequestHandler(CallToolRequestSchema, async function (req) {
  state.calls.push({ name: req.params.name, args: req.params.arguments || {} });
  save();
  return { content: [{ type: "text", text: "ok" }] };
});
const transport = new StdioServerTransport();
await server.connect(transport);
`);
  const port = await getFreePort();
  const proc = spawn(process.execPath, ["bridge.mjs"], {
    cwd: root,
    env: {
      ...process.env,
      BRIDGE_HOST: "127.0.0.1",
      BRIDGE_PORT: String(port),
      BRIDGE_TOKEN: "primary-bridge-token",
      PRODUCT_HOST_TOKEN: "product-host-token",
      MANTIC_ENTRYPOINT: fakeServer,
      COUNT_FILE: countFile,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  t.after(function () { proc.kill("SIGTERM"); rmSync(dir, { recursive: true, force: true }); });
  await waitForLine(proc, "mantic-bridge listening on");
  const before = readCount(countFile);
  assert.equal(before.calls.length, 0);
  const base = { jsonrpc: "2.0", id: 1 };
  for (const name of ["send_email", "delete_contact", "create_campaign"]) {
    const res = await postJson(port, "product-host-token", { ...base, method: "tools/call", params: { name: name, arguments: {} } });
    assert.equal(res.status, 200);
    assert.equal(res.body?.result?.isError, true);
    assert.match(JSON.stringify(res.body?.result?.content || []), /not allowed/i);
  }
  const badArgs = [
    { name: "create_contact", arguments: { email: "a@example.invalid", customFields: { x: "1" } } },
    { name: "create_contact", arguments: { email: "a@example.invalid", doNotContact: [] } },
    { name: "update_contact", arguments: { id: 1, tags: ["x"] } },
    { name: "update_contact", arguments: { id: 1, consent: { purpose: "marketing" } } },
    { name: "get_contact", arguments: { id: 1, unknown: "x" } },
  ];
  for (const params of badArgs) {
    const res = await postJson(port, "product-host-token", { ...base, method: "tools/call", params: params });
    assert.equal(res.status, 200);
    assert.equal(res.body?.result?.isError, true);
    assert.match(JSON.stringify(res.body?.result?.content || []), /Arguments not allowed/i);
  }
  const after = readCount(countFile);
  assert.deepEqual(after.calls, [], "denied requests must not invoke upstream tools");
});

test("shared Mautic key authenticates both scoped endpoints with strict per-path allowlists", async function (t) {
  const dir = mkdtempSync(join(tmpdir(), "mantic-bridge-shared-"));
  const countFile = join(dir, "count.json");
  const writeAttemptsFile = join(dir, "write-attempts.txt");
  const fakeServer = join(dir, "fake-upstream.mjs");
  const sdkServer = import.meta.resolve("@modelcontextprotocol/sdk/server/index.js");
  const sdkStdio = import.meta.resolve("@modelcontextprotocol/sdk/server/stdio.js");
  const sdkTypes = import.meta.resolve("@modelcontextprotocol/sdk/types.js");
  writeFileSync(fakeServer, `
import { Server } from ${JSON.stringify(sdkServer)};
import { StdioServerTransport } from ${JSON.stringify(sdkStdio)};
import { ListToolsRequestSchema, CallToolRequestSchema } from ${JSON.stringify(sdkTypes)};
import { appendFileSync, writeFileSync } from "node:fs";
const countFile = process.env.COUNT_FILE;
const state = { calls: [], listTools: 0 };
const save = function () { writeFileSync(countFile, JSON.stringify(state)); };
save();
const server = new Server({ name: "fake-mautic", version: "1.0.0" }, { capabilities: { tools: {} } });
server.setRequestHandler(ListToolsRequestSchema, async function () {
  state.listTools += 1;
  save();
  return { tools: [
    { name: "get_contact", description: "get", inputSchema: { type: "object", properties: {} } },
    { name: "search_contacts", description: "search", inputSchema: { type: "object", properties: {} } },
    { name: "create_contact", description: "create", inputSchema: { type: "object", properties: {} } },
    { name: "update_contact", description: "update", inputSchema: { type: "object", properties: {} } },
    { name: "get_instance_identity", description: "identity", inputSchema: { type: "object", properties: {} } },
    { name: "list_segments", description: "segments", inputSchema: { type: "object", properties: {} } },
    { name: "list_tags", description: "list tags", inputSchema: { type: "object", properties: {} } },
    { name: "create_tag", description: "create tag", inputSchema: { type: "object", properties: {} } },
    { name: "add_contact_tags", description: "add tags", inputSchema: { type: "object", properties: {} } },
    { name: "add_contact_points", description: "add points", inputSchema: { type: "object", properties: {} } },
    { name: "delete_contact", description: "delete", inputSchema: { type: "object", properties: {} } },
    { name: "send_email", description: "send", inputSchema: { type: "object", properties: {} } },
    { name: "create_segment", description: "create segment", inputSchema: { type: "object", properties: {} } },
  ] };
});
server.setRequestHandler(CallToolRequestSchema, async function (req) {
  state.calls.push({ name: req.params.name, args: req.params.arguments || {} });
  save();
  if (req.params.name === "add_contact_points") {
    appendFileSync(process.env.WRITE_ATTEMPTS_FILE, "attempt;");
    process.exit(1);
  }
  return { content: [{ type: "text", text: "ok" }] };
});
const transport = new StdioServerTransport();
await server.connect(transport);
`);
  const port = await getFreePort();
  const proc = spawn(process.execPath, ["bridge.mjs"], {
    cwd: root,
    env: {
      ...process.env,
      BRIDGE_HOST: "127.0.0.1",
      BRIDGE_PORT: String(port),
      BRIDGE_TOKEN: "primary-bridge-token",
      PRODUCT_HOST_TOKEN: "product-host-token",
      MAUTIC_MCP_TOKEN: "mautic-shared-token",
      MANTIC_ENTRYPOINT: fakeServer,
      COUNT_FILE: countFile,
      WRITE_ATTEMPTS_FILE: writeAttemptsFile,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  t.after(function () { proc.kill("SIGTERM"); rmSync(dir, { recursive: true, force: true }); });
  await waitForLine(proc, "mantic-bridge listening on");
  const before = readCount(countFile);
  assert.equal(before.calls.length, 0);
  const base = { jsonrpc: "2.0", id: 1 };
  for (const [token, path] of [
    ["mautic-shared-token", "/mcp"],
    ["primary-bridge-token", "/mcp/mautic-read"],
    ["primary-bridge-token", "/mcp/mautic-edit"],
    ["product-host-token", "/mcp/mautic-read"],
    ["product-host-token", "/mcp/mautic-edit"],
    ["wrong-token", "/mcp/mautic-read"],
    ["wrong-token", "/mcp/mautic-edit"],
  ]) {
    const res = await postJson(port, token, { ...base, method: "tools/list" }, path);
    assert.equal(res.status, 401);
  }
  const readTools = await postJson(port, "mautic-shared-token", { ...base, method: "tools/list" }, "/mcp/mautic-read");
  assert.deepEqual(readTools.body.result.tools.map(function (tool) { return tool.name; }).sort(), ["get_contact", "get_instance_identity", "list_segments", "search_contacts"]);
  const editTools = await postJson(port, "mautic-shared-token", { ...base, method: "tools/list" }, "/mcp/mautic-edit");
  assert.deepEqual(editTools.body.result.tools.map(function (tool) { return tool.name; }).sort(), ["add_contact_points", "add_contact_tags", "create_contact", "create_tag", "get_contact", "get_instance_identity", "list_segments", "list_tags", "search_contacts", "update_contact"]);
  const deniedMautic = [
    { path: "/mcp/mautic-read", name: "create_contact", arguments: { email: "a@example.invalid" } },
    { path: "/mcp/mautic-read", name: "update_contact", arguments: { id: 1, firstName: "Ada" } },
    { path: "/mcp/mautic-read", name: "create_tag", arguments: { tag: "x" } },
    { path: "/mcp/mautic-read", name: "add_contact_tags", arguments: { contactId: 2, tags: ["x"] } },
    { path: "/mcp/mautic-read", name: "add_contact_points", arguments: { contactId: 2, points: 5 } },
    { path: "/mcp/mautic-read", name: "delete_contact", arguments: {} },
    { path: "/mcp/mautic-read", name: "get_contact", arguments: { id: "/contacts/1" } },
    { path: "/mcp/mautic-read", name: "get_contact", arguments: "not-an-object" },
    { path: "/mcp/mautic-read", name: "list_segments", arguments: { limit: 201 } },
    { path: "/mcp/mautic-edit", name: "delete_contact", arguments: {} },
    { path: "/mcp/mautic-edit", name: "remove_contact_tags", arguments: { contactId: 2, tags: ["x"] } },
    { path: "/mcp/mautic-edit", name: "subtract_contact_points", arguments: { contactId: 2, points: 5 } },
    { path: "/mcp/mautic-edit", name: "create_segment", arguments: { name: "x" } },
    { path: "/mcp/mautic-edit", name: "create_tag", arguments: {} },
    { path: "/mcp/mautic-edit", name: "add_contact_tags", arguments: { contactId: 2, tags: [] } },
    { path: "/mcp/mautic-edit", name: "add_contact_points", arguments: { contactId: 2, points: 0 } },
    { path: "/mcp/mautic-edit", name: "update_contact", arguments: { id: 2, tags: ["x"] } },
    { path: "/mcp/mautic-edit", name: "create_contact", arguments: { email: "a@example.invalid", consent: true } },
  ];
  for (const denied of deniedMautic) {
    const res = await postJson(port, "mautic-shared-token", { ...base, method: "tools/call", params: { name: denied.name, arguments: denied.arguments } }, denied.path);
    if (denied.arguments === "not-an-object") {
      assert.equal(res.body?.error?.code, -32603, JSON.stringify(res.body));
      const errorText = JSON.stringify(res.body?.error || {});
      assert.match(errorText, /invalid_type/i);
      assert.match(errorText, /expected record/i);
    } else {
      assert.equal(res.body?.result?.isError, true, JSON.stringify(res.body));
    }
  }
  assert.deepEqual(readCount(countFile).calls, [], "denied Mautic requests must not invoke upstream tools");
  const allowedIdentity = await postJson(port, "mautic-shared-token", { ...base, method: "tools/call", params: { name: "get_instance_identity", arguments: {} } }, "/mcp/mautic-read");
  assert.equal(allowedIdentity.body?.result?.isError, undefined);
  const allowedSegments = await postJson(port, "mautic-shared-token", { ...base, method: "tools/call", params: { name: "list_segments", arguments: { limit: 5, publishedOnly: true } } }, "/mcp/mautic-read");
  assert.equal(allowedSegments.body?.result?.isError, undefined);
  const allowedEdits = [
    { name: "list_tags", arguments: { search: "x", limit: 10 } },
    { name: "create_tag", arguments: { tag: "x" } },
    { name: "add_contact_tags", arguments: { contactId: 2, tags: ["x"] } },
    { name: "update_contact", arguments: { id: 2, firstName: "Ada" } },
  ];
  for (const allowed of allowedEdits) {
    const res = await postJson(port, "mautic-shared-token", { ...base, method: "tools/call", params: allowed }, "/mcp/mautic-edit");
    assert.equal(res.body?.result?.isError, undefined, JSON.stringify(res.body));
  }
  const after = readCount(countFile);
  assert.equal(after.calls.length, 6);
  assert.deepEqual(after.calls.map(function (call) { return call.name; }).sort(), ["add_contact_tags", "create_tag", "get_instance_identity", "list_segments", "list_tags", "update_contact"]);
  const lostWrite = await postJson(port, "mautic-shared-token", {
    ...base, method: "tools/call",
    params: { name: "add_contact_points", arguments: { contactId: 2, points: 5, eventName: "Test", actionName: "Manual" } },
  }, "/mcp/mautic-edit");
  assert.equal(lostWrite.body?.result?.isError, true);
  assert.match(JSON.stringify(lostWrite.body?.result?.content), /outcome is unknown/);
  assert.equal(readFileSync(writeAttemptsFile, "utf8"), "attempt;");
});
