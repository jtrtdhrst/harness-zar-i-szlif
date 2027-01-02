import test from "node:test";
import assert from "node:assert/strict";
import {
  V2_EVENT_TYPES,
  deterministicSpanID,
  locationFingerprint,
  measuredUsage,
  normalizeV2Event,
  ownsTrace,
  readIdentity,
  requestWithRetry,
  sameLocation,
  spanPayload,
  usageDelta,
} from "./telemetry.mjs";

const env = {
  MULTICA_TASK_ID: "a1111111-1111-4111-8111-111111111111",
  MULTICA_AGENT_ID: "b2222222-2222-4222-8222-222222222222",
  MULTICA_WORKSPACE_ID: "c3333333-3333-4333-8333-333333333333",
  MULTICA_RUN_SCOPE: "run:2026-12-30:abc123",
  MULTICA_TASK_CONFIG_ROOT: "/srv/private/task-config",
};
const identity = readIdentity(env, "/srv/work/task-a");

test("fails closed when identity, exact run scope, or location is missing or malformed", () => {
  assert.ok(identity);
  assert.equal(readIdentity({ ...env, MULTICA_TASK_ID: undefined }, "/srv/work/task-a"), null);
  assert.equal(readIdentity({ ...env, MULTICA_RUN_SCOPE: "" }, "/srv/work/task-a"), null);
  assert.equal(readIdentity(env, undefined), null);
});

test("subscribes to the four installed OpenCode 2.5.1 public v2 session event names", () => {
  assert.deepEqual(V2_EVENT_TYPES, [
    "session.usage.updated",
    "session.message.content.updated",
    "session.tool.success",
    "session.tool.failed",
  ]);
});

test("normalizes native v2 envelopes from data and envelope id/created", () => {
  const events = V2_EVENT_TYPES.map((type, index) => ({
    type,
    id: `event-${index}`,
    created: "2026-12-30T12:00:00Z",
    data: {
      sessionID: "ses_native",
      tokens: { input: 4, output: 3, reasoning: 5, cache: { read: 2, write: 1 } },
      text: "private prompt",
      error: "private error",
      args: "private tool args",
      result: "private tool result",
    },
  }));
  assert.deepEqual(events.map(normalizeV2Event).map((event) => event.kind), V2_EVENT_TYPES);
  assert.deepEqual(normalizeV2Event(events[0]).usage, {
    input_tokens: 4, output_tokens: 3, cache_read_tokens: 2, cache_write_tokens: 1,
  });
  assert.equal(normalizeV2Event(events[1]).usage, undefined);
  assert.equal(normalizeV2Event(events[2]).sessionID, "ses_native");
});

test("session.usage.updated carries cumulative totals and usageDelta exports only the increment", () => {
  const first = { input_tokens: 10, output_tokens: 7, cache_read_tokens: 6, cache_write_tokens: 3 };
  const second = { input_tokens: 16, output_tokens: 9, cache_read_tokens: 8, cache_write_tokens: 4 };
  assert.deepEqual(usageDelta(undefined, first), first);
  assert.deepEqual(usageDelta(first, second), { input_tokens: 6, output_tokens: 2, cache_read_tokens: 2, cache_write_tokens: 1 });
  assert.deepEqual(usageDelta(second, second), { input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_write_tokens: 0 });
  assert.equal(usageDelta(second, first), undefined);
  assert.equal(usageDelta(first, { input_tokens: 16 }), undefined);
});

test("rejects legacy properties envelopes and malformed v2 envelopes", () => {
  assert.equal(normalizeV2Event({ type: "message.updated", id: "legacy", properties: { sessionID: "ses_old" } }), null);
  assert.equal(normalizeV2Event({ type: "session.tool.success", id: "missing-data" }), null);
  assert.equal(normalizeV2Event({ type: "session.tool.failed", id: "missing-session", created: Date.now(), data: {} }), null);
  assert.equal(normalizeV2Event({ type: "session.usage.updated", created: Date.now(), data: { sessionID: "ses_a" } }), null);
});

test("rejects events whose fetched session location differs from this run, including missing or flat locations", () => {
  assert.equal(sameLocation({ location: { directory: identity.location } }, identity), true);
  assert.equal(sameLocation({ location: { directory: "/srv/work/other" } }, identity), false);
  assert.equal(sameLocation({}, identity), false);
  assert.equal(sameLocation({ location: {} }, identity), false);
  assert.equal(sameLocation({ location: undefined }, identity), false);
  assert.equal(sameLocation({ directory: identity.location }, identity), false);
  assert.equal(sameLocation(null, identity), false);
  assert.equal(sameLocation(undefined, identity), false);
  assert.equal(locationFingerprint(identity.location).length, 24);
  const normalized = normalizeV2Event({
    type: "session.message.content.updated", id: "event-1", created: Date.now(), data: { sessionID: "ses_wrong" },
  });
  assert.equal(sameLocation({ location: { directory: "/srv/work/other" } }, identity), false);
  assert.ok(normalized);
});

