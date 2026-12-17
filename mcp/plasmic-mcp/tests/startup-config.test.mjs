// Startup/authentication configuration regression for the Plasmid MCP HTTP server.
//
// The candidate returned 401 on authenticated initialize, i.e. its auth
// configuration was incomplete. This encodes the requirement: /health stays
// public, /mcp denies every request while no token is configured (fail closed)
// and otherwise requires an exact configured bearer; the Coolify template
// supplies the token, the Plasmic session and the persistent state directory as
// runtime references. No credential is embedded and nothing is deployed.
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

function validate({ server, httpServer, dockerfile, template }) {
  // Tokens come only from configuration; no built-in default credential.
  assert.match(httpServer, /const tokens = opts\.authTokens\?\.filter\(Boolean\) \?\? \[\];/);
  assert.match(httpServer, /if \(tokens\.length === 0 \|\| !tokens\.includes\(got\)\) \{\n        res\.writeHead\(401/);
  // /health is public and precedes the authenticated /mcp route.
  const health = httpServer.indexOf('if (url.pathname === "/health")');
  assert.notEqual(health, -1);
  assert.ok(health < httpServer.indexOf('if (url.pathname !== "/mcp")'));
  // The service collects the token(s) and hands them to the HTTP server.
  assert.match(server, /const authTokens: string\[\] = \[\n  env\("MCP_AUTH_TOKEN", ""\),\n  \.\.\.\(env\("MCP_AUTH_TOKENS", ""\)\?\.split\(","\) \?\? \[\]\),\n\]\.filter\(\(t\): t is string => !!t\);/);
  assert.match(server, /httpPort,\n  authTokens,/);
  // Image starts the same server with the reconciled HTTP port as non-root.
  assert.match(dockerfile, /ENV MCP_HTTP_PORT=8091/);
  assert.match(dockerfile, /USER mcp/);
  assert.match(dockerfile, /CMD \["node", "services\/plasmic-mcp\/server\.ts"\]/);
  // Coolify template: every credential/session value is a runtime reference
  // and the persistent state volume is the existing external volume.
  for (const name of ["MCP_AUTH_TOKEN", "PLASMIC_EMAIL", "PLASMIC_PASSWORD", "PLASMIC_BASE_URL", "PLASMIC_STATE_DIR"]) {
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
      input.server = input.server.replace("httpPort,\n  authTokens,", "httpPort,");
    },
    "token-hardcoded-in-server": (input) => {
      input.server = input.server.replace('env("MCP_AUTH_TOKEN", "")', '"not-a-real-token"');
    },
    "literal-template-token": (input) => {
      input.template = input.template.replace("MCP_AUTH_TOKEN: ${MCP_AUTH_TOKEN}", "MCP_AUTH_TOKEN: not-a-real-token");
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
