import assert from "node:assert/strict";
import test from "node:test";
import { planNativeTree } from "../services/plasmic-mcp/ui-tools.ts";
import { PRODUCT_CONTACT_ACTION_PATH } from "../services/plasmic-mcp/interaction-graph.ts";

function fixture(): Record<string, Record<string, unknown>> {
  return {
    root: {
      __type: "TplTag", tag: "div", name: "Root", children: [{ __ref: "button" }],
      vsettings: [{ __ref: "rootVs" }], parent: null, uuid: "root", locked: null,
      type: "other", codeGenType: null, columnsSetting: null,
    },
    button: {
      __type: "TplTag", tag: "button", name: "Button", children: [],
      vsettings: [{ __ref: "buttonVs" }], parent: { __ref: "root" }, uuid: "button",
      locked: null, type: "other", codeGenType: null, columnsSetting: null,
    },
    rootVs: {
      __type: "VariantSetting", variants: [{ __ref: "base" }], args: [], attrs: {},
      rs: { __ref: "rootRs" }, dataCond: null, dataRep: null, text: null, columnsConfig: null,
    },
    buttonVs: {
      __type: "VariantSetting", variants: [{ __ref: "base" }], args: [],
      attrs: { title: { __ref: "titleCode" } }, rs: { __ref: "buttonRs" },
      dataCond: null, dataRep: null, text: null, columnsConfig: null,
    },
    base: { __type: "Variant", name: "base" },
    rootRs: { __type: "RuleSet", values: {}, mixins: [], animations: null },
    buttonRs: { __type: "RuleSet", values: {}, mixins: [], animations: null },
    titleCode: { __type: "CustomCode", code: String.fromCharCode(34) + "Button" + String.fromCharCode(34), fallback: null },
  };
}

test("planner emits one connected native interaction graph and preserves target attrs", () => {
  const map = fixture();
  const result = planNativeTree(map, undefined, [], undefined, [{
    elementId: "button", event: "onClick", actionName: "customFunction",
    template: "product-contact-action", tags: ["VIP"], points: 5,
  }]);
  assert.equal(result.interactionCount, 1);
  const entries = Object.entries(result.patch);
  const handlerId = entries.find(([, entry]) => entry.__type === "EventHandler")![0];
  const interactionId = entries.find(([, entry]) => entry.__type === "Interaction")![0];
  const functionId = entries.find(([, entry]) => entry.__type === "FunctionExpr")![0];
  const codeId = entries.find(([, entry]) => entry.__type === "CustomCode")![0];
  const vsId = entries.find(([, entry]) => entry.__type === "VariantSetting")![0];
  const handler = result.patch[handlerId]!;
  const interaction = result.patch[interactionId]!;
  const fn = result.patch[functionId]!;
  const code = result.patch[codeId]!;
  const vs = result.patch[vsId]!;
  assert.deepEqual(handler.interactions, [{ __ref: interactionId }]);
  assert.ok(typeof handler.uuid === "string" && handler.uuid.length);
  assert.deepEqual(interaction.parent, { __ref: handlerId });
  assert.equal(interaction.interactionName, "onClick");
  assert.equal(interaction.actionName, "customFunction");
  assert.equal(interaction.condExpr, null);
  assert.equal(interaction.conditionalMode, "always");
  assert.deepEqual(interaction.args, [{ name: "customFunction", expr: { __ref: functionId } }]);
  assert.deepEqual(fn.body, { __ref: codeId });
  const text = String(code.code);
  assert.ok(text.includes(PRODUCT_CONTACT_ACTION_PATH));
  assert.ok(text.includes(`{"tags":["VIP"],"points":5}`));
  assert.ok(!text.includes("http://") && !text.includes("https://"));
  assert.deepEqual(vs.attrs, { title: { __ref: "titleCode" }, onClick: { __ref: handlerId } });
  assert.deepEqual((map.buttonVs! as Record<string, unknown>).attrs, { title: { __ref: "titleCode" } });
  assert.ok(result.created.includes(handlerId));
});

