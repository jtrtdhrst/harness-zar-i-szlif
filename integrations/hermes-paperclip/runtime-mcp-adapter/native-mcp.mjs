/**
 * Strict transport-only bridge for Paperclip's native run-scoped MCP grant.
 * No model mediation, no new tool controller, no copying credentials to prompts,
 * no persistence. The Paperclip issuer validates tokens on each MCP tool call.
 */
import { COMPANY_ID, REVIEWER_ID, HERMES_ORIGIN, deliveryProfile } from './role-map.mjs';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const BOUNDED_ID = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,254}$/;
const GATEWAY_PATH = /^\/mcp\/gateways\/gw_[0-9a-f]{32}$/;
const PLATFORM_URL = 'https://paperclip.zariszlif.pl';
const LEGACY_URL = 'https://paperclip-mcp.zariszlif.pl/mcp';
const MAX_SERVERS = 16;

function deny(code) {
  return { exitCode: 1, signal: null, timedOut: false, errorCode: code,
    errorMessage: `Native Paperclip run MCP handoff denied (${code}); no tools dispatched.` };
}
function validGatewayUrl(value) {
  try {
    const u = new URL(value);
    if (u.username || u.password || u.search || u.hash || u.port !== '' || u.protocol !== 'https:') return false;
    return (u.origin === PLATFORM_URL && (GATEWAY_PATH.test(u.pathname) ||
      u.pathname === '/api/mcp/project-tools' || u.pathname === '/mcp/runtime-tools')) ||
      (value === LEGACY_URL);
  } catch { return false; }
}
function safeName(name) {
  if (typeof name !== 'string') return null;
  const normalized = name.trim().replace(/[^a-zA-Z0-9._:-]/g, '_').slice(0, 80);
  return BOUNDED_ID.test(normalized) ? normalized : null;
}
function resolveProfile(url, profile) {
  try {
    const u = new URL(url);
    if (u.origin !== HERMES_ORIGIN || u.username || u.password || u.search || u.hash) return null;
    const found = /^\/p\/([a-z][a-z0-9-]*)(?:\/v1)?\/?$/.exec(u.pathname);
    return found?.[1] === profile ? profile : null;
  } catch { return null; }
}

