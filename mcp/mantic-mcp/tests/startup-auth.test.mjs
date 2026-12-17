// Startup/authentication configuration regression for the Mantic MCP bridge.
//
// Encodes the requirements observed on the Git-backed candidate: the bridge
// serves /health publicly, requires the configured BRIDGE_TOKEN as a bearer on
// /mcp (anonymous initialize was denied with 401), never forwards that token to
// the stdio child, and relays the upstream tool list without truncation. The
// Mautic credentials stay runtime references in the Coolify template.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/mantic-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function validate({ bridge, dockerfile, template }) {
  // Token comes from the environment and is trimmed, never hard-coded.
  assert.match(bridge, /const BRIDGE_TOKEN = \(process\.env\.BRIDGE_TOKEN \|\| ""\)\.trim\(\);/);
  // The bridge token must never leak into the stdio child environment.
  assert.match(bridge, /function childEnv\(\) \{\n  const env = \{ \.\.\.process\.env \};\n  delete env\.BRIDGE_TOKEN;\n  return env;\n\}/);
  // /health is public and precedes the authenticated /mcp route.
  const health = bridge.indexOf('url.pathname === "/health"');
  assert.notEqual(health, -1);
  assert.ok(health < bridge.indexOf('url.pathname !== "/mcp"'));
  // With a configured token, an anonymous or wrong-token request is denied
  // before the body is read.
  assert.match(bridge, /if \(!authorized\(req\)\) \{/);
  assert.match(bridge, /res,\n        401,/);
  assert.match(bridge, /\{ "www-authenticate": "Bearer" \}/);
  const denied = bridge.indexOf("if (!authorized(req))");
  assert.ok(denied < bridge.indexOf("body = await readBody(req);"));
  // The gate is only bypassed when no token is configured at all.
  assert.match(bridge, /function authorized\(req\) \{\n  if \(!BRIDGE_TOKEN\) return true;\n  const token = bearerToken\(req\);\n  if \(!token\) return false;/);
  // Exact-length constant-time comparison.
  assert.match(bridge, /const a = Buffer\.from\(token\);/);
  assert.match(bridge, /const b = Buffer\.from\(BRIDGE_TOKEN\);/);
  assert.match(bridge, /a\.length === b\.length && timingSafeEqual\(a, b\)/);
  // tools/list relays the complete upstream list through the cache.
  assert.match(bridge, /const result = await client\.listTools\(\);/);
  assert.match(bridge, /toolCache = \{ at: Date\.now\(\), tools: result\.tools \?\? \[\] \};/);
  assert.match(bridge, /ListToolsRequestSchema, async \(\) => \(\{\n    tools: await refreshTools\(\),\n  \}\)\);/);
  // Image entrypoint and port.
  assert.match(dockerfile, /ENV BRIDGE_PORT=8090/);
  assert.match(dockerfile, /EXPOSE 8090/);
  assert.match(dockerfile, /ENTRYPOINT \["node", "\/app\/bridge\/bridge\.mjs"\]/);
  // Coolify template: Mautic and bridge credentials are references only.
  assert.match(template, /BRIDGE_TOKEN: '\$\{BRIDGE_TOKEN\}'/);
  assert.match(template, /MAUTIC_BASE_URL: '\$\{MAUTIC_BASE_URL\}'/);
  assert.match(template, /MAUTIC_CLIENT_SECRET: '\$\{MAUTIC_CLIENT_SECRET\}'/);
  assert.match(template, /connect\(8090,'127\.0\.0\.1'\)/);
  assert.doesNotMatch(template, SECRET);
  for (const line of template.split("\n")) {
    if (!/^\s+[A-Z][A-Z0-9_]*(TOKEN|SECRET|KEY|PASSWORD)[A-Z0-9_]*:/.test(line)) continue;
    assert.match(line, /: '\$\{[A-Z][A-Z0-9_]*\}'$/, line);
  }
}

const inputs = () => ({
  bridge: read("bridge.mjs"),
  dockerfile: read("Dockerfile.http"),
  template: read(TEMPLATE),
});

test("mantic bridge startup, bearer gate and tool relay configuration is preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "anonymous-allowed-despite-token": (input) => {
      input.bridge = input.bridge.replace("if (!BRIDGE_TOKEN) return true;", "return true;");
    },
    "token-forwarded-to-child": (input) => {
      input.bridge = input.bridge.replace("  delete env.BRIDGE_TOKEN;\n", "");
    },
    "non-constant-time-compare": (input) => {
      input.bridge = input.bridge.replace(
        "return a.length === b.length && timingSafeEqual(a, b);", "return token === BRIDGE_TOKEN;");
    },
    "tool-list-truncated": (input) => {
      input.bridge = input.bridge.replace("tools: result.tools ?? []", "tools: (result.tools ?? []).slice(0, 1)");
    },
    "wrong-entrypoint-port": (input) => {
      input.dockerfile = input.dockerfile.replace("ENV BRIDGE_PORT=8090", "ENV BRIDGE_PORT=9090");
    },
    "literal-mautic-secret": (input) => {
      input.template = input.template.replace(
        "MAUTIC_CLIENT_SECRET: '${MAUTIC_CLIENT_SECRET}'",
        "MAUTIC_CLIENT_SECRET: 'not-a-real-secret'");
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
