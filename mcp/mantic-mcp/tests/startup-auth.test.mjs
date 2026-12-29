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
import { authorized, hasDuplicateTokens, startupToken } from "../bridge-auth.mjs";
import "./product-host-auth.test.mjs";
import "./product-host-bridge.test.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/mantic-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;
const SYNTHETIC_TOKEN = "synthetic-bridge-token";

function validate({ bridge, auth, dockerfile, template }) {
  // The startup gate trims the environment token and has no fallback literal.
  assert.match(bridge, /import \{[\s\S]*authorized[\s\S]*startupToken[\s\S]*\} from "\.\/bridge-auth\.mjs";/);
  assert.match(bridge, /const BRIDGE_TOKEN = startupToken\(process\.env\.BRIDGE_TOKEN\);/);
  // Startup fails closed before any listener exists when the token is missing
  // or only whitespace.
  assert.match(bridge, /if \(!BRIDGE_TOKEN\) \{\n  console\.error\([^\n]*\);\n  process\.exit\(1\);\n\}/);
  assert.ok(bridge.indexOf("if (!BRIDGE_TOKEN)") < bridge.indexOf("const httpServer = createServer"));
  // The bridge token must never leak into the stdio child environment.
  assert.ok(["BRIDGE_TOKEN", "PRODUCT_HOST_TOKEN", "PRODUCT_HOST_BRIDGE_TOKEN", "MAUTIC_READ_TOKEN", "MAUTIC_EDIT_TOKEN"].every(function (name) { return bridge.includes("delete env." + name + ";"); }));
  assert.ok(bridge.includes("hasDuplicateTokens([BRIDGE_TOKEN, RAW_PRODUCT_HOST_TOKEN, RAW_MAUTIC_READ_TOKEN, RAW_MAUTIC_EDIT_TOKEN])"));
  // /health is public and precedes the authenticated /mcp route.
  const health = bridge.indexOf('url.pathname === "/health"');
  assert.notEqual(health, -1);
  assert.ok(health < bridge.indexOf('url.pathname !== "/mcp"'));
  // The bearer gate gets the configured token and has no anonymous bypass: an
  // anonymous or wrong-token request is denied before the body is read.
  assert.match(bridge, /const binding = resolveBinding\(req, BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, MAUTIC_READ_TOKEN, MAUTIC_EDIT_TOKEN\);/);
  assert.doesNotMatch(bridge, /if \(!BRIDGE_TOKEN\) return true;/);
  assert.match(bridge, /res,\n        401,/);
  assert.match(bridge, /\{ "www-authenticate": "Bearer" \}/);
  const denied = bridge.indexOf("if (!binding.authorized || !scopeMatchesPath)");
  assert.ok(denied >= 0 && denied < bridge.indexOf("body = await readBody(req);"));
  assert.ok(bridge.includes('url.pathname === "/mcp/mautic-read"'));
  assert.ok(bridge.includes('url.pathname === "/mcp/mautic-edit"'));
  // Shared dependency-free auth helpers: required nonempty token, Bearer
  // parsing and exact-length constant-time comparison.
  assert.match(auth, /export function startupToken\(value\) \{\n  const token = \(value \|\| ""\)\.trim\(\);\n  return token \|\| null;\n\}/);
  assert.match(auth, /const match = req\.headers\.authorization\?\.match\(\/\^Bearer\\s\+\(\.\+\)\$\/i\);/);
  assert.match(auth, /export function authorized\(req, expectedToken\) \{\n  const token = bearerToken\(req\);\n  if \(!token \|\| !expectedToken\) return false;\n  const a = Buffer\.from\(token\);\n  const b = Buffer\.from\(expectedToken\);\n  return a\.length === b\.length && timingSafeEqual\(a, b\);\n\}/);
  // tools/list relays the complete upstream list through the cache.
  assert.match(bridge, /const result = await client\.listTools\(\);/);
  assert.match(bridge, /toolCache = \{ at: Date\.now\(\), tools: result\.tools \?\? \[\] \};/);
  assert.match(bridge, /ListToolsRequestSchema, async \(\) => \{/);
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

test("configured bearer identities must be unique", function () {
  assert.equal(hasDuplicateTokens(["synthetic-bridge", "synthetic-product", null, ""]), false);
  assert.equal(hasDuplicateTokens(["synthetic-bridge", "synthetic-bridge"]), true);
  assert.equal(hasDuplicateTokens([" synthetic-bridge ", "synthetic-bridge"]), true);
});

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

// --- Mautic API v2 project authorization (ZARI-586) ---
//
// On Mautic 7.2.x the v1 API accepts OAuth client_credentials tokens while API
// v2 (API Platform) answers 401 "Invalid credentials" to the same token
// (upstream mautic/mautic#17611). The MCP must keep v1 working, must not bypass
// authorization or fabricate projects, and must report the exact user-bound
// OAuth prerequisite for v2.

function validateV2Projects({ client, index, projects, segments, readme, envExample }) {
  // v2 base URL still derives from the configured Mautic base URL.
  assert.ok(client.includes("+ '/api/v2/';"), "v2 base url");
  // The bearer token is still attached by the request interceptor.
  assert.ok(
    client.includes("config.headers.Authorization = `Bearer ${this.token.access_token}`;"),
    "bearer header",
  );
  // Only supported grants are requested: no password/implicit shortcut.
  assert.doesNotMatch(client, /grant_type:\s*'(password|implicit)'/);
  // The auth mode is tracked so the v2 hint can be accurate.
  assert.ok(
    client.includes("this.authMode = refreshToken ? 'refresh_token' : 'client_credentials';"),
    "auth mode",
  );
  assert.ok(client.includes("export type MauticAuthMode = 'refresh_token' | 'client_credentials';"));
  // v2 401 is explained with the upstream defect and the exact prerequisite.
  assert.ok(client.includes("describeError(error: AxiosError): string {"));
  assert.ok(client.includes("if (error.response?.status === 401 && url.includes('/api/v2')) {"));
  assert.ok(client.includes("mautic/mautic#17611"), "upstream evidence");
  assert.ok(client.includes("set MAUTIC_REFRESH_TOKEN from an OAuth authorization_code grant"));
  assert.ok(client.includes("re-authorize the OAuth client for a Mautic user with project permissions"));
  // The 401 branch only returns the explanation: no silent retry without
  // authorization and no fallback response.
  const v2Branch = client
    .split("if (error.response?.status === 401 && url.includes('/api/v2')) {")[1]
    .split("return message;")[0];
  assert.match(v2Branch, /return `\$\{message\} API v2 requires a user-bound OAuth token/);
  assert.doesNotMatch(v2Branch, /instance\.request|axios\.(get|post|request)|fetch\(/);
  // Mautic's own error message is surfaced (v2 uses {"message": ...}).
  assert.ok(client.includes("data?.message ||"), "mautic message");
  // API Platform 7.2.x returns compact JSON-LD (member/totalItems), older
  // versions return hydra:member/hydra:totalItems: both are parsed, and an
  // empty plain array reports zero instead of one fabricated item.
  assert.ok(client.includes("const member = data?.['hydra:member'] ?? data?.member;"));
  assert.ok(client.includes("total: data['hydra:totalItems'] ?? data.totalItems ?? member.length,"));
  assert.ok(client.includes("return { items: data, total: data.length };"));
  // The tool result goes through the instance-aware description.
  assert.ok(index.includes("const message = this.apiClient.describeError(error);"));
  assert.doesNotMatch(index, /extractErrorMessage\(error\)/);
  // Project handlers all use API v2 and never swallow the error.
  assert.equal((projects.match(/await client\.v2\./g) || []).length, 6, "six v2 project calls");
  assert.ok(projects.includes("const response = await client.v2.get('/projects', { params });"));
  assert.ok(projects.includes("client.parseV2Collection(response.data)"));
  assert.doesNotMatch(projects, /\bcatch\b|fallback|fabricat/i);
  // The working v1 tools stay on v1.
  assert.ok(segments.includes("client.v1.get('/segments'"));
  assert.doesNotMatch(segments, /client\.v2/);
  // The prerequisite is documented, not only coded.
  assert.match(readme, /MAUTIC_REFRESH_TOKEN/);
  assert.match(readme, /authorization_code/);
  assert.match(readme, /mautic\/mautic#17611/);
  assert.match(readme, /client_credentials/);
  assert.match(envExample, /# MAUTIC_REFRESH_TOKEN=/);
}

const v2Inputs = () => ({
  client: read("src/api/client.ts"),
  index: read("src/index.ts"),
  projects: read("src/tools/projects.ts"),
  segments: read("src/tools/segments.ts"),
  readme: read("README.md"),
  envExample: read(".env.example"),
});

test("API v2 project auth reports the user-bound OAuth prerequisite and keeps v1", () => {
  validateV2Projects(v2Inputs());
});

test("negative controls: v2 auth regressions are rejected", () => {
  const mutations = {
    "v2-401-hint-removed": (input) => {
      input.client = input.client.replace("url.includes('/api/v2')", "false");
    },
    "upstream-evidence-dropped": (input) => {
      input.client = input.client.replaceAll("mautic/mautic#17611", "retry");
    },
    "hint-suggests-bypass": (input) => {
      input.client = input.client.replace(
        "API v2 requires a user-bound OAuth token",
        "API v2 can be retried without authorization");
    },
    "mautic-message-hidden": (input) => {
      input.client = input.client.replace("data?.message ||\n           ", "");
    },
    "auth-mode-not-tracked": (input) => {
      input.client = input.client.replace(
        "this.authMode = refreshToken ? 'refresh_token' : 'client_credentials';", "");
    },
    "project-call-removed": (input) => {
      input.projects = input.projects.replace(
        "const response = await client.v2.get('/projects', { params });",
        "const response = { data: { 'hydra:member': [] } };");
    },
    "collection-parse-hydra-only": (input) => {
      input.client = input.client.replace(
        "const member = data?.['hydra:member'] ?? data?.member;",
        "const member = data['hydra:member'];");
    },
    "empty-collection-counts-one": (input) => {
      input.client = input.client.replace(
        "return { items: data, total: data.length };",
        "return { items: data, total: 1 };");
    },
    "v1-segment-migrated-to-v2": (input) => {
      input.segments = input.segments.replace("client.v1.get('/segments'", "client.v2.get('/segments'");
    },
    "error-path-bypassed": (input) => {
      input.index = input.index.replace(
        "const message = this.apiClient.describeError(error);", "const message = 'error';");
    },
    "readme-prerequisite-removed": (input) => {
      input.readme = input.readme.replace("mautic/mautic#17611", "docs");
    },
  };
  const original = v2Inputs();
  for (const [label, mutate] of Object.entries(mutations)) {
    const input = v2Inputs();
    mutate(input);
    assert.ok(
      Object.keys(original).some((key) => input[key] !== original[key]),
      `${label}: mutation was a no-op`);
    assert.throws(() => validateV2Projects(input), undefined, label);
  }
});
