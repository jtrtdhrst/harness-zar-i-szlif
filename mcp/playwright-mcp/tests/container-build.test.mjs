import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const dir = dirname(dirname(fileURLToPath(import.meta.url)));
test("build pins exact MCP and transitive browser revision", () => {
  const pkg = JSON.parse(readFileSync(join(dir, "package.json"), "utf8"));
  const lock = JSON.parse(readFileSync(join(dir, "package-lock.json"), "utf8"));
  assert.equal(lock.packages[""].dependencies["@playwright/mcp"], pkg.dependencies["@playwright/mcp"]);
  assert.equal(lock.packages["node_modules/@playwright/mcp"].version, pkg.dependencies["@playwright/mcp"]);
  const revision = lock.packages["node_modules/@playwright/mcp"].dependencies.playwright;
  assert.equal(lock.packages["node_modules/playwright"].version, revision);
  assert.equal(lock.packages["node_modules/playwright-core"].version, revision);
  assert.match(revision, /^\d+\.\d+\.\d+(?:-[\w.-]+)?$/);
});
test("image uses npm ci and fails closed on an unlaunchable browser", () => {
  const d = readFileSync(join(dir, "Dockerfile"), "utf8");
  assert.match(d, /^FROM node:24-bookworm-slim@sha256:[0-9a-f]{64}$/m);
  assert.doesNotMatch(d, /mcr\.microsoft\.com\/playwright/);
  assert.match(d, /COPY package\.json package-lock\.json/);
  assert.match(d, /npm ci --omit=dev/);
  assert.doesNotMatch(d, /npm install --omit=dev/);
  assert.match(d, /npx playwright install --with-deps chromium/);
  assert.match(d, /apt-get install -y --no-install-recommends curl/);
  assert.match(d, /rm -rf \/var\/lib\/apt\/lists/);
  assert.match(d, /timeout 90s node -e/);
  assert.match(d, /chromium\.launch/);
  assert.match(d, /page\.goto\("data:text\/html,/);
  assert.match(d, /browser\.close/);
});

test("image smoke rejects missing full Chromium before starting MCP", async () => {
  const { spawnSync } = await import("node:child_process");
  const smoke = "tests/image-smoke.mjs";
  const result = spawnSync(process.execPath, [smoke], {
    cwd: dir, encoding: "utf8", timeout: 5000,
    env: { ...process.env, PLAYWRIGHT_BROWSERS_PATH: join(dir, "missing-browsers") },
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /ENOENT.*missing-browsers.*chromium-/);
  assert.ok(readFileSync(join(dir, "Dockerfile"), "utf8").includes("timeout 90s node " + smoke));
});
