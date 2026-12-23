// Runtime regression for the fixed local QA mode of the Supabase MCP image.
//
// Two layers, no real credential or Coolify resource:
// 1. the exported fixed probe against a synthetic client: exact query, exact
//    backend order and no caller-controlled SQL;
// 2. the shipped CLI (`dist/index.js --qa-probe`) with synthetic env and an
//    unreachable Supabase URL: exactly one sanitized JSON line, no secret.
// Run with `bun tests/runtime-qa-probe.mjs` after a build (the Dockerfile does
// exactly that in the builder stage).
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { QA_PROBE_SQL, runLocalQaProbe } from "../src/tools/qa_authorization_probe.ts";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");

// 1. Fixed client-level behavior.
const calls = [];
const syntheticClient = {
  isPgAvailable: () => false,
  isServiceRoleAvailable: () => true,
  executeSqlWithPg: async () => {
    throw new Error("direct pg must not run when unavailable");
  },
  executeSqlViaServiceRoleRpc: async (sql, readOnly) => {
    calls.push({ sql, readOnly });
    return [{ marker: "qa-probe", n: 1 }];
  },
};
const local = await runLocalQaProbe(syntheticClient);
assert.equal(local.probe, "qa_authorization_probe");
assert.equal(local.caller_role, "local-operator");
assert.equal(local.authorized, true);
assert.equal(local.privileged_read.ok, true);
assert.equal(local.privileged_read.backend, "service_role_rpc");
assert.equal(local.privileged_read.row_count, 1);
assert.equal(calls.length, 1, "exactly one privileged read");
assert.equal(calls[0].sql, QA_PROBE_SQL, "only the fixed query is executed");
assert.equal(calls[0].readOnly, true);
assert.ok(local.does_not_prove.length > 0);
assert.ok(
  local.proves.join(" ").includes("coolify.applicationUuid"),
  "the emitted proof must name the real container label",
);
assert.ok(
  !local.proves.join(" ").includes("coolify.serviceUuid"),
  "the emitted proof must not claim a label the container does not carry",
);

// A deployment without any privileged backend still runs only the fixed path
// and reports a sanitized error category.
const noBackend = await runLocalQaProbe({
  isPgAvailable: () => false,
  isServiceRoleAvailable: () => false,
  executeSqlWithPg: async () => {
    throw new Error("unexpected");
  },
  executeSqlViaServiceRoleRpc: async () => {
    throw new Error("unexpected");
  },
});
assert.equal(noBackend.privileged_read.ok, false);
assert.equal(noBackend.privileged_read.backend, "none");
assert.equal(noBackend.privileged_read.error_category, "MCP_CONFIG_ERROR");

// 2. Shipped CLI with synthetic fixtures - never real credentials.
const env = { ...process.env };
delete env.DATABASE_URL;
env.SUPABASE_URL = "http://127.0.0.1:1";
env.SUPABASE_ANON_KEY = "synthetic-anon-not-a-credential"; // NOSONAR
env.SUPABASE_SERVICE_ROLE_KEY = "synthetic-service-role-not-a-credential"; // NOSONAR

const result = spawnSync("bun", ["run", "dist/index.js", "--qa-probe"], {
  cwd: root,
  env,
  encoding: "utf8",
  timeout: 30_000,
});
assert.equal(result.status, 0, `qa-probe CLI must exit 0: ${result.stderr}`);
// The shared SQL helper may log a progress line; the operator parses the last
// complete JSON object, so only that last line is the machine contract.
const payload = JSON.parse(result.stdout.trim().split("\n").at(-1));
assert.equal(payload.probe, "qa_authorization_probe");
assert.equal(payload.caller_role, "local-operator");
assert.equal(payload.authorized, true);
assert.equal(payload.privileged_read.attempted, true);
assert.equal(payload.privileged_read.ok, false);
assert.ok(payload.privileged_read.error_category, "an unreachable backend reports a category");
assert.ok(!result.stdout.includes("synthetic-service-role-not-a-credential"));
assert.ok(!result.stdout.includes("synthetic-anon-not-a-credential"));

console.log("runtime-qa-probe: PASS");