test("node interaction graph is saved in the same patch as the appended tree", () => {
  const map = fixture();
  const result = planNativeTree(map, "root", [{
    tag: "button", name: "Action", text: "Run",
    interaction: { event: "onClick", actionName: "customFunction", template: "product-contact-action", points: 10 },
  }]);
  assert.equal(result.interactionCount, 1);
  const tagId = result.created[0]!;
  const tag = result.patch[tagId]!;
  const parent = result.patch.root!;
  const children = parent.children as Array<{ __ref: string }>;
  assert.equal(children.length, 2);
  assert.equal(children[1]!.__ref, tagId);
  const vsId = (tag.vsettings as Array<{ __ref: string }>)[0]!.__ref;
  const vs = result.patch[vsId]!;
  const handlerId = (vs.attrs as Record<string, { __ref: string }>).onClick!.__ref;
  assert.equal(result.patch[handlerId]!.__type, "EventHandler");
  assert.equal((result.patch[handlerId]!.interactions as unknown[]).length, 1);
});

test("planner rejects malformed targets, shared variant settings, broken refs and unsafe input", () => {
  const valid = { event: "onClick" as const, actionName: "customFunction" as const, template: "product-contact-action" as const, tags: ["VIP"] };
  const map = fixture();
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "missing", ...valid }]), /INTERACTION_TARGET_NOT_FOUND/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "rootVs", ...valid }]), /INTERACTION_TARGET_NOT_TPLTAG/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, points: 0 }]), /INTERACTION_POINTS_INVALID/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, code: "alert(1)" } as never]), /INTERACTION_FIELD_UNSUPPORTED/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, actionName: "updateVariable" } as never]), /INTERACTION_ACTION_UNSUPPORTED/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, template: "other" } as never]), /INTERACTION_TEMPLATE_UNSUPPORTED/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", event: "onClick", actionName: "customFunction", template: "product-contact-action" } as never]), /INTERACTION_PAYLOAD_REQUIRED/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, tags: ["VIP", "vip"] }]), /INTERACTION_TAG_DUPLICATE/);
  assert.throws(() => planNativeTree(map, undefined, [], undefined, [{ elementId: "button", ...valid, tags: ["bad" + String.fromCharCode(7)] }]), /INTERACTION_TAG_INVALID/);
  const sharedMap = fixture();
  sharedMap.copy = { ...sharedMap.root, uuid: "copy", children: [], vsettings: [{ __ref: "buttonVs" }] };
  assert.throws(() => planNativeTree(sharedMap, undefined, [], undefined, [{ elementId: "button", ...valid }]), /SHARED_VARIANT_SETTING/);
  const boundMap = fixture();
  const boundVs = boundMap.buttonVs!;
  (boundVs.attrs as Record<string, unknown>).onClick = { __ref: "existingHandler" };
  assert.throws(() => planNativeTree(boundMap, undefined, [], undefined, [{ elementId: "button", ...valid }]), /INTERACTION_ALREADY_BOUND/);
  const brokenMap = fixture();
  const brokenVs = brokenMap.buttonVs!;
  (brokenVs.attrs as Record<string, unknown>).title = { __ref: "missingCode" };
  assert.throws(() => planNativeTree(brokenMap, undefined, [], undefined, [{ elementId: "button", ...valid }]), /DANGLING_REFS/);
  const paged = fixture();
  paged.otherRoot = {
    __type: "TplTag", tag: "div", name: "Other", children: [], vsettings: [{ __ref: "otherVs" }],
    parent: null, uuid: "otherRoot", locked: null, type: "other", codeGenType: null, columnsSetting: null,
  };
  paged.otherVs = {
    __type: "VariantSetting", variants: [{ __ref: "base" }], args: [], attrs: {},
    rs: { __ref: "rootRs" }, dataCond: null, dataRep: null, text: null, columnsConfig: null,
  };
  paged.pageA = { __type: "Component", name: "Page A", pageMeta: { path: "/a" }, tplTree: { __ref: "root" } };
  paged.pageB = { __type: "Component", name: "Page B", pageMeta: { path: "/b" }, tplTree: { __ref: "otherRoot" } };
  assert.throws(() => planNativeTree(paged, undefined, [], "pageA", [{ elementId: "otherRoot", ...valid }]), /WRONG_PAGE_OR_FOREIGN_ELEMENT|FOREIGN_ELEMENT/);
  assert.throws(() => planNativeTree(map, undefined, [{ tag: "div" }]), /PARENT_REQUIRED/);
});
