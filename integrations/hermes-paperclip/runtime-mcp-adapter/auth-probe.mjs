import { randomUUID } from 'node:crypto';

// Read-only admission probe: /health is public on Hermes, so it CANNOT prove
// that the Paperclip bearer authorizes an actual POST /v1/runs.
function fail(upstream, code, message) {
  return {
    ...upstream,
    status: 'fail',
    checks: [...(upstream.checks || []), { code, level: 'error', message }],
  };
}

export async function testAuthenticatedGatewayEnvironment(ctx, vendorTest) {
  const upstream = await vendorTest(ctx);
  if (upstream.status !== 'pass') return upstream;

  const base = ctx?.config?.apiBaseUrl;
  const key = ctx?.config?.apiKey;
  let url;
  try { url = new URL(base); }
  catch { return fail(upstream, 'hermes_gateway_auth_probe_invalid_url', 'Gateway URL is not valid.'); }
  // The owned bridge only supports local private network routing; do not send
  // a credential to an unexpected host, protocol, or profile endpoint.
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1'
      || !/^\/p\/[a-z][a-z0-9-]{0,80}$/.test(url.pathname)
      || url.search || url.hash || typeof key !== 'string' || !key || /[\r\n]/.test(key)) {
    return fail(upstream, 'hermes_gateway_auth_probe_scope_invalid', 'Cannot verify scoped loopback gateway authentication.');
  }
  const checkUrl = new URL(`${url.pathname}/v1/runs/${randomUUID()}`, url.origin);
  try {
    const response = await fetch(checkUrl, {
      method: 'GET',
      headers: { Authorization: `Bearer ${key}`, Accept: 'application/json' },
      redirect: 'error',
      signal: AbortSignal.timeout(3_000),
    });
    // Real Hermes authenticates before resolving the intentionally absent
    // run ID. A generic reverse-proxy 404 does not establish authentication.
    if (response.status !== 404) {
      return fail(upstream,
        response.status === 401 || response.status === 403 ? 'hermes_gateway_run_auth_rejected' : 'hermes_gateway_auth_probe_unexpected_status',
        `Hermes authenticated run-status probe returned HTTP ${response.status}.`);
    }
    let body;
    try { body = await response.json(); } catch { body = null; }
    if (body?.error?.code !== 'run_not_found') {
      return fail(upstream, 'hermes_gateway_auth_probe_unrecognized_404', 'Unknown-run response does not match the authenticated Hermes API.');
    }
    return {
      ...upstream,
      checks: [...(upstream.checks || []), {
        code: 'hermes_gateway_run_auth_verified', level: 'info',
        message: 'A read-only authenticated Hermes run-status request was accepted.',
      }],
    };
  } catch {
    return fail(upstream, 'hermes_gateway_auth_probe_unreachable', 'Authenticated Hermes run-status probe could not complete safely.');
  }
}
