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
  hasDuplicateTokens,
  mauticScopedToken,
  validateMauticArgs,
  PRODUCT_HOST_ALLOWED_TOOLS,
  PRODUCT_HOST_ALLOWED_ARGS,
  productHostAllowedArguments,
  validateProductHostArgs,
  productHostUnknownArguments,
  MAUTIC_READ_ALLOWED_TOOLS,
  MAUTIC_EDIT_ALLOWED_TOOLS,
  MAUTIC_READ_ALLOWED_ARGS,
  MAUTIC_EDIT_ALLOWED_ARGS,
} from "../bridge-auth.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
function read(relative) { return readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n"); }
function reqFor(path, token) { return { url: path, headers: { authorization: "Bearer " + token } }; }

test("Product Host token is optional and rejects an identical primary bearer", function () {
  for (const value of [undefined, null, "", "   "]) assert.equal(productHostToken(value), null);
  assert.equal(productHostToken("  scoped-token  "), "scoped-token");
  assert.equal(productHostToken("shared-token", "shared-token"), null);
  assert.equal(productHostToken("different-token", "shared-token"), "different-token");
});

test("resolveBinding preserves Product Host and accepts only shared Mautic keys on scoped paths", function () {
  assert.equal(resolveBinding(reqFor("/mcp", "bridge-token"), "bridge-token", "product-token", "shared-token", "shared-token").scope, "bridge");
  assert.equal(resolveBinding(reqFor("/mcp", "product-token"), "bridge-token", "product-token", "shared-token", "shared-token").scope, "product-host");
  assert.equal(resolveBinding(reqFor("/mcp", "product-token"), "bridge-token", "product-token").scope, "product-host");
  assert.equal(resolveBinding(reqFor("/mcp", "wrong"), "bridge-token", "product-token", "shared-token", "shared-token").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp/mautic-read", "shared-token"), "bridge-token", "product-token", "shared-token", "shared-token").scope, "mautic-read");
  assert.equal(resolveBinding(reqFor("/mcp/mautic-edit", "shared-token"), "bridge-token", "product-token", "shared-token", "shared-token").scope, "mautic-edit");
  assert.equal(resolveBinding(reqFor("/mcp", "shared-token"), "bridge-token", "product-token", "shared-token", "shared-token").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp/mautic-read", "legacy-read"), "bridge-token", "product-token", "legacy-read", "legacy-edit").authorized, false);
  assert.equal(resolveBinding(reqFor("/mcp/mautic-edit", "legacy-edit"), "bridge-token", "product-token", "legacy-read", "legacy-edit").authorized, false);
});

test("Product Host allowlist and argument boundaries stay intact", function () {
  assert.deepEqual([...PRODUCT_HOST_ALLOWED_TOOLS].sort(), ["add_contact_tags", "create_contact", "get_contact", "list_tags", "search_contacts", "update_contact"]);
  assert.deepEqual(Object.keys(PRODUCT_HOST_ALLOWED_ARGS).sort(), ["add_contact_tags", "create_contact", "get_contact", "list_tags", "search_contacts", "update_contact"]);
  const ok = validateProductHostArgs("create_contact", { email: "a@example.invalid", firstName: "A", tags: ["product-registered"] });
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.unknown, []);
  const denied = validateProductHostArgs("create_contact", { email: "a@example.invalid", customFields: {}, doNotContact: [], consent: [], arbitrary: true });
  assert.equal(denied.ok, false);
  for (const key of ["customFields", "doNotContact", "consent", "arbitrary"]) assert.equal(denied.unknown.includes(key), true);
  assert.equal(validateProductHostArgs("update_contact", { id: 1, tags: ["x"] }).ok, false);
  assert.equal(validateProductHostArgs("update_contact", { id: 1, customFields: {} }).ok, false);
  assert.equal(validateProductHostArgs("update_contact", { id: 1, email: "b@example.invalid" }).ok, true);
  assert.equal(productHostAllowedArguments("delete_contact"), null);
  assert.equal(validateProductHostArgs("delete_contact", {}).toolAllowed, false);
  assert.equal(validateProductHostArgs("get_contact", "id=1").ok, false);
  assert.deepEqual(productHostUnknownArguments("get_contact", ["id"]), ["<invalid>"]);
});

test("Mautic shared credentials and scoped arguments fail closed", function () {
  assert.equal(mauticScopedToken("same", ["same"]), null);
  assert.equal(mauticScopedToken("", ["other"]), null);
  assert.equal(mauticScopedToken("shared", ["bridge", "product"]), "shared");
  assert.equal(hasDuplicateTokens(["bridge", "product", "shared"]), false);
  assert.equal(hasDuplicateTokens(["bridge", "product", "bridge"]), true);
  assert.deepEqual([...MAUTIC_READ_ALLOWED_TOOLS].sort(), ["get_contact", "get_instance_identity", "list_segments", "search_contacts"]);
  assert.deepEqual([...MAUTIC_EDIT_ALLOWED_TOOLS].sort(), ["add_contact_points", "add_contact_tags", "create_contact", "create_tag", "list_tags", "update_contact"]);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "get_contact", { id: 1 }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "get_instance_identity", {}).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "list_segments", { limit: 10, publishedOnly: true }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "create_contact", { email: "a@example.invalid" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "search_contacts", { limit: 201 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_READ_ALLOWED_ARGS, "search_contacts", { orderByDir: "invalid" }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1, email: { consent: true } }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_tcontact", { id: 1, consent: true }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_tcontact", { id: 1, tags: ["x"] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "update_contact", { id: 1 }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "updatd_tcontact", { id: 1, firstName: "Ada" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "create_tag", { tag: "x" }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: ["x"] }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_tags", { contactId: 2, tags: [] }).ok, false);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: 5 }).ok, true);
  assert.equal(validateMauticArgs(MAUTIC_EDIT_ALLOWED_ARGS, "add_contact_points", { contactId: 2, points: 0 }).ok, false);
});

test("bridge and auth sources preserve Product Host and canonical shared key wiring", function () {
  const bridge = read("bridge.mjs");
  const bridgeAuth = read("bridge-auth.mjs");
  const mauticAuth = read("mautic-auth.mjs");
  assert.equal(typeof startupToken, "function");
  assert.equal(authorized({ headers: { authorization: "Bearer synthetic" } }, "synthetic"), true);
  assert.equal(bridge.includes("RAW_PRODUCT_HOST_TOKEN === BRIDGE_TOKEN"), true);
  assert.equal(bridge.includes("validateProductHostArgs(toolName, request.params.arguments)"), true);
  assert.equal(bridge.includes("delete env.PRODUCT_HOST_TOKEN;"), true);
  assert.equal(bridge.includes("delete env.PRODUCT_HOST_BRIDGE_TOKEN;"), true);
  assert.equal(bridge.includes("new Set(MAUTIC_READ_ALLOWED_TOOLS)"), true);
  assert.equal(bridge.includes("new Set(MAUTIC_READ_ALLOWED_TOOLS.concat(MAUTIC_EDIT_ALLOWED_TOOLS))"), true);
  assert.equal(bridgeAuth.includes("mauticReadToken && authorized"), false);
  assert.equal(bridgeAuth.includes("readToken === startupToken(mauticEditToken)"), true);
  assert.equal(bridgeAuth.includes("export * from \"./mautic-auth.mjs\";"), true);
  assert.equal(mauticAuth.includes("legacy MAUTIC_READ_TOKEN and MAUTIC_EDIT_TOKEN are not accepted"), true);
});
