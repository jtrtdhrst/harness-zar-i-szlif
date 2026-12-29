import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  startupToken,
  productHostToken,
  authorized,
  resolveBinding,
  PRODUCT_HOST_ALLOWED_TOOLS,
  PRODUCT_HOST_ALLOWED_ARGS,
  productHostAllowedArguments,
  validateProductHostArgs,
  mauticScopedToken, validateMauticArgs, MAUTIC_READ_ALLOWED_TOOLS, MAUTIC_EDIT_ALLOWED_TOOLS, MAUTIC_READ_ALLOWED_ARGS, MAUTIC_EDIT_ALLOWED_ARGS,
  productHostUnknownArguments,
} from "../bridge-auth.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");

test("Product Host token is optional and fail-closed", () => {
  for (const value of [undefined, null, "", "   "]) {
    assert.equal(productHostToken(value), null);
  }
  assert.equal(productHostToken("  scoped-token  "), "scoped-token");
});

test("Product Host token rejects an identical primary bearer", () => {
  assert.equal(productHostToken("shared-token", "shared-token"), null);
  assert.equal(productHostToken("  shared-token  ", "shared-token"), null);
  assert.equal(productHostToken("different-token", "shared-token"), "different-token");
});

test("resolveBinding distinguishes the two bearers", () => {
  const bridge = "bridge-token";
  const scoped = "scoped-token";
  const req = (token) => ({ headers: { authorization: `Bearer ${token}` } });
  assert.equal(resolveBinding(req(bridge), bridge, scoped).scope, "bridge");
  assert.equal(resolveBinding(req(scoped), bridge, scoped).scope, "product-host");
  assert.equal(resolveBinding(req("wrong"), bridge, scoped).authorized, false);
});

test("Product Host allowlist contains only the agreed contact/tag tools", () => {
  assert.deepEqual([...PRODUCT_HOST_ALLOWED_TOOLS].sort(), [
    "add_contact_tags",
    "create_contact",
    "get_contact",
    "list_tags",
    "search_contacts",
    "update_contact",
  ]);
});

test("Product Host argument allowlist permits declared arguments only", () => {
  const ok = validateProductHostArgs("create_contact", {
    email: "a@example.invalid",
    firstName: "A",
    tags: ["product-registered"],
  });
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.unknown, []);

  const denied = validateProductHostArgs("create_contact", {
    email: "a@example.invalid",
    customFields: { company_size: "3" },
    doNotContact: [{ channel: "email" }],
    consent: [{ purpose: "marketing" }],
    arbitrary: true,
  });
  assert.equal(denied.ok, false);
  assert.ok(denied.unknown.includes("customFields"));
  assert.ok(denied.unknown.includes("doNotContact"));
  assert.ok(denied.unknown.includes("consent"));
  assert.ok(denied.unknown.includes("arbitrary"));
});

test("Product Host update_contact cannot replace tags or pass custom fields", () => {
  assert.equal(validateProductHostArgs("update_contact", { id: 1, tags: ["x"] }).ok, false);
  assert.equal(validateProductHostArgs("update_contact", { id: 1, customFields: {} }).ok, false);
  assert.equal(validateProductHostArgs("update_contact", { id: 1, email: "b@example.invalid" }).ok, true);
});

test("Product Host rejects arguments for tools outside the allowlist", () => {
  assert.equal(productHostAllowedArguments("delete_contact"), null);
  assert.equal(validateProductHostArgs("delete_contact", {}).toolAllowed, false);
  assert.equal(validateProductHostArgs("delete_contact", {}).ok, false);
});

test("Product Host rejects non-object argument payloads", () => {
  assert.equal(validateProductHostArgs("get_contact", "id=1").ok, false);
  assert.deepEqual(productHostUnknownArguments("get_contact", ["id"]), ["<invalid>"]);
});

test("bridge source rejects identical scoped bearer and validates args before upstream", () => {
  const bridge = read("bridge.mjs");
  assert.match(bridge, /RAW_PRODUCT_HOST_TOKEN/);
  assert.match(bridge, /RAW_PRODUCT_HOST_TOKEN === BRIDGE_TOKEN/);
  assert.match(bridge, /process\.exit\(1\)/);
  assert.match(bridge, /validateProductHostArgs\(toolName, request\.params\.arguments\)/);
  const upstreamCall = bridge.indexOf("await callUpstreamTool(toolName, request.params.arguments, retry)");
  const productValidation = bridge.indexOf("validateProductHostArgs(toolName, request.params.arguments)");
  assert.ok(productValidation >= 0 && productValidation < upstreamCall,
    "argument validation must precede upstream invocation");
  assert.match(bridge, /delete env\.PRODUCT_HOST_TOKEN;/);
  assert.match(bridge, /delete env\.PRODUCT_HOST_BRIDGE_TOKEN;/);
});

test("Mautic scoped credentials and arguments fail closed", function () {
  assert.equal(mauticScopedToken("read", ["read"]), null);
  assert.equal(mauticScopedToken("", ["other"]), null);
  assert.equal(mauticScopedToken("read", ["other"]), "read");
  assert.equal(MAUTIC_READ_ALLOWED_TOOLS.includes("create_contact"), false);
  assert.equal(MAUTIC_EDIT_ALLOWED_TOOLS.includes("update_contact"), true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "get_contact", { id: 1 }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "create_contact", { email: "a@example.invalid" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1, email: { consent: true } }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1, consent: true }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1, tags: ["x"] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1, firstName: "Ada" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "search_contacts", { limit: 201 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "search_contacts", { orderByDir: "invalid" }).ok, false);
  var req = function (token) { return { headers: { authorization: "Bearer " + token } }; };
  assert.equal(resolveBinding(req("read"), "bridge", "product", "read", "edit").scope, "mautic-read");
  assert.equal(resolveBinding(req("edit"), "bridge", "product", "read", "edit").scope, "mautic-edit");
  assert.equal(resolveBinding(req("unknown"), "bridge", "product", "read", "edit").authorized, false);
});

test("Mautic bridge applies discovery allowlists and validates before upstream calls", function () {
  const bridge = read("bridge.mjs");
  assert.match(bridge, /new Set\(MAUTIC_READ_ALLOWED_TOOLS\)/);
  assert.match(bridge, /new Set\(MAUTIC_READ_ALLOWED_TOOLS.concat\(MAUTIC_EDIT_ALLOWED_TOOLS\)\)/);
  assert.match(bridge, /resolveBinding\(req, BRIDGE_TOKEN, PRODUCT_HOST_TOKEN, MAUTIC_READ_TOKEN, MAUTIC_EDIT_TOKEN\)/);
  const validation = bridge.indexOf("validateMauticArgs(allowedArgs, toolName, request.params.arguments)");
  const upstream = bridge.indexOf("await callUpstreamTool(toolName, request.params.arguments, retry)");
  assert.ok(validation >= 0 && validation < upstream);
});
