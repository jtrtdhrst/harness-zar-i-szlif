// Startup/authentication configuration regression for the Mantic MCP bridge.
//
// Encodes the requirements observed on the Git-backed candidate: the bridge
// refuses to start without a nonempty BRIDGE_TOKEN, serves /health publicly,
// requires that token as a bearer on /mcp (anonymous and invalid requests are
// denied), never forwards the token to the stdio child, and relays the upstream
// tool list without truncation. The Mautic credentials stay runtime references
// in the Coolify template. Behavioral cases use synthetic fixtures only and
// stay dependency-free by exercising bridge-auth.mjs directly.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { authorized, startupToken } from "../bridge-auth.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/mantic-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;
const SYNTHETIC_TOKEN = "synthetic-bridge-token";

function validate({ bridge, auth, dockerfile, template }) {
  // The startup gate trims the environment token and has no fallback literal.
  assert.match(bridge, /import \{ authorized, startupToken \} from "\.\/bridge-auth\.mjs";/);
  assert.match(bridge, /const BRIDGE_TOKEN = startupToken\(process\.env\.BRIDGE_TOKEN\);/);
  // Startup fails closed before any listener exists when the token is missing
  // or only whitespace.
  assert.match(bridge, /if \(!BRIDGE_TOKEN\) \{\n  console\.error\([^\n]*\);\n  process\.exit\(1\);\n\}/);
  assert.ok(bridge.indexOf("if (!BRIDGE_TOKEN)") < bridge.indexOf("const httpServer = createServer"));
  // The bridge token must never leak into the stdio child environment.
  assert.match(bridge, /function childEnv\(\) \{\n  const env = \{ \.\.\.process\.env \};\n  delete env\.BRIDGE_TOKEN;\n  return env;\n\}/);
  // /health is public and precedes the authenticated /mcp route.
  const health = bridge.indexOf('url.pathname === "/health"');
  assert.notEqual(health, -1);
  assert.ok(health < bridge.indexOf('url.pathname !== "/mcp"'));
  // The bearer gate gets the configured token and has no anonymous bypass: an
  // anonymous or wrong-token request is denied before the body is read.
  assert.match(bridge, /if \(!authorized\(req, BRIDGE_TOKEN\)\) \{/);
  assert.doesNotMatch(bridge, /if \(!BRIDGE_TOKEN\) return true;/);
  assert.match(bridge, /res,\n        401,/);
  assert.match(bridge, /\{ "www-authenticate": "Bearer" \}/);
  const denied = bridge.indexOf("if (!authorized(req, BRIDGE_TOKEN))");
  assert.ok(denied < bridge.indexOf("body = await readBody(req);"));
  // Shared dependency-free auth helpers: required nonempty token, Bearer
  // parsing and exact-length constant-time comparison.
  assert.match(auth, /export function startupToken\(value\) \{\n  const token = \(value \|\| ""\)\.trim\(\);\n  return token \|\| null;\n\}/);
  assert.match(auth, /const match = req\.headers\.authorization\?\.match\(\/\^Bearer\\s\+\(\.\+\)\$\/i\);/);
  assert.match(auth, /export function authorized\(req, expectedToken\) \{\n  const token = bearerToken\(req\);\n  if \(!token \|\| !expectedToken\) return false;\n  const a = Buffer\.from\(token\);\n  const b = Buffer\.from\(expectedToken\);\n  return a\.length === b\.length && timingSafeEqual\(a, b\);\n\}/);
  // tools/list relays the complete upstream list through the cache.
  assert.match(bridge, /const result = await client\.listTools\(\);/);
  assert.match(bridge, /toolCache = \{ at: Date\.now\(\), tools: result\.tools \?\? \[\] \};/);
  assert.match(bridge, /ListToolsRequestSchema, async \(\) => \(\{\n    tools: await refreshTools\(\),\n  \}\)\);/);
  // Image entrypoint, copied auth module and port.
  assert.match(dockerfile, /COPY bridge\.mjs bridge-auth\.mjs \.\//);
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
  auth: read("bridge-auth.mjs"),
  dockerfile: read("Dockerfile.http"),
  template: read(TEMPLATE),
});

test("mantic bridge startup, bearer gate and tool relay configuration is preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "startup-allows-empty-token": (input) => {
      input.bridge = input.bridge.replace("if (!BRIDGE_TOKEN) {", "if (false) {");
    },
    "anonymous-allowed-despite-token": (input) => {
      input.auth = input.auth.replace(
        "const token = bearerToken(req);\n  if (!token || !expectedToken) return false;",
        "const token = bearerToken(req) || expectedToken;");
    },
    "token-forwarded-to-child": (input) => {
      input.bridge = input.bridge.replace("  delete env.BRIDGE_TOKEN;\n", "");
    },
    "non-constant-time-compare": (input) => {
      input.auth = input.auth.replace(
        "return a.length === b.length && timingSafeEqual(a, b);", "return token === expectedToken;");
    },
    "tool-list-truncated": (input) => {
      input.bridge = input.bridge.replace("tools: result.tools ?? []", "tools: (result.tools ?? []).slice(0, 1)");
    },
    "auth-module-not-copied": (input) => {
      input.dockerfile = input.dockerfile.replace("COPY bridge.mjs bridge-auth.mjs ./", "COPY bridge.mjs ./");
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

// --- Behavioral coverage (synthetic values, no live credential) ---

test("startup token gate refuses missing or blank tokens", () => {
  for (const value of [undefined, null, "", "   ", "\t\n"]) {
    assert.equal(startupToken(value), null, JSON.stringify(value));
  }
  assert.equal(startupToken(`  ${SYNTHETIC_TOKEN}  `), SYNTHETIC_TOKEN);
  assert.equal(startupToken(SYNTHETIC_TOKEN), SYNTHETIC_TOKEN);
});

test("configured token denies anonymous or invalid bearers and accepts the exact token", () => {
  const request = (authorization) => ({
    headers: authorization === undefined ? {} : { authorization },
  });
  assert.equal(authorized(request(), SYNTHETIC_TOKEN), false, "anonymous");
  assert.equal(authorized(request("Bearer not-the-token"), SYNTHETIC_TOKEN), false, "invalid");
  assert.equal(authorized(request(`Bearer ${SYNTHETIC_TOKEN.slice(0, -1)}`), SYNTHETIC_TOKEN), false, "prefix");
  assert.equal(authorized(request(`Bearer ${SYNTHETIC_TOKEN}x`), SYNTHETIC_TOKEN), false, "suffix");
  assert.equal(authorized(request(`Basic ${SYNTHETIC_TOKEN}`), SYNTHETIC_TOKEN), false, "scheme");
  assert.equal(authorized(request(`Bearer ${SYNTHETIC_TOKEN}`), SYNTHETIC_TOKEN), true, "exact");
  assert.equal(authorized(request(`bearer ${SYNTHETIC_TOKEN}`), SYNTHETIC_TOKEN), true, "case-insensitive scheme");
  // No configured token never authorizes, even when the header matches.
  assert.equal(authorized(request(`Bearer ${SYNTHETIC_TOKEN}`), ""), false);
});
