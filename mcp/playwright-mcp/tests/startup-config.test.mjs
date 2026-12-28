// Startup/authentication configuration regression for the Playwright MCP proxy.
//
// The runtime auth/session behaviour is already covered by idle-proxy.test.mjs.
// This file covers the remaining startup configuration: /healthz fails closed
// (503) until a strong MCP_AUTH_TOKEN is configured, MCP traffic is rejected
// with 401 without a valid bearer, the proxy token never reaches the browser
// backend, and the Coolify template supplies the token as a runtime reference.
// No credential is embedded and nothing is deployed.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const TEMPLATE = "../../ops/coolify/playwright-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function validate({ proxy, dockerfile, template }) {
  // The token is required configuration, and a short token is not accepted.
  assert.match(proxy, /const AUTH_TOKEN = \(process\.env\.MCP_AUTH_TOKEN \|\| ""\)\.trim\(\);/);
  assert.match(proxy, /const AUTH_CONFIGURED = AUTH_EXPECTED\.length >= 32;/);
  // Bearer auth is exact-length and constant-time, and fails closed.
  assert.match(proxy, /if \(!AUTH_CONFIGURED \|\| typeof header !== "string" \|\| !header\.startsWith\("Bearer "\)\) return false;/);
  assert.match(proxy, /actual\.length === AUTH_EXPECTED\.length && timingSafeEqual\(actual, AUTH_EXPECTED\)/);
  // /healthz reports 503 until authentication is configured.
  assert.match(proxy, /if \(url\.pathname === "\/healthz"\) \{\n    clientRes\.writeHead\(AUTH_CONFIGURED \? 200 : 503/);
  // Unauthorized MCP traffic is denied with 401.
  assert.match(proxy, /clientRes\.writeHead\(401, \{ "content-type": "application\/json", "cache-control": "no-store" \}\)/);
  // The proxy credential must never be forwarded to the browser backend.
  assert.match(proxy, /const env = \{ \.\.\.process\.env \};\n  delete env\.MCP_AUTH_TOKEN;/);
  // Image health probe targets the same fail-closed endpoint.
  assert.match(dockerfile, /HEALTHCHECK[\s\S]*8932\/healthz/);
  assert.match(dockerfile, /ENTRYPOINT \["node", "\/app\/idle-proxy\.cjs"\]/);
  // Coolify template: runtime reference with no default secret, shipped ports.
  assert.match(template, /MCP_AUTH_TOKEN: '\$\{PLAYWRIGHT_MCP_TOKEN:-\}'/);
  assert.match(template, /LISTEN_PORTS: '8932,8761'/);
  assert.match(template, /connect\(8932,'127\.0\.0\.1'\)/);
  // Docker's init process must reap orphaned Chromium children after idle stop.
  assert.match(template, /^    init: true$/m);
  assert.doesNotMatch(template, SECRET);
}

const inputs = () => ({
  proxy: read("idle-proxy.cjs"),
  dockerfile: read("Dockerfile"),
  template: read(TEMPLATE),
});

test("playwright startup authentication configuration is preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "weak-token-accepted": (input) => {
      input.proxy = input.proxy.replace("AUTH_EXPECTED.length >= 32", "AUTH_EXPECTED.length >= 0");
    },
    "health-open-without-token": (input) => {
      input.proxy = input.proxy.replace("AUTH_CONFIGURED ? 200 : 503", "200");
    },
    "token-forwarded-to-backend": (input) => {
      input.proxy = input.proxy.replace("  delete env.MCP_AUTH_TOKEN;\n", "");
    },
    "non-constant-time-compare": (input) => {
      input.proxy = input.proxy.replace(
        "actual.length === AUTH_EXPECTED.length && timingSafeEqual(actual, AUTH_EXPECTED)",
        "header === 'Bearer ' + AUTH_TOKEN");
    },
    "literal-template-token": (input) => {
      input.template = input.template.replace(
        "MCP_AUTH_TOKEN: '${PLAYWRIGHT_MCP_TOKEN:-}'",
        "MCP_AUTH_TOKEN: 'not-a-real-token'");
    },
    "init-reaper-disabled": (input) => {
      input.template = input.template.replace("    init: true\n", "");
    },
    "wrong-health-port": (input) => {
      input.dockerfile = input.dockerfile.replace("8932/healthz", "9999/healthz");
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
