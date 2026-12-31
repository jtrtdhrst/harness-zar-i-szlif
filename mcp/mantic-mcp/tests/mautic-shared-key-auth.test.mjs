import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  resolveBinding,
  validateMauticArgs,
  MAUTIC_READ_ALLOWED_TOOLS,
  MAUTIC_EDIT_ALLOWED_TOOLS,
  MAUTIC_READ_ALLOWED_ARGS,
  MAUTIC_EDIT_ALLOWED_ARGS,
} from "../bridge-auth.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
function read(relative) { return readFileSync(join(root, relative), "utf8"); }
function reqFor(path, token) { return { url: path, headers: { authorization: "Bearer " + token } }; }

test("shared Mautic key resolves only on the two scoped paths", function () {
  assert.equal(resolveBinding(reqFor("/mcp/mautic-read", "shared"), "bridge", "product", "shared", "shared").scope, "mautic-read");
  assert.equal(resolveBinding(reqFor("/mcp/mautic-edit", "shared"), "bridge", "product", "shared", "shared").scope, "mautic-edit");
  assert.equal(resolveBinding(reqFor("/mcp", "shared"), "bridge", "product", "shared", "shared").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp/mautic-read", "wrong"), "bridge", "product", "shared", "shared").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp", "bridge"), "bridge", "product", "shared", "shared").scope, "bridge");
  assert.equal(resolveBinding(reqFor("/mcp", "product"), "bridge", "product", "shared", "shared").scope, "product-host");
  assert.equal(resolveBinding(reqFor("/mcp/mautic-read", "legacy-read"), "bridge", "product", "legacy-read", "legacy-edit").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp/mautic-edit", "legacy-edit"), "bridge", "product", "legacy-read", "legacy-edit").authorized, false);
});

test("read and edit scope allowlists stay narrow", function () {
  assert.deepEqual([...MAUTIC_READ_ALLOWED_TOOLS].sort(), ["get_contact", "get_instance_identity", "list_segments", "search_contacts"]);
  assert.deepEqual([...MAUTIC_EDIT_ALLOWED_TOOLS].sort(), ["add_contact_points", "add_contact_tags", "create_contact", "create_tag", "list_tags", "update_contact"]);
  const editScoped = MAUTIC_READ_ALLOWED_TOOLS.concat(MAUTIC_EDIT_ALLOWED_TOOLS);
  assert.equal(editScoped.includes("remove_contact_tags"), false);
  assert.equal(editScoped.includes("delete_contact"), false);
  assert.equal(editScoped.includes("subtract_contact_points"), false);
  assert.equal(MAUTIC_READ_ALLOWED_TOOLS.includes("list_tags"), false);
  assert.equal(MAUTIC_READ_ALLOWED_TOOLS.includes("create_tag"), false);
  assert.equal(MAUTIC_READ_ALLOWED_TOOLS.includes("add_contact_tags"), false);
  assert.equal(MAUTIC_READ_ALLOWED_TOOLS.includes("add_contact_points"), false);
});

test("Mautic argument validation covers read tools and edit-only tag and point tools", function () {
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "get_instance_identity", {}).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "get_instance_identity", { id: 1 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "list_segments", { search: "x", limit: 10, start: 0, publishedOnly: true }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "list_segments", { limit: 201 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "list_segments", { publishedOnly: "yes" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "create_tag", { tag: "x" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "list_tags", { search: "x", limit: 10 }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "list_tags", { limit: 201 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_tag", { tag: "x" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_tag", {}).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_tag", { tag: " " }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: ["x"] }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: [] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: [" "] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: [{ x: 1 }] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 0, tags: ["x"] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: 5, eventName: "e", actionName: "a" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: 0 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: -1 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: "2", points: 5 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: 5, eventName: "" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 2, tags: ["x"] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 2, firstName: "Ada" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_contact", { email: "a@example.invalid" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_contact", { email: "a@example.invalid", consent: true }).ok, false);
});

test("bridge and auth sources keep shared token and scoped allowlists wired", function () {
  const bridge = read("bridge.mjs");
  const bridgeAuth = read("bridge-auth.mjs");
  const mauticAuth = read("mautic-auth.mjs");
  assert.equal(bridge.includes("resolveBinding(req, BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, MAUTIC_READ_TOKEN, MAUTIC_EDIT_TOKEN)"), true);
  assert.equal(bridge.includes("new Set(MAUTIC_READ_ALLOWED_TOOLS)"), true);
  assert.equal(bridge.includes("new Set(MAUTIC_READ_ALLOWED_TOOLS.concat(MAUTIC_EDIT_ALLOWED_TOOLS))"), true);
  assert.equal(bridge.includes("validateMauticArgs(allowedArgs, toolName, request.params.arguments)"), true);
  assert.equal(bridgeAuth.includes(`export * from "./mautic-auth.mjs";`), true);
  assert.equal(bridgeAuth.includes("mauticReadToken && authorized"), false);
  assert.equal(mauticAuth.includes("process.env.MAUTIC_MCP_TOKEN"), true);
});

function runLegacyOnlyBridge(extraEnv) {
  return new Promise(function (resolve, reject) {
    const env = Object.assign({}, process.env, {
      BRIDGE_HOST: "127.0.0.1",
      BRIDGE_PORT: "0",
      BRIDGE_TOKEN: "bridge-token",
      PRODUCT_HOST_TOKEN: "product-token",
      MAUTIC_MCP_TOKEN: "",
      MAUTIC_READ_TOKEN: "",
      MAUTIC_EDIT_TOKEN: "",
    }, extraEnv);
    const proc = spawn(process.execPath, ["bridge.mjs"], {
      cwd: root,
      env: env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stderr = "";
    proc.stderr.on("data", function (chunk) { stderr += chunk.toString(); });
    const timer = setTimeout(function () { proc.kill("SIGTERM"); reject(new Error("bridge did not exit for legacy-only env")); }, 10000);
    proc.on("exit", function (code) { clearTimeout(timer); resolve({ code: code, stderr: stderr }); });
  });
}

test("legacy-only Mautic tokens are rejected at startup", async function () {
  for (const extra of [{ MAUTIC_READ_TOKEN: "legacy-read" }, { MAUTIC_EDIT_TOKEN: "legacy-edit" }]) {
    const result = await runLegacyOnlyBridge(extra);
    assert.equal(result.code, 1);
    assert.match(result.stderr, /MAUTIC_MCP_TOKEN is required/);
    assert.match(result.stderr, /legacy MAUTIC_READ_TOKEN and MAUTIC_EDIT_TOKEN are not accepted/);
  }
});
