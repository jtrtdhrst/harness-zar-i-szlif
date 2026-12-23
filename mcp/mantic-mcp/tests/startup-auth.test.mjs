// Startup/authentication configuration regression for the Mantic MCP bridge,
// plus the contact payload, tag and instance-identity regressions (ZARI-727).
//
// Encodes the requirements observed on the Git-backed candidate: the bridge
// refuses to start without a nonempty BRIDGE_TOKEN, serves /health publicly,
// requires that token as a bearer on /mcp (anonymous and invalid requests are
// denied), never forwards the token to the stdio child, and relays the upstream
// tool list without truncation. The Mautic credentials stay runtime references
// in the Coolify template. Behavioral cases use synthetic fixtures only and
// stay dependency-free by exercising bridge-auth.mjs directly.
//
// The tool-layer sections import the compiled server, so `npm test` builds
// first. They are kept in this already-classified suite because adding new
// tracked files under mcp/mantic-mcp/ would require an ops watch-path contract
// update that this issue's MCP-only scope does not authorize.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { AxiosError } from "axios";
import { authorized, startupToken } from "../bridge-auth.mjs";
import { toolDefinitions as contactDefinitions, toolHandlers as contactHandlers } from "../build/tools/contacts.js";
import { toolHandlers as businessHandlers } from "../build/tools/business.js";
import { toolDefinitions as identityDefinitions, toolHandlers as identityHandlers } from "../build/tools/instance.js";
import { McpError } from "../build/errors.js";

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

// --- Contact payload translation (ZARI-727) ---
//
// Mautic addresses contact fields by its own aliases (firstname, lastname,
// company_size, ...). The MCP surface advertises camelCase names and a nested
// customFields object that the provider silently ignores while answering 200.

const TAG = "TEST-ZARI-727-WELCOME";

/** Build an axios-compatible error so the provider error path is exercised normally. */
function axiosError(status, data = {}) {
  const error = new AxiosError(`Request failed with status code ${status}`);
  error.response = { status, data, headers: {}, config: {} };
  error.status = status;
  return error;
}

/** Return responses in order, repeating the last one when exhausted. */
function sequence(responses) {
  let index = 0;
  return () => {
    const entry = responses[Math.min(index, responses.length - 1)];
    index += 1;
    if (entry instanceof Error) throw entry;
    return entry;
  };
}

/** Recording fake of the MauticApiClient surface the handlers touch. No network. */
function mockClient({
  baseUrl = "https://mautic.example.pl/api/",
  accessToken = "ACCESS-TOKEN-SHOULD-NEVER-LEAK",
  clientSecret = "CLIENT-SECRET-SHOULD-NEVER-LEAK",
  routes = {},
  exposeBaseUrl = true,
} = {}) {
  const calls = [];
  const resolve = (surface, method, path) => {
    const key = `${surface}:${method}:${path}`;
    const route = routes[key] ?? routes[`${surface}:${method}:*`];
    if (route === undefined) throw new Error(`unexpected Mautic request: ${key}`);
    if (route instanceof Error) throw route;
    return typeof route === "function" ? route() : route;
  };
  const instance = (surface) => ({
    async get(path, config) {
      calls.push({ surface, method: "GET", path, config });
      return resolve(surface, "GET", path);
    },
    async post(path, body, config) {
      calls.push({ surface, method: "POST", path, body, config });
      return resolve(surface, "POST", path);
    },
    async patch(path, body, config) {
      calls.push({ surface, method: "PATCH", path, body, config });
      return resolve(surface, "PATCH", path);
    },
    async put(path, body, config) {
      calls.push({ surface, method: "PUT", path, body, config });
      return resolve(surface, "PUT", path);
    },
    async delete(path, config) {
      calls.push({ surface, method: "DELETE", path, config });
      return resolve(surface, "DELETE", path);
    },
  });
  const client = { calls, accessToken, clientSecret, v1: instance("v1"), v2: instance("v2") };
  if (exposeBaseUrl) client.getBaseUrl = () => baseUrl;
  return client;
}

