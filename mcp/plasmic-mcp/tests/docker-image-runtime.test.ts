import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dockerfile = readFileSync(resolve(root, "Dockerfile"), "utf8");
const server = readFileSync(resolve(root, "libs/mcp-server/server.ts"), "utf8");

test("Git-backed Plasmic MCP image serves the declared health port by default", () => {
  assert.match(dockerfile, /^EXPOSE 8091 8092$/m);
  assert.match(dockerfile, /^ENV MCP_HTTP_PORT=8091$/m);
  assert.match(dockerfile, /^CMD \["node", "services\/plasmic-mcp\/server\.ts"\]$/m);
});

test("HTTP MCP transport refuses unauthenticated requests even with no token provisioned", () => {
  assert.match(server, /tokens\.length === 0 \|\| !tokens\.includes\(got\)/);
  assert.match(server, /res\.writeHead\(401,/);
});
