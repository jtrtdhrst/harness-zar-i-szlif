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

async function postJson(port, token, body) {
  const res = await fetch(`http://127.0.0.1:${port}/mcp`, {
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
  const fakeServer = join(dir, "fake-upstream.mjs");
  writeFileSync(fakeServer, `
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { ListToolsRequestSchema, CallToolRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { writeFileSync } from "node:fs";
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

  const after = readCount(countFile);
  assert.deepEqual(after.calls, [], "denied requests must not invoke upstream tools");
});
