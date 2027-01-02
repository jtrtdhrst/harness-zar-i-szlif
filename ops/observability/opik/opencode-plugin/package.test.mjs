import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";

const readJSON = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));

test("OpenCode configuration selects this plugin from the protected source", () => {
  const config = readJSON("../opencode.json");
  assert.deepEqual(config.plugins, ["github:jtrtdhrst/harness-zar-i-szlif#main::path:ops/observability/opik/opencode-plugin"]);
});

test("the package includes only the server entry point and its runtime files", () => {
  const pkg = readJSON("./package.json");
  assert.equal(pkg.exports, "./index.mjs");
  assert.equal(pkg.dependencies["@opencode/plugin"], "2.5.1");
  assert.deepEqual(pkg.files, ["index.mjs", "runtime.mjs", "telemetry.mjs", "README.md"]);
  for (const file of pkg.files) assert.ok(existsSync(new URL(file, import.meta.url)), file);
});
