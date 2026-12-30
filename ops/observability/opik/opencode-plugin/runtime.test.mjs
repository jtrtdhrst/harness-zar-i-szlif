import test from "node:test";
import assert from "node:assert/strict";
import { startTelemetry } from "./runtime.mjs";

const env = {
  MULTICA_TASK_ID: "a1111111-1111-4111-8111-111111111111",
  MULTICA_AGENT_ID: "b2222222-2222-4222-8222-222222222222",
  MULTICA_WORKSPACE_ID: "c3333333-3333-4333-8333-333333333333",
  MULTICA_RUN_SCOPE: "run:2026-12-30:abc123",
};
const projectID = "d4444444-4444-4444-8444-444444444444";

test("V2 subscriptions dispatch spans and reject sessions outside this location", async () => {
  const subscriptions = [];
  const sessionLookups = [];
  const submittedSpans = [];
  let trace;
  const events = [
    {
      type: "session.usage.recorded",
      id: "evt-usage",
      created: "2026-12-30T12:00:00Z",
      data: {
        sessionID: "ses-native",
        tokens: { input: 4, output: 3, cache: { read: 2, write: 1 } },
      },
    },
    {
      type: "session.message.content.updated",
      id: "evt-content",
      created: "2026-12-30T12:00:01Z",
      data: { sessionID: "ses-native", text: "private prompt" },
    },
    {
      type: "session.tool.success",
      id: "evt-tool-ok",
      created: "2026-12-30T12:00:02Z",
      data: { sessionID: "ses-native", tool: "private-tool", args: "private args", result: "private result" },
    },
    {
      type: "session.tool.failed",
      id: "evt-tool-failed",
      created: "2026-12-30T12:00:03Z",
      data: { sessionID: "ses-native", tool: "private-tool", error: "private error" },
    },
    {
      type: "session.usage.recorded",
      id: "evt-usage",
      created: "2026-12-30T12:00:00Z",
      data: {
        sessionID: "ses-native",
        tokens: { input: 4, output: 3, cache: { read: 2, write: 1 } },
      },
    },
    {
      type: "session.tool.success",
      id: "evt-outside",
      created: "2026-12-30T12:00:04Z",
      data: { sessionID: "ses-other-location", tool: "private-tool" },
    },
  ];
  const ctx = {
    location: { directory: "/srv/work/task-a" },
    session: {
      async get({ sessionID }) {
        sessionLookups.push(sessionID);
        return {
          directory: sessionID === "ses-other-location" ? "/srv/work/other" : "/srv/work/task-a",
        };
      },
    },
    event: {
      subscribe(options) {
        subscriptions.push(options);
        return (async function* () {
          yield* events;
        })();
      },
    },
  };
  const fetchImpl = async (url, init = {}) => {
    if (url.endsWith("/projects?size=100")) {
      return { ok: true, status: 200, json: async () => ({ content: [{ id: projectID, name: "multica-zar-i-szlif" }] }) };
    }
    if (url.endsWith("/traces/a1111111-1111-4111-8111-111111111111") && init.method !== "POST") {
      return trace
        ? { ok: true, status: 200, json: async () => trace }
        : { ok: false, status: 404, json: async () => ({}) };
    }
    if (url.endsWith("/traces") && init.method === "POST") {
      const request = JSON.parse(init.body);
      trace = { project_id: projectID, metadata: request.metadata };
      return { ok: true, status: 201, json: async () => ({}) };
    }
    if (url.endsWith("/spans") && init.method === "POST") {
      submittedSpans.push(JSON.parse(init.body));
      return { ok: true, status: 200, json: async () => ({}) };
    }
    throw new Error("unexpected request");
  };

  const telemetry = startTelemetry(ctx, { env, fetchImpl });
  await telemetry.flush();

  assert.deepEqual(subscriptions, [{
    types: [
      "session.usage.recorded",
      "session.message.content.updated",
      "session.tool.success",
      "session.tool.failed",
    ],
    signal: subscriptions[0].signal,
  }]);
  assert.deepEqual(sessionLookups, [
    "ses-native",
    "ses-native",
    "ses-native",
    "ses-native",
    "ses-native",
    "ses-other-location",
  ]);
  assert.deepEqual(submittedSpans.map((span) => span.name), [
    "session.usage.recorded",
    "session.message.content.updated",
    "session.tool.success",
    "session.tool.failed",
  ]);
  assert.equal(submittedSpans[0].metadata.usage.input_tokens, 4);
  assert.equal(submittedSpans[2].metadata.source_event_id, "evt-tool-ok");
  assert.equal(submittedSpans.some((span) => span.metadata.source_event_id === "evt-outside"), false);
  assert.equal(JSON.stringify(submittedSpans).includes("private prompt"), false);
  assert.equal(JSON.stringify(submittedSpans).includes("private args"), false);
  assert.equal(JSON.stringify(submittedSpans).includes("private result"), false);
  assert.equal(JSON.stringify(submittedSpans).includes("private error"), false);
  await telemetry.stop();
});