test("create_contact flattens customFields and maps MCP aliases to Mautic aliases", async () => {
  const client = mockClient({
    routes: {
      "v1:POST:/contacts/new": { status: 200, data: { contact: { id: 7, email: "fixture@example.invalid" } } },
      "v1:GET:/contacts/7": { status: 200, data: { contact: { id: 7, tags: [TAG] } } },
    },
  });

  await contactHandlers.create_contact(client, {
    email: "fixture@example.invalid",
    firstName: "Fixture",
    lastName: "Person",
    customFields: { tags: [TAG], company_size: "3" },
  });

  const [created] = client.calls.filter((call) => call.method === "POST");
  assert.equal(created.path, "/contacts/new");
  assert.equal("customFields" in created.body, false, "the nested customFields object must never be sent");
  assert.equal("firstName" in created.body, false, "the MCP camelCase alias must not reach the provider");
  assert.equal(created.body.firstname, "Fixture");
  assert.equal(created.body.lastname, "Person");
  assert.deepEqual(created.body.tags, [TAG]);
  assert.equal(created.body.company_size, "3", "custom field aliases belong at the top level");
});

test("explicit top-level arguments win over customFields for the same Mautic field", async () => {
  const client = mockClient({
    routes: { "v1:POST:/contacts/new": { status: 200, data: { contact: { id: 8 } } } },
  });

  await contactHandlers.create_contact(client, {
    email: "fixture@example.invalid",
    firstName: "Top",
    customFields: { firstname: "Nested", company_size: "3" },
  });

  const [created] = client.calls;
  assert.equal(created.body.firstname, "Top");
  assert.equal(created.body.company_size, "3");
});

test("conflicting alias and canonical values in the same layer are rejected, not silently dropped", async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () => contactHandlers.create_contact(client, { email: "fixture@example.invalid", firstName: "One", firstname: "Two" }),
    /Conflicting values for Mautic contact field 'firstname'/,
  );
  assert.equal(client.calls.length, 0, "invalid input must not reach the provider");
});

test("customFields must be an object", async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () => contactHandlers.create_contact(client, { email: "a@example.invalid", customFields: ["tags"] }),
    /customFields must be an object/,
  );
  assert.equal(client.calls.length, 0);
});

