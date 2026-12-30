import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import net from "node:net";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");

function getFreePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.listen(0, "127.0.0.1", () => {
      const { port } = s.address();
      s.close((err) => (err ? reject(err) : resolve(port)));
    });
    s.on("error", reject);
  });
}

function waitForLine(proc, needle, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    let out = "";
    const timer = setTimeout(() => reject(new Error(`timeout waiting for ${needle}\n${out}`)), timeoutMs);
    const onData = (chunk) => {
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
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`process exited ${code} before ${needle}\n${out}`));
    });
  });
}

async function postJson(port, token, body, path = "/mcp") {
  const res = await fetch(`http://127.0.0.1:${port}${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  // Streamable HTTP may return SSE; extract JSON lines.
  const dataLines = text.split("\n").filter((l) => l.startsWith("data: ")).map((l) => l.slice(6));
  if (dataLines.length > 0) return { status: res.status, body: JSON.parse(dataLines[dataLines.length - 1]) };
  return { status: res.status, body: text ? JSON.parse(text) : null };
}

function readCount(file) {
  try { return JSON.parse(readFileSync(file, "utf8")); } catch { return { calls: [], listTools: 0 }; }
}

test("Product Host bridge denies forbidden tool/args with zero upstream tool calls", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mantic-bridge-"));
  const countFile = join(dir, "count.json");
  const writeAttemptsFile = join(dir, "write-attempts.txt");
  const fakeServer = join(dir, "fake-upstream.mjs");
  // Resolve from this service so the temporary fixture can load the pinned SDK.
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
const save = () => writeFileSync(countFile, JSON.stringify(state));
save();
const server = new Server({ name: "fake-mautic", version: "1.0.0" }, { capabilities: { tools: {} } });
server.setRequestHandler(ListToolsRequestSchema, async () => {
  state.listTools++;
  save();
  return { tools: [
    { name: "get_contact", description: "get", inputSchema: { type: "object", properties: { id: { type: "number" } } } },
    { name: "search_contacts", description: "search", inputSchema: { type: "object", properties: {} } },
    { name: "create_contact", description: "create", inputSchema: { type: "object", properties: {} } },
    { name: "update_contact", description: "update", inputSchema: { type: "object", properties: {} } },
    { name: "list_tags", description: "list tags", inputSchema: { type: "object", properties: {} } },
    { name: "add_contact_tags", description: "add tags", inputSchema: { type: "object", properties: {} } },
    { name: "delete_contact", description: "delete", inputSchema: { type: "object", properties: {} } },
    { name: "send_email", description: "send", inputSchema: { type: "object", properties: {} } },
  ] };
});
server.setRequestHandler(CallToolRequestSchema, async (req) => {
  state.calls.push({ name: req.params.name, args: req.params.arguments || {} });
  save();
  if (req.params.name === "create_contact") {
    appendFileSync(process.env.WRITE_ATTEMPTS_FILE, "attempt\\n");
    process.exit(1); // Simulate a lost response after a write.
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
      MAUTIC_READ_TOKEN: "mautic-read-token",
      MAUTIC_EDIT_TOKEN: "mautic-edit-token",
      MANTIC_ENTRYPOINT: fakeServer,
      COUNT_FILE: countFile,
      WRITE_ATTEMPTS_FILE: writeAttemptsFile,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  t.after(() => {
    proc.kill("SIGTERM");
    rmSync(dir, { recursive: true, force: true });
  });

  await waitForLine(proc, "mantic-bridge listening on");

  // Sanity: upstream warmup listed tools (not a tool call).
  const before = readCount(countFile);
  assert.equal(before.calls.length, 0);

  const base = { jsonrpc: "2.0", id: 1 };

  // Denied tool name (campaign/send/delete style) - must not reach upstream.
  for (const name of ["send_email", "delete_contact", "create_campaign"]) {
    const res = await postJson(port, "product-host-token", {
      ...base,
      method: "tools/call",
      params: { name, arguments: {} },
    });
    assert.equal(res.status, 200);
    assert.equal(res.body?.result?.isError, true);
    assert.match(JSON.stringify(res.body?.result?.content || []), /not allowed/i);
  }

  // Allowed tool but forbidden arguments - must not reach upstream.
  const badArgs = [
    { name: "create_contact", arguments: { email: "a@example.invalid", customFields: { x: "1" } } },
    { name: "create_contact", arguments: { email: "a@example.invalid", doNotContact: [] } },
    { name: "update_contact", arguments: { id: 1, tags: ["x"] } },
    { name: "update_contact", arguments: { id: 1, consent: { purpose: "marketing" } } },
    { name: "get_contact", arguments: { id: 1, unknown: "x" } },
  ];
  for (const params of badArgs) {
    const res = await postJson(port, "product-host-token", {
      ...base,
      method: "tools/call",
      params,
    });
    assert.equal(res.status, 200);
    assert.equal(res.body?.result?.isError, true);
    assert.match(JSON.stringify(res.body?.result?.content || []), /Arguments not allowed/i);
  }

  // Each Mautic bearer is valid only on its own endpoint.
  for (const [token, path] of [
    ["mautic-read-token", "/mcp"], ["mautic-read-token", "/mcp/mautic-edit"],
    ["mautic-edit-token", "/mcp"], ["mautic-edit-token", "/mcp/mautic-read"],
    ["primary-bridge-token", "/mcp/mautic-read"], ["product-host-token", "/mcp/mautic-edit"],
  ]) {
    const res = await postJson(port, token, { ...base, method: "tools/list" }, path);
    assert.equal(res.status, 401);
  }

  const readTools = await postJson(port, "mautic-read-token", { ...base, method: "tools/list" }, "/mcp/mautic-read");
  assert.deepEqual(readTools.body.result.tools.map(function (tool) { return tool.name; }).sort(), ["get_contact", "search_contacts"]);
  const editTools = await postJson(port, "mautic-edit-token", { ...base, method: "tools/list" }, "/mcp/mautic-edit");
  assert.deepEqual(editTools.body.result.tools.map(function (tool) { return tool.name; }).sort(), ["create_contact", "get_contact", "search_contacts", "update_contact"]);
  const deniedMautic = [
    { token: "mautic-read-token", name: "create_contact", arguments: { email: "a@example.invalid" } },
    { token: "mautic-read-token", name: "get_contact", arguments: { id: "/contacts/1" } },
    { token: "mautic-read-token", name: "get_contact", arguments: "not-an-object" },
    { token: "mautic-edit-token", name: "update_contact", arguments: { id: "contacts/1" } },
    { token: "mautic-edit-token", name: "create_contact", arguments: {} },
  ];
  for (const denied of deniedMautic) {
    const path = denied.token === "mautic-read-token" ? "/mcp/mautic-read" : "/mcp/mautic-edit";
    const res = await postJson(port, denied.token, { ...base, method: "tools/call", params: { name: denied.name, arguments: denied.arguments } }, path);
    if (denied.arguments === "not-an-object") {
      // The MCP SDK rejects a non-object arguments envelope at JSON-RPC validation
      // before the tool handler can return an isError tool result.
      assert.equal(res.body?.error?.code, -32603, JSON.stringify(res.body));
      const errorText = JSON.stringify(res.body?.error || {});
      assert.match(errorText, /invalid_type/i);
      assert.match(errorText, /expected record/i);
    } else {
      assert.equal(res.body?.result?.isError, true, JSON.stringify(res.body));
    }
  }
  assert.deepEqual(readCount(countFile).calls, [], "denied Mautic requests must not invoke upstream tools");
  const allowedMautic = await postJson(port, "mautic-read-token", { ...base, method: "tools/call", params: { name: "get_contact", arguments: { id: 1 } } }, "/mcp/mautic-read");
  assert.equal(allowedMautic.body?.result?.isError, undefined);

  const after = readCount(countFile);
  assert.equal(after.calls.length, 1);

  const lostWrite = await postJson(port, "mautic-edit-token", {
    ...base, method: "tools/call",
    params: { name: "create_contact", arguments: { email: "a@example.invalid" } },
  }, "/mcp/mautic-edit");
  assert.equal(lostWrite.body?.result?.isError, true);
  assert.match(JSON.stringify(lostWrite.body?.result?.content), /outcome is unknown/);
  assert.equal(readFileSync(writeAttemptsFile, "utf8").trim(), "attempt");
});
