import { Plugin } from "@opencode/plugin";
import { measuredUsage, ownsTrace, readIdentity, requestWithRetry, sameLocation, spanPayload } from "./telemetry.mjs";

const endpoint = "http://127.0.0.1:5173/api/v1/private";
const projectName = "multica-zar-i-szlif";
const maxPending = 128;
const maxSeen = 4096;

async function json(response) {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export default Plugin.define({
  id: "multica-opik-run-telemetry",
  async setup(ctx) {
    const identity = readIdentity(process.env, ctx.location?.directory);
    if (!identity) return;
    const controller = new AbortController();
    const seen = new Set();
    let pending = 0;
    let queue = Promise.resolve();

    const lookupProject = async () => {
      const response = await requestWithRetry(fetch, `${endpoint}/projects?size=100`, { signal: controller.signal });
      if (!response.ok) return undefined;
      const payload = await json(response);
      return payload?.content?.find((project) => project?.name === projectName)?.id;
    };

    const projectPromise = lookupProject().catch(() => undefined);
    const postSpan = async (span, projectID) => {
      const traceResponse = await requestWithRetry(fetch, `${endpoint}/traces/${encodeURIComponent(identity.task)}`, { signal: controller.signal });
      let trace = traceResponse.status === 404 ? undefined : await json(traceResponse);
      if (!trace && traceResponse.status === 404) {
        const created = await requestWithRetry(fetch, `${endpoint}/traces`, {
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
        const readback = await requestWithRetry(fetch, `${endpoint}/traces/${encodeURIComponent(identity.task)}`, { signal: controller.signal });
        if (!readback.ok) return;
        trace = await json(readback);
      } else if (!traceResponse.ok) {
        return;
      }
      if (!ownsTrace(trace, identity, projectID)) return;
      const response = await requestWithRetry(fetch, `${endpoint}/spans`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(span),
        signal: controller.signal,
      });
      if (!response.ok && response.status !== 409) return;
    };

    const enqueue = async (sessionID, eventID, kind, at, usage) => {
      if (controller.signal.aborted || pending >= maxPending) return;
      const span = spanPayload(identity, sessionID, eventID, kind, at, usage);
      if (!span || seen.has(span.id)) return;
      seen.add(span.id);
      if (seen.size > maxSeen) seen.delete(seen.values().next().value);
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
      const properties = event?.properties;
      const sessionID = properties?.sessionID;
      const eventID = event?.id;
      if (typeof sessionID !== "string" || typeof eventID !== "string") return;
      const session = await ctx.session.get({ sessionID });
      if (!sameLocation(session, identity)) return;
      if (event.type === "message.updated") {
        await enqueue(sessionID, eventID, event.type, properties.info?.time?.updated ?? new Date().toISOString(), measuredUsage(properties.info));
      } else if (event.type === "message.part.updated" || event.type === "session.idle") {
        await enqueue(sessionID, eventID, event.type, new Date().toISOString());
      }
    };

    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({
          types: ["message.updated", "message.part.updated", "session.idle"],
          signal: controller.signal,
        })) {
          await acceptEvent(event);
        }
      } catch {
        // Shutdown and transient event-stream failures stay local to telemetry.
      }
    })();

    const hook = await ctx.tool.hook("execute.after", async (event) => {
      const sessionID = event?.sessionID;
      const eventID = event?.callID ?? event?.id;
      if (typeof sessionID !== "string" || typeof eventID !== "string") return;
      const session = await ctx.session.get({ sessionID });
      if (!sameLocation(session, identity)) return;
      await enqueue(sessionID, eventID, "tool.execute.after", new Date().toISOString());
    });

    return async () => {
      controller.abort();
      await hook.dispose();
      await queue;
    };
  },
});
