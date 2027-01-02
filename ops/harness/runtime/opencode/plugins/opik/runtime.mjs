import { V2_EVENT_TYPES, normalizeV2Event, ownsTrace, readIdentity, requestWithRetry, sameLocation, spanPayload, usageDelta } from "./telemetry.mjs";

const defaultEndpoint = "http://127.0.0.1:5173/api/v1/private";
const defaultProjectName = "multica-zar-i-szlif";
const maxPending = 128;
const maxSeen = 4096;

async function json(response) {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function startTelemetry(ctx, {
  env = process.env,
  fetchImpl = fetch,
  endpoint = defaultEndpoint,
  projectName = defaultProjectName,
} = {}) {
  const identity = readIdentity(env, ctx.location?.directory);
  if (!identity) {
    return { flush: async () => {}, stop: async () => {} };
  }
  const controller = new AbortController();
  const seen = new Set();
  const cumulativeBySession = new Map();
  let pending = 0;
  let queue = Promise.resolve();

  const lookupProject = async () => {
    const response = await requestWithRetry(fetchImpl, `${endpoint}/projects?size=100`, { signal: controller.signal });
    if (!response.ok) return undefined;
    const payload = await json(response);
    return payload?.content?.find((project) => project?.name === projectName)?.id;
  };

  const projectPromise = lookupProject().catch(() => undefined);
  const postSpan = async (span, projectID) => {
    const traceURL = `${endpoint}/traces/${encodeURIComponent(identity.task)}`;
    const traceResponse = await requestWithRetry(fetchImpl, traceURL, { signal: controller.signal });
    let trace = traceResponse.status === 404 ? undefined : await json(traceResponse);
    if (!trace && traceResponse.status === 404) {
      const created = await requestWithRetry(fetchImpl, `${endpoint}/traces`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          id: identity.task,
          name: "multica-run",
          project_name: projectName,
          metadata: {
            origin: "multica_opencode_plugin",
            source_run_id: identity.task,
            source_run_scope: identity.runScope,
            source_agent_id: identity.agent,
            source_workspace_id: identity.workspace,
          },
        }),
        signal: controller.signal,
      });
      if (!created.ok && created.status !== 409) return;
      const readback = await requestWithRetry(fetchImpl, traceURL, { signal: controller.signal });
      if (!readback.ok) return;
      trace = await json(readback);
    } else if (!traceResponse.ok) {
      return;
    }
    if (!ownsTrace(trace, identity, projectID)) return;
    const response = await requestWithRetry(fetchImpl, `${endpoint}/spans`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(span),
      signal: controller.signal,
    });
    if (!response.ok && response.status !== 409) return;
  };

  const enqueue = async (normalized) => {
    if (controller.signal.aborted || pending >= maxPending) return;
    let span = spanPayload(identity, normalized.sessionID, normalized.eventID, normalized.kind, normalized.at, normalized.usage);
    if (!span || seen.has(span.id)) return;
    seen.add(span.id);
    if (seen.size > maxSeen) seen.delete(seen.values().next().value);
    if (normalized.kind === "session.usage.updated" && normalized.usage) {
      const delta = usageDelta(cumulativeBySession.get(normalized.sessionID), normalized.usage);
      cumulativeBySession.delete(normalized.sessionID);
      cumulativeBySession.set(normalized.sessionID, normalized.usage);
      if (cumulativeBySession.size > maxSeen) cumulativeBySession.delete(cumulativeBySession.keys().next().value);
      span = spanPayload(identity, normalized.sessionID, normalized.eventID, normalized.kind, normalized.at, delta);
    }
    pending += 1;
    queue = queue.then(async () => {
      try {
        const projectID = await projectPromise;
        if (projectID) await postSpan(span, projectID);
      } catch {
        // Telemetry is best effort; never affect the OpenCode operation.
      } finally {
        pending -= 1;
      }
    });
  };

  const acceptEvent = async (event) => {
    const normalized = normalizeV2Event(event);
    if (!normalized) return;
    let session;
    try {
      session = await ctx.session.get({ sessionID: normalized.sessionID });
    } catch {
      // A failed lookup drops only this event; later events must still export.
      return;
    }
    if (!sameLocation(session, identity)) return;
    await enqueue(normalized);
  };

  const eventTask = (async () => {
    try {
      for await (const event of ctx.event.subscribe({
        types: V2_EVENT_TYPES,
        signal: controller.signal,
      })) {
        try {
          await acceptEvent(event);
        } catch {
          // Per-event failures stay local; stream and shutdown errors still end the loop.
          if (controller.signal.aborted) break;
        }
      }
    } catch {
      // Shutdown and transient event-stream failures stay local to telemetry.
    }
  })();

  return {
    flush: async () => {
      await eventTask;
      await queue;
    },
    stop: async () => {
      controller.abort();
      await eventTask;
      await queue;
    },
  };
}
