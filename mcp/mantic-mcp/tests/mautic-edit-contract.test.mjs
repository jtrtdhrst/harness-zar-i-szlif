import assert from "node:assert/strict";
import test from "node:test";

import { toolHandlers as businessHandlers } from "../build/tools/business.js";
import { toolHandlers as advancedHandlers } from "../build/tools/advanced.js";
import { axiosError, mockClient, sequence } from "./helpers.mjs";

test("native tag tools preserve existing tags and verify exact creation", async function () {
  const createClient = mockClient({
    routes: {
      "v1:GET:/tags": sequence([
        { status: 200, data: { tags: {} } },
        { status: 200, data: { tags: { 3: { id: 3, tag: "new-tag" } } } },
      ]),
      "v1:POST:/tags/new": { status: 200, data: { tag: { id: 3, tag: "new-tag" } } },
    },
  });
  const created = await businessHandlers.create_tag(createClient, { tag: "new-tag" });
  const createdPosts = createClient.calls.filter(function (call) { return call.method === "POST"; });
  assert.equal(createdPosts.length, 1);
  assert.equal(createdPosts[0].path, "/tags/new");
  assert.deepEqual(createdPosts[0].body, { tag: "new-tag" });
  assert.match(created.content[0].text, /created and read back successfully/);

  const mergeClient = mockClient({
    routes: {
      "v1:GET:/contacts/2": sequence([
        { status: 200, data: { contact: { id: 2, tags: ["existing-tag"] } } },
        { status: 200, data: { contact: { id: 2, tags: ["existing-tag", "new-tag"] } } },
      ]),
      "v1:PATCH:/contacts/2/edit": { status: 200, data: { contact: { id: 2 } } },
    },
  });
  const merged = await businessHandlers.add_contact_tags(mergeClient, { contactId: 2, tags: ["new-tag"] });
  const patched = mergeClient.calls.filter(function (call) { return call.method === "PATCH"; });
  assert.equal(patched.length, 1);
  assert.equal(patched[0].path, "/contacts/2/edit");
  assert.deepEqual(Object.keys(patched[0].body), ["tags"]);
  assert.deepEqual(patched[0].body.tags, ["existing-tag", "new-tag"]);
  assert.equal("doNotContact" in patched[0].body, false);
  assert.equal("consent" in patched[0].body, false);
  assert.equal(mergeClient.calls.filter(function (call) { return call.method === "GET"; }).length, 2);
  assert.match(merged.content[0].text, /Tags confirmed on contact 2/);
  assert.match(merged.content[0].text, /new-tag/);
});

test("add_contact_points sends one provider write and does not retry ambiguous failures", async function () {
  const successClient = mockClient({
    routes: { "v1:POST:/contacts/2/points/plus/5": { status: 200, data: { ok: true } } },
  });
  const result = await advancedHandlers.add_contact_points(successClient, {
    contactId: 2,
    points: 5,
    eventName: "API Test",
    actionName: "Manual",
  });
  const successPosts = successClient.calls.filter(function (call) { return call.method === "POST"; });
  assert.equal(successPosts.length, 1);
  assert.equal(successPosts[0].path, "/contacts/2/points/plus/5");
  assert.deepEqual(successPosts[0].body, { eventName: "API Test", actionName: "Manual", points: 5 });
  assert.match(result.content[0].text, /Added 5 points to contact 2/);

  const failClient = mockClient({
    routes: {
      "v1:POST:/contacts/2/points/plus/5": function () {
        throw axiosError(500, { errors: [{ message: "provider failed" }] });
      },
    },
  });
  await assert.rejects(
    function () { return advancedHandlers.add_contact_points(failClient, { contactId: 2, points: 5 }); },
    /Request failed with status code 500/,
  );
  assert.equal(failClient.calls.length, 1);
  assert.equal(failClient.calls[0].method, "POST");
  assert.equal(failClient.calls[0].path, "/contacts/2/points/plus/5");
});
