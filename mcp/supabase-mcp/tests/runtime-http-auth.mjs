// Runtime regression for the shipped Supabase MCP image default.
//
// The image CMD is parsed from the Dockerfile itself, so this exercises the
// real default instead of a copy: the server must come up as authenticated
// HTTP, keep /health public and deny /mcp without a verified HS256 JWT.
// Synthetic fixtures only: an unreachable Supabase URL, a fake anon key and a
// locally generated JWT secret. No credential, Coolify resource or production
// service is touched. Run with `bun tests/runtime-http-auth.mjs` after a build
// (the Dockerfile does exactly that), or with node when dist/ exists.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHmac } from "node:crypto";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const dockerfile = readFileSync(join(root, "Dockerfile"), "utf8").replace(/\r\n/g, "\n");

// 1. The shipped default is the HTTP transport on an explicit port/host.
const cmdLine = dockerfile.match(/^CMD (\[.*\])$/m);
assert.ok(cmdLine, "Dockerfile must keep an exec-form CMD");
const command = JSON.parse(cmdLine[1]);
assert.equal(command[0], "bun", "image entry command");
assert.equal(command[1], "run", "image entry command");
assert.equal(command[2], "dist/index.js", "image entry script");
const args = command.slice(3);
assert.ok(args.includes("--transport") && args[args.indexOf("--transport") + 1] === "http",
  "image default must be the http transport");
const portIndex = args.indexOf("--port");
assert.ok(portIndex >= 0, "image default must pin the port");
const port = Number(args[portIndex + 1]);
assert.ok(Number.isInteger(port) && port > 0 && port < 65536, "image default port");
const hostIndex = args.indexOf("--host");
assert.ok(hostIndex >= 0, "image default must pin the host");

// 2. Synthetic fixtures - never real credentials.
// nosec: synthetic fixture for the local auth gate, not a credential
const JWT_SECRET = "runtime-smoke-jwt-secret-not-a-credential"; // NOSONAR
const base = `http://127.0.0.1:${port}`;

function signHs256(payload) {
  const encode = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const header = encode({ alg: "HS256", typ: "JWT" });
  const body = encode(payload);
  const signature = createHmac("sha256", JWT_SECRET).update(`${header}.${body}`).digest("base64url");
  return `${header}.${body}.${signature}`;
}

const initialize = JSON.stringify({
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: {
    protocolVersion: "2025-03-26",
    capabilities: {},
    clientInfo: { name: "runtime-smoke", version: "1" },
  },
});

const post = (token) =>
  fetch(`${base}/mcp`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      ...(token ? { authorization: `Bearer ${token}` } : {}),
    },
    body: initialize,
  });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const child = spawn(command[0], command.slice(1), {
  cwd: root,
  env: {
    ...process.env,
    // Unreachable on purpose: startup stays best-effort about the Supabase
    // backend, but /health and the auth gate must still serve.
    SUPABASE_URL: "http://127.0.0.1:9",
    SUPABASE_ANON_KEY: "synthetic-anon-key",
    SUPABASE_AUTH_JWT_SECRET: JWT_SECRET,
    SUPABASE_SERVICE_ROLE_KEY: "",
    DATABASE_URL: "",
  },
  stdio: ["ignore", "pipe", "pipe"],
});
let output = "";
child.stdout.on("data", (chunk) => { output += chunk; });
child.stderr.on("data", (chunk) => { output += chunk; });

try {
  // 3. The HTTP listener becomes healthy on the shipped port.
  const deadline = Date.now() + 30000;
  let health = null;
  while (Date.now() < deadline) {
    assert.equal(child.exitCode, null, `server exited before listening:\n${output}`);
    try {
      health = await fetch(`${base}/health`);
      if (health.ok) break;
    } catch {
      // not listening yet
    }
    await sleep(250);
  }
  assert.ok(health?.ok, `health endpoint did not come up on ${base}:\n${output}`);
  assert.deepEqual(await health.json(), { status: "healthy" });

  // 4. /mcp denies anonymous and invalid callers before any MCP handling.
  const anonymous = await post(null);
  assert.equal(anonymous.status, 401, "anonymous /mcp must be denied");
  assert.equal((await anonymous.json()).error, "Unauthorized");
  const invalid = await post("not-a-jwt");
  assert.equal(invalid.status, 401, "invalid token must be denied");

  // 5. A verified Supabase-style JWT reaches MCP initialize.
  const valid = signHs256({
    sub: "synthetic-user",
    email: "synthetic@example.invalid",
    role: "service_role",
    exp: Math.floor(Date.now() / 1000) + 300,
  });
  const authenticated = await post(valid);
  assert.equal(authenticated.status, 200, `authenticated initialize:\n${output}`);
  assert.match(await authenticated.text(), /self-hosted-supabase-mcp/);

  console.log(`image default smoke passed: http on ${args[hostIndex + 1]}:${port}, /health public, anonymous and invalid /mcp denied 401, verified JWT initialized`);
} finally {
  child.kill("SIGTERM");
  const exited = await Promise.race([
    once(child, "exit").then(() => true),
    sleep(5000).then(() => false),
  ]);
  if (!exited) {
    child.kill("SIGKILL");
    await once(child, "exit");
  }
}
