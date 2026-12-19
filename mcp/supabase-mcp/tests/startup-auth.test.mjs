// Startup/authentication configuration regression for the Supabase MCP.
//
// Encodes the requirements observed on the Git-backed candidate: the server
// refuses to start without SUPABASE_URL and the anon key (and without a JWT
// secret in HTTP mode), /health stays public, /mcp requires a verified HS256
// Supabase JWT, and the Coolify template supplies every credential as a runtime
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
const TEMPLATE = "../../ops/coolify/supabase-mcp.compose.yaml";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function validate({ index, httpServer, authMiddleware, dockerfile, template }) {
  // Startup: required inputs are fatal, never a half-configured server.
  assert.match(index, /if \(!options\.url\) \{[\s\S]*?throw new Error\('Supabase URL is required\.'\);/);
  assert.match(index, /if \(!options\.anonKey\) \{[\s\S]*?throw new Error\('Supabase Anon Key is required\.'\);/);
  assert.match(index, /if \(transport === 'http' && !options\.jwtSecret\) \{[\s\S]*?throw new Error\('JWT secret is required for HTTP mode\.'\);/);
  assert.match(index, /if \(transport !== 'stdio' && transport !== 'http'\) \{/);
  // Port/host are explicit transport options.
  assert.match(index, /\.option\('--transport <type>'/);
  assert.match(index, /\.option\('--port <number>'/);
  assert.match(index, /\.option\('--host <string>'/);
  // Authentication: public health, then JWT on every /mcp method.
  assert.match(httpServer, /this\.app\.get\('\/health', \(_req: Request, res: Response\) => \{\n            res\.json\(\{ status: 'healthy' \}\);/);
  assert.match(httpServer, /const authMiddleware = createAuthMiddleware\(this\.options\.jwtSecret\);\n        this\.app\.use\('\/mcp', authMiddleware\);/);
  assert.ok(httpServer.indexOf("this.app.get('/health'") < httpServer.indexOf("this.app.use('/mcp', authMiddleware)"));
  assert.match(authMiddleware, /if \(!authHeader\) \{[\s\S]*?res\.status\(401\)/);
  assert.match(authMiddleware, /if \(!authHeader\.startsWith\('Bearer '\)\) \{[\s\S]*?res\.status\(401\)/);
  assert.match(authMiddleware, /jwt\.verify\(token, jwtSecret, \{\n                algorithms: \['HS256'\],\n            \}\)/);
  // Image health probe and non-root runtime.
  assert.match(dockerfile, /EXPOSE 3100/);
  assert.match(dockerfile, /HEALTHCHECK[\s\S]*127\.0\.0\.1:3100\/health/);
  assert.match(dockerfile, /USER mcp/);
  // Image default: authenticated HTTP on the shipped port and address, so a
  // Dockerfile-based candidate serves /health and /mcp like production.
  // Explicit `--transport stdio` stays available for trusted CLI clients.
  assert.match(dockerfile, /^CMD \["bun", "run", "dist\/index\.js", "--transport", "http", "--port", "3100", "--host", "0\.0\.0\.0"\]$/m);
  // The runtime smoke parses that same CMD and runs during the image build.
  assert.match(dockerfile, /RUN bun tests\/runtime-http-auth\.mjs/);
  // Coolify template: HTTP transport on the shipped port; credentials by name.
  assert.match(template, /--transport", "http", "--port", "3100", "--host", "0\.0\.0\.0"/);
  for (const name of ["SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_AUTH_JWT_SECRET"]) {
    assert.match(template, new RegExp(`${name}: "\\$\\{${name}\\}"`), name);
  }
  assert.doesNotMatch(template, SECRET);
}

const inputs = () => ({
  index: read("src/index.ts"),
  httpServer: read("src/server/http-server.ts"),
  authMiddleware: read("src/server/auth-middleware.ts"),
  dockerfile: read("Dockerfile"),
  template: read(TEMPLATE),
});

test("supabase startup inputs, JWT gate and Coolify references are preserved", () => {
  validate(inputs());
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "url-check-removed": (input) => {
      input.index = input.index.replace("if (!options.url) {", "if (false) {");
    },
    "jwt-secret-not-required-for-http": (input) => {
      input.index = input.index.replace("if (transport === 'http' && !options.jwtSecret) {", "if (false) {");
    },
    "auth-middleware-not-mounted": (input) => {
      input.httpServer = input.httpServer.replace("this.app.use('/mcp', authMiddleware);", "");
    },
    "unverified-jwt": (input) => {
      input.authMiddleware = input.authMiddleware.replace(
        "jwt.verify(token, jwtSecret, {\n                algorithms: ['HS256'],\n            })", "jwt.decode(token)");
    },
    "wrong-health-path": (input) => {
      input.dockerfile = input.dockerfile.replace("127.0.0.1:3100/health", "127.0.0.1:3100/mcp");
    },
    "image-default-stdio": (input) => {
      input.dockerfile = input.dockerfile.replace('"--transport", "http"', '"--transport", "stdio"');
    },
    "runtime-smoke-not-run": (input) => {
      input.dockerfile = input.dockerfile.replace("RUN bun tests/runtime-http-auth.mjs\n", "");
    },
    "literal-service-key": (input) => {
      input.template = input.template.replace(
        'SUPABASE_SERVICE_ROLE_KEY: "${SUPABASE_SERVICE_ROLE_KEY}"',
        'SUPABASE_SERVICE_ROLE_KEY: "not-a-real-key"');
      input.template = input.template.replace(
        'SUPABASE_AUTH_JWT_SECRET: "${SUPABASE_AUTH_JWT_SECRET}"',
        'SUPABASE_AUTH_JWT_SECRET: "not-a-real-secret"');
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
