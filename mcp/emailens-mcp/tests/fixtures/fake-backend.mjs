// Deterministic local stdio backend for the Emailens bridge lifecycle tests.
//
// Speaks newline-delimited JSON-RPC over stdin/stdout and appends every
// tools/call it actually receives to FAKE_BACKEND_LOG, so a test can prove
// whether a request was dispatched. Tool names drive the behavior:
//   echo  - answer immediately
//   delay - answer after arguments.ms
//   late  - ignore SIGTERM, then answer after arguments.ms
//   crash - exit after arguments.ms
// No credential, network access or Emailens package is involved.
import { appendFileSync } from "node:fs";

const logPath = process.env.FAKE_BACKEND_LOG || "";
const record = (entry) => {
  if (logPath) appendFileSync(logPath, JSON.stringify(entry) + "\n");
};
const send = (msg) => process.stdout.write(JSON.stringify(msg) + "\n");

let buf = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  buf += chunk;
  let nl;
  while ((nl = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, nl).trim();
    buf = buf.slice(nl + 1);
    if (line) handle(JSON.parse(line));
  }
});
// The bridge may be torn down between requests; never outlive its stdin.
process.stdin.on("end", () => process.exit(0));
process.stdin.on("error", () => process.exit(0));

function handle(msg) {
  if (msg.method === "initialize") {
    send({
      jsonrpc: "2.0", id: msg.id,
      result: {
        protocolVersion: "2025-06-18",
        capabilities: { tools: {} },
        serverInfo: { name: "fake-emailens", version: "0.0.0" },
      },
    });
    return;
  }
  if (!("id" in msg)) return; // notification, e.g. notifications/initialized
  if (msg.method === "tools/list") {
    send({
      jsonrpc: "2.0", id: msg.id,
      result: {
        tools: [{
          name: "echo", description: "echo a marker",
          inputSchema: { type: "object", properties: { marker: { type: "string" } } },
        }],
      },
    });
    return;
  }
  if (msg.method !== "tools/call") {
    send({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "method not found" } });
    return;
  }
  const name = msg.params?.name;
  const args = msg.params?.arguments || {};
  record({ method: "tools/call", id: msg.id, name, marker: args.marker ?? null });
  const result = (text) =>
    send({ jsonrpc: "2.0", id: msg.id, result: { content: [{ type: "text", text }] } });
  switch (name) {
    case "echo": return result(`echo:${args.marker}`);
    case "delay": return setTimeout(() => result(`delay:${args.marker}`), args.ms);
    case "late":
      // Simulate a child that survives long enough to answer after the bridge
      // has already timed the request out.
      process.on("SIGTERM", () => {});
      return setTimeout(() => result(`late:${args.marker}`), args.ms);
    case "crash": return setTimeout(() => process.exit(7), args.ms ?? 0);
    default:
      return send({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: `unknown tool ${name}` } });
  }
}
