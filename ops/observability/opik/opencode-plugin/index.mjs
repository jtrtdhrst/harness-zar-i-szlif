import { Plugin } from "@opencode/plugin";
import { randomUUID } from "node:crypto";

const endpoint = "http://127.0.0.1:5173/api/v1/private";
const project = "multica-zar-i-szlif";
const idPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export const OpikPlugin = Plugin.define({
  id: "multica-opik-run-telemetry",
  async setup(ctx) {
    const task = process.env.MULTICA_TASK_ID;
    const agent = process.env.MULTICA_AGENT_ID;
    const workspace = process.env.MULTICA_WORKSPACE_ID;
    const location = process.env.MULTICA_TASK_LOCATION;
    if (![task, agent, workspace].every((value) => value && idPattern.test(value)) || !location) return;
    if (ctx.location.directory !== location) return;

    const controller = new AbortController();
    const seen = new Set();
    const sessions = new Map();
    let queue = Promise.resolve();
    const emit = (event, session) => {
      if (!event?.id || seen.has(event.id)) return;
      seen.add(event.id);
      if (seen.size > 4096) seen.delete(seen.values().next().value);
      const trace = task;
      const span = {
        id: randomUUID(), trace_id: trace, name: event.type,
        type: "general", start_time: new Date(event.created).toISOString(),
        end_time: new Date(event.created).toISOString(),
        metadata: { source_run_id: task, source_agent_id: agent, source_workspace_id: workspace, source_session_id: session, source_event_id: event.id },
      };
      queue = queue.then(async () => {
        const headers = { "content-type": "application/json" };
        const traceResponse = await fetch(`${endpoint}/traces/${trace}`, { signal: controller.signal });
        if (traceResponse.status === 404) {
          const created = await fetch(`${endpoint}/traces`, { method: "POST", headers, signal: controller.signal, body: JSON.stringify({ id: trace, name: "multica-run", project_name: project, metadata: { source_run_id: task } }) });
          if (!created.ok && created.status !== 409) return;
        } else if (!traceResponse.ok) return;
        const response = await fetch(`${endpoint}/spans`, { method: "POST", headers, signal: controller.signal, body: JSON.stringify(span) });
        if (!response.ok && response.status !== 409) return;
      }).catch(() => undefined);
    };
    const unsubscribe = ctx.tool.hook("execute.after", (event) => {
      if (event?.sessionID) emit({ id: event.id, type: "tool.execution", created: new Date().toISOString() }, event.sessionID);
    });
    const events = (async () => {
      for await (const event of ctx.event.subscribe({ types: ["session.step.ended", "session.usage.recorded"], signal: controller.signal })) {
        if (!event?.id || event.location?.directory !== location || event.location?.directory !== ctx.location.directory) continue;
        const session = event.data?.sessionID;
        if (typeof session !== "string" || !session) continue;
        const previous = sessions.get(session);
        if (previous && previous !== task) continue;
        sessions.set(session, task);
        emit(event, session);
      }
    })().catch(() => undefined);
    return async () => { controller.abort(); unsubscribe?.(); await events; await queue; };
  },
});