test("span IDs are stable for replay and isolated across concurrent run scopes", () => {
  const first = deterministicSpanID(identity.runScope, "ses_native", "event-1", "session.tool.success");
  assert.equal(first, deterministicSpanID(identity.runScope, "ses_native", "event-1", "session.tool.success"));
  assert.notEqual(first, deterministicSpanID("run:other", "ses_native", "event-1", "session.tool.success"));
  assert.notEqual(first, deterministicSpanID(identity.runScope, "ses_other", "event-1", "session.tool.success"));
  assert.equal(spanPayload(identity, "ses_native", "event-1", "session.tool.success", "2026-12-30T12:00:00Z").id, first);
});

test("only complete measured usage is exported and event payload text is redacted", () => {
  assert.deepEqual(measuredUsage({ input: 4, output: 3, cache: { read: 2, write: 1 } }), {
    input_tokens: 4, output_tokens: 3, cache_read_tokens: 2, cache_write_tokens: 1,
  });
  assert.equal(measuredUsage({ input: 4, output: 3 }), undefined);
  assert.equal(measuredUsage({ input: -1, output: 3, cache: { read: 0, write: 0 } }), undefined);
  const event = {
    type: "session.usage.updated", id: "usage-1", created: "2026-12-30T12:00:00Z",
    data: {
      sessionID: "ses_native",
      tokens: { input: 4, output: 3, cache: { read: 2, write: 1 } },
      text: "private prompt",
      error: "private error",
      args: "private tool args",
      result: "private tool result",
    },
  };
  const normalized = normalizeV2Event(event);
  const span = spanPayload(identity, normalized.sessionID, normalized.eventID, normalized.kind, normalized.at, normalized.usage);
  assert.deepEqual(Object.keys(span.metadata).sort(), [
    "source_agent_id", "source_event_id", "source_location_fingerprint", "source_run_id",
    "source_run_scope", "source_session_id", "source_workspace_id", "usage",
  ]);
  for (const secret of ["private prompt", "private error", "private tool args", "private tool result"]) {
    assert.equal(JSON.stringify(span).includes(secret), false);
  }
  assert.equal(JSON.stringify(span).includes(identity.location), false);
});

test("existing trace must match project, run, workspace, agent, and exact source_run_scope", () => {
  const project = "d4444444-4444-4444-8444-444444444444";
  const trace = { project_id: project, metadata: {
    source_run_id: identity.task,
    source_run_scope: identity.runScope,
    source_workspace_id: identity.workspace,
    source_agent_id: identity.agent,
  } };
  assert.equal(ownsTrace(trace, identity, project), true);
  assert.equal(ownsTrace(trace, identity, "e5555555-5555-4555-8555-555555555555"), false);
  assert.equal(ownsTrace({ ...trace, metadata: { ...trace.metadata, source_run_id: "f6666666-6666-4666-8666-666666666666" } }, identity, project), false);
  assert.equal(ownsTrace({ ...trace, metadata: { ...trace.metadata, source_run_scope: "run:other" } }, identity, project), false);
  const legacy = { project_id: project, metadata: { ...trace.metadata } };
  delete legacy.metadata.source_run_scope;
  assert.equal(ownsTrace(legacy, identity, project), false);
});

test("transport retries transient failures with a bounded attempt count", async () => {
  let calls = 0;
  const response = await requestWithRetry(async () => {
    calls += 1;
    if (calls < 3) throw new Error("temporary transport failure");
    return { ok: true, status: 200 };
  }, "http://opik.invalid/test", {}, 3);
  assert.equal(response.status, 200);
  assert.equal(calls, 3);
});

test("reused sessions in another run cannot cross the location and scope boundary", () => {
  const other = readIdentity({ ...env, MULTICA_RUN_SCOPE: "run:other" }, "/srv/work/other");
  assert.equal(sameLocation({ location: { directory: "/srv/work/other" } }, other), true);
  assert.notEqual(
    spanPayload(identity, "ses_reused", "event-1", "session.message.content.updated", Date.now()).id,
    spanPayload(other, "ses_reused", "event-1", "session.message.content.updated", Date.now()).id,
  );
});
