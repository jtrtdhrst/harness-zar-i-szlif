import { createHash } from "node:crypto";

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const scopePattern = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;

export const V2_EVENT_TYPES = Object.freeze([
  "session.usage.updated",
  "session.message.content.updated",
  "session.tool.success",
  "session.tool.failed",
]);

export function readIdentity(env, location) {
  const task = env.MULTICA_TASK_ID;
  const agent = env.MULTICA_AGENT_ID;
  const workspace = env.MULTICA_WORKSPACE_ID;
  const runScope = env.MULTICA_RUN_SCOPE;
  const configRoot = env.MULTICA_TASK_CONFIG_ROOT;
  if (![task, agent, workspace].every((value) => typeof value === "string" && uuidPattern.test(value))) return null;
  if (typeof runScope !== "string" || !scopePattern.test(runScope)) return null;
  if (typeof configRoot !== "string" || !configRoot.startsWith("/")) return null;
  if (typeof location !== "string" || !location.startsWith("/")) return null;
  return Object.freeze({ task, agent, workspace, runScope, configRoot, location });
}

export function sameLocation(session, identity) {
  return session?.location?.directory === identity.location;
}

export function locationFingerprint(location) {
  return createHash("sha256").update(location).digest("hex").slice(0, 24);
}

export function deterministicSpanID(runScope, sessionID, eventID, kind) {
  const bytes = createHash("sha256").update([runScope, sessionID, eventID, kind].join("\0")).digest().subarray(0, 16);
  bytes[6] = (bytes[6] & 0x0f) | 0x50;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function measuredUsage(tokens) {
  if (!tokens || typeof tokens !== "object") return undefined;
  const values = {
    input_tokens: tokens.input,
    output_tokens: tokens.output,
    cache_read_tokens: tokens.cache?.read,
    cache_write_tokens: tokens.cache?.write,
  };
  if (!Object.values(values).every((value) => Number.isSafeInteger(value) && value >= 0)) return undefined;
  return values;
}

// session.usage.updated carries cumulative per-session totals, not per-step deltas.
export function usageDelta(previous, current) {
  const keys = ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"];
  const complete = (value) => Boolean(value) && typeof value === "object"
    && keys.every((key) => Number.isSafeInteger(value[key]) && value[key] >= 0);
  if (!complete(current)) return undefined;
  if (previous !== undefined && !complete(previous)) return undefined;
  const base = previous ?? { input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_write_tokens: 0 };
  const delta = {};
  for (const key of keys) {
    delta[key] = current[key] - base[key];
    if (delta[key] < 0) return undefined;
  }
  return delta;
}

export function normalizeV2Event(event) {
  if (!event || !V2_EVENT_TYPES.includes(event.type)) return null;
  const data = event.data;
  if (!data || typeof data !== "object" || typeof data.sessionID !== "string" || !data.sessionID) return null;
  if (typeof event.id !== "string" || !event.id) return null;
  if (event.created === undefined || !Number.isFinite(new Date(event.created).getTime())) return null;
  const result = { sessionID: data.sessionID, eventID: event.id, kind: event.type, at: event.created };
  if (event.type === "session.usage.updated") result.usage = measuredUsage(data.tokens);
  return result;
}

export function spanPayload(identity, sessionID, eventID, kind, at, usage) {
  if (!sessionID || !eventID || !V2_EVENT_TYPES.includes(kind)) return null;
  const timestamp = new Date(at);
  if (!Number.isFinite(timestamp.getTime())) return null;
  const time = timestamp.toISOString();
  const metadata = {
    source_run_id: identity.task,
    source_run_scope: identity.runScope,
    source_agent_id: identity.agent,
    source_workspace_id: identity.workspace,
    source_session_id: sessionID,
    source_event_id: eventID,
    source_location_fingerprint: locationFingerprint(identity.location),
  };
  if (usage) metadata.usage = usage;
  return {
    id: deterministicSpanID(identity.runScope, sessionID, eventID, kind),
    trace_id: identity.task,
    name: kind,
    type: "general",
    start_time: time,
    end_time: time,
    metadata,
  };
}

export function ownsTrace(trace, identity, projectID) {
  if (!trace || trace.project_id !== projectID) return false;
  const metadata = trace.metadata;
  if (!metadata || metadata.source_run_id !== identity.task || metadata.source_workspace_id !== identity.workspace) return false;
  if (metadata.agent_id !== identity.agent && metadata.source_agent_id !== identity.agent) return false;
  return metadata.source_run_scope === identity.runScope;
}

export async function requestWithRetry(fetchImpl, url, init = {}, attempts = 3) {
  let lastError;
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const signal = init.signal ? AbortSignal.any([controller.signal, init.signal]) : controller.signal;
      const response = await fetchImpl(url, { ...init, signal });
      if (response.ok || response.status === 404 || response.status === 409) return response;
      if (response.status < 500 && response.status !== 429) return response;
      lastError = new Error("transient Opik response");
    } catch (error) {
      lastError = error;
    } finally {
      clearTimeout(timer);
    }
    if (attempt + 1 < attempts) await new Promise((resolve) => setTimeout(resolve, 100 * (2 ** attempt)));
  }
  throw lastError ?? new Error("Opik request failed");
}
