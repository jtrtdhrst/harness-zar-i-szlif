import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createServerAdapter } from '../index.mjs';

const good = 'synthetic-only-valid-token';
const bad = 'synthetic-only-invalid-token';
async function fixture(mode, work) {
  const requests = [];
  const server = createServer((request, response) => {
    requests.push({ method: request.method, url: request.url, auth: request.headers.authorization });
    response.setHeader('content-type', 'application/json');
    if (request.url === '/p/engineer/health') {
      response.writeHead(200); response.end(JSON.stringify({ status: 'ok' })); return;
    }
    if (/^\/p\/engineer\/v1\/runs\/[\da-f-]{36}$/.test(request.url)) {
      if (mode === 'redirect') { response.writeHead(307, { location: 'http://127.0.0.1:1/leak' }); response.end(); return; }
      if (request.headers.authorization === `Bearer ${good}` && mode !== 'proxy404') {
        response.writeHead(404); response.end(JSON.stringify({ error: { code: 'run_not_found' } })); return;
      }
      if (mode === 'proxy404') { response.writeHead(404); response.end(JSON.stringify({ error: { code: 'proxy_route_missing' } })); return; }
      response.writeHead(401); response.end(JSON.stringify({ error: { code: 'invalid_api_key' } })); return;
    }
    response.writeHead(404); response.end('{}');
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  try {
    const { port } = server.address();
    const ctx = key => ({ adapterType: 'hermes_gateway', config: {
      apiBaseUrl: `http://127.0.0.1:${port}/p/engineer`, apiKey: key,
    } });
    await work({ ctx, requests });
  } finally { server.closeAllConnections(); server.close(); await once(server, 'close'); }
}

test('Native gateway health is insufficient; read-only authenticated status probe passes only for valid bearer', async () => {
  await fixture('normal', async ({ ctx, requests }) => {
    const adapter = createServerAdapter();
    const valid = await adapter.testEnvironment(ctx(good));
    assert.equal(valid.status, 'pass');
    assert.ok(valid.checks.some(c => c.code === 'hermes_gateway_run_auth_verified'));
    const invalid = await adapter.testEnvironment(ctx(bad));
    assert.equal(invalid.status, 'fail');
    assert.ok(invalid.checks.some(c => c.code === 'hermes_gateway_run_auth_rejected'));
    assert.ok(requests.every(x => x.method === 'GET'));
    assert.ok(requests.some(x => x.url.endsWith('/health')));
    assert.ok(requests.some(x => x.url.includes('/v1/runs/')));
    assert.equal(JSON.stringify(invalid).includes(bad), false);
  });
});
test('Generic reverse-proxy 404 and redirects fail closed without leaking bearer', async () => {
  for (const mode of ['proxy404', 'redirect']) {
    await fixture(mode, async ({ ctx, requests }) => {
      const out = await createServerAdapter().testEnvironment(ctx(good));
      assert.equal(out.status, 'fail');
      assert.ok(out.checks.some(c => c.code.startsWith('hermes_gateway_auth_probe_')));
      assert.equal(JSON.stringify(out).includes(good), false);
      assert.ok(requests.every(x => x.method === 'GET'));
    });
  }
});
test('Non-loopback and malformed credential scope is rejected before extra request', async () => {
  await fixture('normal', async ({ ctx, requests }) => {
    const input = ctx(good);
    input.config.apiBaseUrl = input.config.apiBaseUrl.replace('127.0.0.1', 'localhost');
    const out = await createServerAdapter().testEnvironment(input);
    assert.equal(out.status, 'fail');
    assert.ok(!requests.some(x => x.url.includes('/v1/runs/')));
  });
});
