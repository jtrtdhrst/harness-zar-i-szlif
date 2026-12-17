// Startup/authentication configuration regression for the Emailens MCP bridge.
//
// Encodes the requirements observed on the Git-backed candidate: the bridge
// refuses to start without EMAILENS_BRIDGE_TOKEN, every /mcp method rejects a
// missing or wrong bearer with 401, /healthz stays public for the Coolify health
// probe, and the Coolify template supplies the token only as a runtime
// reference. No credential is embedded and nothing is deployed.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/emailens-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function validate({ bridge, dockerfile, template }) {
  // Startup: a missing bridge token is fatal, not an unauthenticated start.
  assert.match(bridge, /const TOKEN = process\.env\.EMAILENS_BRIDGE_TOKEN \|\| "";/);
  assert.match(bridge, /if \(!TOKEN\) \{ console\.error\([^\n]*\); process\.exit\(2\); \}/);
  // Authentication: every /mcp method checks the bearer before doing work.
  const post = bridge.split("async function handlePost")[1].split("async function handleSession")[0];
  assert.match(post, /if \(!authed\(req\)\) \{ res\.status\(401\)\.json\(\{ error: "unauthorized" \}\); return; \}/);
  const session = bridge.split("async function handleSession")[1].split("app.post(MCP_PATH")[0];
  assert.match(session, /if \(!authed\(req\)\) \{ res\.status\(401\)/);
  assert.match(bridge, /app\.post\(MCP_PATH, handlePost\);/);
  assert.match(bridge, /app\.get\(MCP_PATH, handleSession\);/);
  assert.match(bridge, /app\.delete\(MCP_PATH, handleSession\);/);
  // Exact-length constant-time comparison, never a plain string equality.
  assert.match(bridge, /got\.length === want\.length && timingSafeEqual\(got, want\)/);
  assert.doesNotMatch(bridge, /TOKEN\s*===|===\s*TOKEN/);
  // /healthz is registered before the authenticated /mcp handlers.
  const health = bridge.indexOf('app.get("/healthz"');
  assert.notEqual(health, -1);
  assert.ok(health < bridge.indexOf("app.post(MCP_PATH, handlePost)"));
  // Image health probe targets the same public endpoint and port.
  assert.match(dockerfile, /EXPOSE 3100/);
  assert.match(dockerfile, /HEALTHCHECK[\s\S]*127\.0\.0\.1:3100\/healthz/);
  assert.match(dockerfile, /CMD \["node", "\/app\/bridge\.mjs"\]/);
  // Coolify template: runtime references only, matching the shipped ports.
  assert.match(template, /EMAILENS_BRIDGE_TOKEN: "\$\{EMAILENS_BRIDGE_TOKEN\}"/);
  assert.match(template, /PORT: "3100"/);
  assert.match(template, /MCP_PATH: "\/mcp"/);
  assert.match(template, /connect\(3100,'127\.0\.0\.1'\)/);
  assert.doesNotMatch(template, SECRET);
  for (const line of template.split("\n")) {
    if (!/^\s+[A-Z][A-Z0-9_]*(TOKEN|SECRET|KEY|PASSWORD)[A-Z0-9_]*:/.test(line)) continue;
    assert.match(line, /: "\$\{[A-Z][A-Z0-9_]*\}"$/, line);
  }
}

const inputs = () => ({
  bridge: read("bridge.mjs"),
  dockerfile: read("Dockerfile"),
  template: read(TEMPLATE),
});

test("bridge startup and bearer authentication configuration is preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "token-check-removed": (input) => {
      input.bridge = input.bridge.replace(/if \(!TOKEN\)[^\n]*\n/, "");
    },
    "post-auth-removed": (input) => {
      input.bridge = input.bridge.replace(
        'if (!authed(req)) { res.status(401).json({ error: "unauthorized" }); return; }', "");
    },
    "non-constant-time-compare": (input) => {
      input.bridge = input.bridge.replace(
        "got.length === want.length && timingSafeEqual(got, want)", "got.toString() === want.toString()");
    },
    "health-behind-auth": (input) => {
      input.bridge = input.bridge.replace('app.get("/healthz", (_req, res) => res.json({ ok: true, backend: !!child, uptime: Math.round(process.uptime()) }));\n', "");
    },
    "wrong-health-port": (input) => {
      input.dockerfile = input.dockerfile.replace("127.0.0.1:3100/healthz", "127.0.0.1:3999/healthz");
    },
    "literal-token": (input) => {
      input.template = input.template.replace(
        'EMAILENS_BRIDGE_TOKEN: "${EMAILENS_BRIDGE_TOKEN}"',
        'EMAILENS_BRIDGE_TOKEN: "not-a-real-token"');
    },
  };
  const original = inputs();
  for (const [label, mutate] of Object.entries(mutations)) {
    const input = inputs();
    mutate(input);
    assert.ok(
      Object.keys(original).some((key) => input[key] !== original[key]),
      `${label}: mutation was a no-op`);
    assert.throws(() => validate(input), undefined, label);
  }
});
