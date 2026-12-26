// Startup/authentication configuration regression for the Plasmid MCP HTTP server.
//
// The candidate returned 401 on authenticated initialize, i.e. its auth
// configuration was incomplete. This encodes the requirement: /health stays
// public, /mcp denies every request while no scoped policy is configured, and
// token policies are resolved per request. No credential is embedded and
// nothing is deployed.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/plasmic-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function validate({ server, httpServer, dockerfile, template, compose }) {
  // Tokens and profiles come only from protected configuration.
  assert.match(httpServer, /const tokens = opts\.authTokens\?\.filter\(Boolean\) \?\? \[\];/);
  assert.match(httpServer, /if \(tokens\.length === 0 \|\| !tokens\.includes\(got\)\) \{\n        res\.writeHead\(401/);
  // /health is public and precedes the authenticated /mcp route.
  const health = httpServer.indexOf('if (url.pathname === "/health")');
  assert.notEqual(health, -1);
  assert.ok(health < httpServer.indexOf('if (url.pathname !== "/mcp")'));
  // The service maps each configured bearer to its profile and per-request catalog.
  assert.match(server, /parsePlasmicPolicies\(env\("MCP_AUTH_POLICIES"\)\)/);
  assert.match(server, /authTokens: \[\.\.\.authPolicies\.keys\(\)\]/);
  assert.match(server, /toolsForToken: \(token\) =>/);
  assert.match(server, /tools: availableTools,/);
  // Image starts the same server with the reconciled HTTP port as non-root.
  assert.match(dockerfile, /ENV MCP_HTTP_PORT=8091/);
  assert.match(dockerfile, /Missing MCP_AUTH_POLICIES fails closed/);
  assert.match(dockerfile, /USER mcp/);
  assert.match(dockerfile, /CMD \["node", "services\/plasmic-mcp\/server\.ts"\]/);
  // The Compose service passes scoped policy JSON; credentials remain in env.
  assert.match(compose, /MCP_AUTH_POLICIES: \$\{MCP_AUTH_POLICIES\}/);
  assert.match(compose, /PLASMIC_EMAIL: \$\{PLASMIC_EMAIL\}/);
  assert.match(compose, /PLASMIC_PASSWORD: \$\{PLASMIC_PASSWORD\}/);
  // Coolify template retains the persistent state and upstream identity inputs.
  for (const name of ["PLASMIC_EMAIL", "PLASMIC_PASSWORD", "PLASMIC_BASE_URL", "PLASMIC_STATE_DIR"]) {
    assert.match(template, new RegExp(`${name}: \\$\\{${name}\\}`), name);
  }
  assert.match(template, /^volumes:\n  plasmic-mcp-state:\n    external: true\n    name: plasmic-mcp-state$/m);
  assert.match(template, /'8091'/);
  assert.doesNotMatch(template, SECRET);
}

const inputs = () => ({
  server: read("services/plasmic-mcp/server.ts"),
  httpServer: read("libs/mcp-server/server.ts"),
  dockerfile: read("Dockerfile"),
  template: read(TEMPLATE),
  compose: read("docker-compose.yml"),
});

test("plasmic startup authentication and state configuration is preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "empty-token-list-accepted": (input) => {
      input.httpServer = input.httpServer.replace(
        "if (tokens.length === 0 || !tokens.includes(got)) {", "if (false) {");
    },
    "health-behind-auth": (input) => {
      input.httpServer = input.httpServer.replace('if (url.pathname === "/health") {', 'if (false) {');
    },
    "auth-tokens-not-passed": (input) => {
      input.server = input.server.replace("authTokens: [...authPolicies.keys()],", "");
    },
    "policy-config-ignored": (input) => {
      input.server = input.server.replace(
        'parsePlasmicPolicies(env("MCP_AUTH_POLICIES"))',
        "parsePlasmicPolicies(\"\")");
    },
    "literal-compose-policy": (input) => {
      input.compose = input.compose.replace(
        "MCP_AUTH_POLICIES: ${MCP_AUTH_POLICIES}",
        "MCP_AUTH_POLICIES: {\"test\":\"not-a-real-token\"}");
    },
    "state-volume-not-external": (input) => {
      input.template = input.template.replace(
        "  plasmic-mcp-state:\n    external: true\n    name: plasmic-mcp-state",
        "  plasmic-mcp-state:\n    name: plasmic-mcp-state");
    },
    "wrong-image-port": (input) => {
      input.dockerfile = input.dockerfile.replace("ENV MCP_HTTP_PORT=8091", "ENV MCP_HTTP_PORT=9999");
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
