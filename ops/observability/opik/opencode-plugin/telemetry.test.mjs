import test from "node:test";
import assert from "node:assert/strict";
import {
  deterministicSpanID,
  locationFingerprint,
  measuredUsage,
  ownsTrace,
  readIdentity,
  requestWithRetry,
  sameLocation,
  spanPayload,
} from "./telemetry.mjs";

const env = {
  MULTICA_TASK_ID: "a1111111-1111-4111-8111-111111111111",
  MULTICA_AGENT_ID: "b2222222-2222-4222-8222-222222222222",
  MULTICA_WORKSPACE_ID: "c3333333-3333-4333-8333-333333333333",
  MULTICA_RUN_SCOPE: "run:2026-12-30:abc123",
  MULTICA_TASK_CONFIG_ROOT: "/srv/private/task-config",
};
const identity = readIdentity(env, "/srv/work/task-a");

test("fails closed when run identity or location is missing or malformed", () => {
  assert.ok(identity);
  assert.equal(readIdentity({ ...env, MULTICA_TASK_ID: undefined }, "/srv/work/task-a"), null);
  assert.equal(readIdentity({ ...env, MULTICA_RUN_SCOPE: "" }, "/srv/work/task-a"), null);
  assert.equal(readIdentity(env, undefined), null);
});

test("checks the actual session directory and fingerprints location without exporting its path", () => {
  assert.equal(sameLocation({ directory: identity.location }, identity), true);
  assert.equal(sameLocation({ directory: "/srv/work/other" }, identity), false);
  assert.equal(locationFingerprint(identity.location).length, 24);
  assert.equal(JSON.stringify(spanPayload(identity, "ses_abc123", "evt_abc123", "session.idle", "2026-12-30T12:00:00Z")).includes(identity.location), false);
});

test("span IDs are stable for replay and isolated across concurrent run scopes", () => {
  const first = deterministicSpanID(identity.runScope, "ses_abc123", "evt_abc123", "message.updated");
  assert.equal(first, deterministicSpanID(identity.runScope, "ses_abc123", "evt_abc123", "message.updated"));
  assert.notEqual(first, deterministicSpanID("run:other", "ses_abc123", "evt_abc123", "message.updated"));
  assert.notEqual(first, deterministicSpanID(identity.runScope, "ses_other", "evt_abc123", "message.updated"));
});

test("only complete measured token counts are exported", () => {
  assert.deepEqual(measuredUsage({ tokens: { input: 4, output: 3, cache: { read: 2, write: 1 } } }), {
    input_tokens: 4, output_tokens: 3, cache_read_tokens: 2, cache_write_tokens: 1,
  });
  assert.equal(measuredUsage({ tokens: { input: 4, output: 3 } }), undefined);
  assert.equal(measuredUsage({ tokens: { input: -1, output: 3, cache: { read: 0, write: 0 } } }), undefined);
});

test("span metadata is allowlisted and excludes message contents, errors, and tool payloads", () => {
  const span = spanPayload(identity, "ses_abc123", "evt_abc123", "message.updated", "2026-12-30T12:00:00Z", measuredUsage({
    tokens: { input: 4, output: 3, cache: { read: 2, write: 1 } },
    text: "private prompt",
    error: "private error",
  }));
  assert.deepEqual(Object.keys(span.metadata).sort(), [
    "source_agent_id", "source_event_id", "source_location_fingerprint", "source_run_id",
    "source_run_scope", "source_session_id", "source_workspace_id", "usage",
  ]);
  assert.equal(JSON.stringify(span).includes("private prompt"), false);
  assert.equal(JSON.stringify(span).includes("private error"), false);
  assert.equal(spanPayload(identity, "ses_abc123", "evt_abc123", "unknown.event", "2026-12-30T12:00:00Z"), null);
});

test("existing trace ownership must match project, native run, workspace, and agent", () => {
  const project = "d4444444-4444-4444-8444-444444444444";
  const trace = { project_id: project, metadata: {
    source_run_id: identity.task, source_workspace_id: identity.workspace, agent_id: identity.agent,
  } };
  assert.equal(ownsTrace(trace, identity, project), true);
  assert.equal(ownsTrace(trace, identity, "e5555555-5555-4555-8555-555555555555"), false);
  assert.equal(ownsTrace({ ...trace, metadata: { ...trace.metadata, source_run_id: "f6666666-6666-4666-8666-666666666666" } }, identity, project), false);
  assert.equal(ownsTrace({ ...trace, metadata: { ...trace.metadata, source_run_scope: "run:other" } }, identity, project), false);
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

test("reused OpenCode session events cannot cross a different location", () => {
  const other = readIdentity({ ...env, MULTICA_RUN_SCOPE: "run:other" }, "/srv/work/other");
  assert.equal(sameLocation({ directory: "/srv/work/other" }, other), true);
  assert.notEqual(
    spanPayload(identity, "ses_reused", "evt_1", "session.idle", "2026-12-30T12:00:00Z").id,
    spanPayload(other, "ses_reused", "evt_1", "session.idle", "2026-12-30T12:00:00Z").id,
  );
});