test("update_contact sends one edit request with the flattened body and confirms tags", async () => {
  const client = mockClient({
    routes: {
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
      "v1:GET:/contacts/2": { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
    },
  });

  const result = await contactHandlers.update_contact(client, {
    id: 2,
    lastName: "Renamed",
    customFields: { tags: [TAG] },
  });

  const patches = client.calls.filter((call) => call.method === "PATCH");
  assert.equal(patches.length, 1);
  assert.equal(patches[0].path, "/contacts/2/edit");
  assert.equal("id" in patches[0].body, false, "id belongs in the path, not the body");
  assert.equal(patches[0].body.lastname, "Renamed");
  assert.deepEqual(patches[0].body.tags, [TAG]);
  assert.match(result.content[0].text, /Confirmed tags \(read back\)/);
});

test("update_contact tags replace the set instead of merging it", async () => {
  const client = mockClient({
    routes: {
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
      "v1:GET:/contacts/2": { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
    },
  });

  // The pre-existing tag set is never read: a replacement does not need it.
  await contactHandlers.update_contact(client, { id: 2, tags: [TAG] });

  assert.equal(client.calls.filter((call) => call.method === "GET").length, 1, "only the read-back after the write");
  assert.deepEqual(client.calls[0].body.tags, [TAG]);
});

test("update_contact with a stale read reports an explicit error, not success", async () => {
  const client = mockClient({
    routes: {
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
      "v1:GET:/contacts/2": { status: 200, data: { contact: { id: 2, tags: [] } } },
    },
  });

  await assert.rejects(
    () => contactHandlers.update_contact(client, { id: 2, customFields: { tags: [TAG] } }),
    (error) => {
      assert.match(error.message, /not confirmed/);
      assert.doesNotMatch(error.message, /updated successfully/i);
      return true;
    },
  );
});

test("every tool that advertises customFields documents its translation", () => {
  const carriers = contactDefinitions
    .filter((definition) => "customFields" in (definition.inputSchema.properties ?? {}))
    .map((definition) => definition.name);

  assert.deepEqual(carriers.sort(), ["create_contact", "update_contact"]);
  for (const definition of contactDefinitions.filter((d) => carriers.includes(d.name))) {
    assert.match(definition.inputSchema.properties.customFields.description, /flattened into the top-level/);
  }
});

// --- Contact tag writes (ZARI-727) ---
//
// The documented v1 write is PATCH /contacts/{id}/edit with the full tag set;
// /contacts/{id}/contact/add does not exist in Mautic.

test("add_contact_tags uses the contact edit route with the merged set, never the invented /contact/add path", async () => {
  const client = mockClient({
    routes: {
      "v1:GET:/contacts/2": sequence([
        { status: 200, data: { contact: { id: 2, tags: ["existing-tag"] } } },
        { status: 200, data: { contact: { id: 2, tags: ["existing-tag", TAG] } } },
      ]),
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
    },
  });

  const result = await businessHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] });

  const patched = client.calls.filter((call) => call.method === "PATCH");
  assert.equal(patched.length, 1, "exactly one tag write must be issued");
  assert.equal(patched[0].path, "/contacts/2/edit");
  assert.deepEqual(patched[0].body, { tags: ["existing-tag", TAG] });

  const invented = client.calls.filter((call) => /\/contact\/add$/.test(call.path));
  assert.equal(invented.length, 0, "the non-existent /contacts/{id}/contact/add route must not be called");

  assert.equal(result.isError, undefined);
  assert.match(result.content[0].text, /Tags confirmed on contact 2/);
  assert.match(result.content[0].text, new RegExp(TAG));
});

test("the tag write carries only tags: DNC and consent state from the contact are not resent", async () => {
  const contact = {
    id: 2,
    tags: ["existing-tag"],
    doNotContact: [{ channel: "email", reason: 2, comments: "unsubscribed" }],
    consent: [{ purpose: "marketing", status: "granted" }],
  };
  const client = mockClient({
    routes: {
      "v1:GET:/contacts/2": sequence([
        { status: 200, data: { contact } },
        { status: 200, data: { contact: { ...contact, tags: ["existing-tag", TAG] } } },
      ]),
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
    },
  });

  await businessHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] });

  const [patched] = client.calls.filter((call) => call.method === "PATCH");
  assert.deepEqual(Object.keys(patched.body), ["tags"], "a tag write must not touch DNC or consent fields");
  assert.equal("doNotContact" in patched.body, false);
  assert.equal("consent" in patched.body, false);
});

test("add_contact_tags fails when the read-back lost a pre-existing tag", async () => {
  const client = mockClient({
    routes: {
      "v1:GET:/contacts/2": sequence([
        { status: 200, data: { contact: { id: 2, tags: ["keep-me"] } } },
        { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
      ]),
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
    },
  });

  await assert.rejects(
    () => businessHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] }),
    (error) => {
      assert.ok(error instanceof McpError, "an explicit MCP error must be raised");
      assert.match(error.message, /not confirmed/);
      assert.match(error.message, /keep-me/);
      return true;
    },
  );
});

test("add_contact_tags rejects an empty tag list instead of writing an empty set", async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () => businessHandlers.add_contact_tags(client, { contactId: 2, tags: ["  ", ""] }),
    /at least one non-empty tag name/,
  );
  assert.equal(client.calls.length, 0, "no provider call may happen for invalid input");
});