export function prepareNativeRun(ctx) {
  const profile = deliveryProfile(ctx?.agent?.id);
  if (!profile) return { ctx, passthrough: true, redactions: [] };
  if (ctx.agent.companyId !== COMPANY_ID) return { error: deny('agent_company_mismatch') };
  if (!resolveProfile(ctx.config?.apiBaseUrl, profile)) return { error: deny('profile_endpoint_invalid') };
  // Ordinary delivery roles may have an authorized text-only task. Never
  // invent a grant, and never permit a static envelope to substitute for one.
  const required = ctx.agent.id === REVIEWER_ID;
  let servers;
  try { servers = ctx.runtimeMcp?.getServers?.(); }
  catch { return { error: deny('mcp_assignment_unavailable') }; }
  // Core supplies connection discovery/request tools when the adapter advertises
  // native_mcp. Do not expose that control plane to the low-trust reviewer.
  // Its required assignment must be the issuer's actual named tool gateway.
  const runtimeToolsUrl = `${PLATFORM_URL}/mcp/runtime-tools`;
  if (required && Array.isArray(servers)) {
    servers = servers.filter(server => server?.url !== runtimeToolsUrl);
    if (!servers.some(server => {
      try { const u = new URL(server?.url); return u.origin === PLATFORM_URL && GATEWAY_PATH.test(u.pathname) && validGatewayUrl(server.url); }
      catch { return false; }
    })) return { error: deny('review_assignment_unavailable') };
    if (servers.some(server => server?.url === `${PLATFORM_URL}/api/mcp/project-tools`)) {
      return { error: deny('review_project_control_denied') };
    }
  }
  if (!required && !ctx.context?.taskId && !ctx.context?.issueId && Array.isArray(servers) &&
      servers.every(server => server?.url === runtimeToolsUrl)) {
    // Non-task heartbeat: the current receiver requires a durable issue scope.
    // Do not forward control grants to an unscoped run.
    servers = [];
  }
  if (!required && (servers == null || (Array.isArray(servers) && servers.length === 0))) {
    const raw = ctx.config?.payloadTemplate;
    if (typeof raw === 'string' || (raw && Object.hasOwn(raw, 'paperclip_run_mcp'))) {
      return { error: deny('static_mcp_envelope_denied') };
    }
    return { ctx, passthrough: true, redactions: [] };
  }
  if (!UUID.test(ctx.runId || '')) return { error: deny('run_id_invalid') };
  const issueId = ctx.context?.taskId || ctx.context?.issueId;
  if (!BOUNDED_ID.test(issueId || '')) return { error: deny('task_scope_missing') };
  if (!BOUNDED_ID.test(ctx.agent.companyId || '') || !BOUNDED_ID.test(ctx.agent.id || '')) {
    return { error: deny('agent_identity_invalid') };
  }
  if (!Array.isArray(servers) || servers.length === 0 || servers.length > MAX_SERVERS) {
    return { error: deny('mcp_assignment_unavailable') };
  }
  const names = new Set();
  const copy = [];
  const redactions = [];
  for (const server of servers) {
    const name = safeName(server?.name);
    const token = server?.token;
    if (!name || names.has(name) || !validGatewayUrl(server?.url) || typeof token !== 'string' ||
        token.length < 20 || token.length > 8192 || !/^[\x21-\x7e]+$/.test(token)) {
      return { error: deny('mcp_assignment_invalid') };
    }
    names.add(name);
    copy.push({ name, url: server.url, token });
    redactions.push(token);
  }
  const original = ctx.config?.payloadTemplate;
  const payload = (original && typeof original === 'object' && !Array.isArray(original)) ? { ...original } : {};
  // Only Paperclip may mint this field. Ignore any untrusted static payload.
  delete payload.paperclip_run_mcp;
  payload.paperclip_run_mcp = {
    version: 1, company_id: ctx.agent.companyId, agent_id: ctx.agent.id,
    issue_id: issueId, run_id: ctx.runId, profile,
    scopes: ['tools:call'], expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
    servers: copy,
  };
  const priorHeaders = ctx.config?.headers;
  const headers = priorHeaders && typeof priorHeaders === 'object' && !Array.isArray(priorHeaders)
    ? { ...priorHeaders } : {};
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === 'x-paperclip-run-id') delete headers[key];
  }
  headers['X-Paperclip-Run-Id'] = ctx.runId;
  return {
    passthrough: false,
    redactions,
    ctx: { ...ctx, config: { ...ctx.config,
      sessionKeyStrategy: 'run',
      headers,
      payloadTemplate: payload,
    } },
  };
}

export function redactResult(value, tokens) {
  if (!tokens?.length) return value;
  // Do not leak credentials in successful or failed adapter result fields.
  const json = JSON.stringify(value);
  if (typeof json !== 'string') return deny('adapter_result_invalid');
  let cleaned = json;
  for (const token of tokens) cleaned = cleaned.split(token).join('[REDACTED]');
  try { return JSON.parse(cleaned); } catch { return deny('adapter_result_invalid'); }
}

export async function executeNativeRun(ctx, delegate) {
  const prepared = prepareNativeRun(ctx);
  if (prepared.error) return prepared.error;
  if (prepared.passthrough) return delegate(ctx);
  const tokens = prepared.redactions;
  const sanitize = (val) => {
    let clean = String(val);
    for (const token of tokens) clean = clean.split(token).join('[REDACTED]');
    return clean;
  };
  const protectedCtx = { ...prepared.ctx,
    onLog: ctx.onLog ? async (stream, data) => ctx.onLog(stream, sanitize(data)) : undefined,
    onMeta: ctx.onMeta ? async (data) => ctx.onMeta(redactResult(data, tokens)) : undefined,
    onEvent: ctx.onEvent ? async (data) => ctx.onEvent(redactResult(data, tokens)) : undefined,
  };
  try { return redactResult(await delegate(protectedCtx), tokens); }
  catch { return deny('native_gateway_dispatch_failed'); }
}