test("add_contact_tags propagates a provider write failure", async () => {
  const client = mockClient({
    routes: {
      "v1:GET:/contacts/2": { status: 200, data: { contact: { id: 2, tags: [] } } },
      "v1:PATCH:/contacts/2/edit": () => {
        throw axiosError(500, { errors: [{ message: "boom" }] });
      },
    },
  });

  await assert.rejects(
    () => businessHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] }),
    /Request failed with status code 500/,
  );
});

// --- Instance and credential identity (ZARI-727) ---
//
// Read-only GET /users/self proof; a denial or an empty answer is reported as
// unverified and never claims an actor.

const IDENTITY_KEY = "get_instance_identity";

function identityPayload(result) {
  const text = result.content[0].text;
  return JSON.parse(text.slice(text.indexOf("{")));
}

test("the identity tool is read-only: no arguments, no writes", () => {
  const definition = identityDefinitions.find((item) => item.name === IDENTITY_KEY);
  assert.ok(definition, "get_instance_identity must be advertised");
  assert.deepEqual(Object.keys(definition.inputSchema.properties ?? {}), []);
});

test("identity reports base host and sanitized credential identity", async () => {
  const client = mockClient({
    routes: {
      "v1:GET:/users/self": {
        status: 200,
        data: {
          user: {
            id: 3,
            username: "lifecycle-ops",
            email: "ops@example.invalid",
            firstName: "Lifecycle",
            lastName: "Ops",
            role: { id: 1, name: "admin" },
            signature: "SHOULD NOT BE RETURNED",
          },
        },
      },
    },
  });

  const result = await identityHandlers[IDENTITY_KEY](client, {});
  const payload = identityPayload(result);

  assert.equal(payload.baseHost, "mautic.example.pl");
  assert.equal(payload.baseScheme, "https");
  assert.equal(payload.credential.available, true);
  assert.equal(payload.credential.username, "lifecycle-ops");
  assert.equal(payload.credential.role, "admin");
  assert.equal(payload.credential.signature, undefined);

  const text = result.content[0].text;
  assert.doesNotMatch(text, new RegExp(client.accessToken));
  assert.doesNotMatch(text, new RegExp(client.clientSecret));
  assert.doesNotMatch(text, /Bearer/i);
  assert.doesNotMatch(text, /authorization/i);
  assert.doesNotMatch(text, /"headers"/i);

  assert.deepEqual([...new Set(client.calls.map((call) => call.method))], ["GET"]);
  assert.deepEqual([...new Set(client.calls.map((call) => call.path))], ["/users/self"]);
});

test("a denied identity read reports unverified instead of claiming an actor", async () => {
  const client = mockClient({
    routes: {
      "v1:GET:/users/self": () => {
        throw axiosError(401, {});
      },
    },
  });

  const result = await identityHandlers[IDENTITY_KEY](client, {});
  const payload = identityPayload(result);

  assert.equal(payload.baseHost, "mautic.example.pl");
  assert.equal(payload.credential.available, false);
  assert.equal(payload.credential.status, 401);
  assert.equal(payload.credential.username, undefined);
  assert.match(payload.unverified, /no actor is claimed/);
  assert.doesNotMatch(result.content[0].text, new RegExp(client.accessToken));
});

test("an empty identity response is reported as absent, not as a verified actor", async () => {
  const client = mockClient({ routes: { "v1:GET:/users/self": { status: 200, data: { user: {} } } } });

  const payload = identityPayload(await identityHandlers[IDENTITY_KEY](client, {}));

  assert.equal(payload.credential.available, false);
  assert.equal(payload.credential.status, 200);
  assert.match(payload.credential.error, /no identity fields/);
});

test("identity still works when the host exposes no base URL accessor", async () => {
  const client = mockClient({
    exposeBaseUrl: false,
    routes: { "v1:GET:/users/self": { status: 200, data: { user: { username: "worker-user" } } } },
  });

  const payload = identityPayload(await identityHandlers[IDENTITY_KEY](client, {}));

  assert.equal(payload.baseHost, null);
  assert.equal(payload.credential.username, "worker-user");
});
