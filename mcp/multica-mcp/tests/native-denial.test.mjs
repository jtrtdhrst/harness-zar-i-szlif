import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// Token-shaped fixtures are synthetic and are sent only to this loopback stub.
const invalidToken = `mul_${'0'.repeat(32)}`;
const scopedToken = `mul_${'f'.repeat(32)}`;
const deniedWorkspace = 'f8765432-1234-4abc-9def-1234567890ab';
const managedTaskContext = existsSync('/workspace/.multica/daemon_task_context.json');
if (process.env.CI && managedTaskContext) {
  throw new Error('Native CLI denial tests must run outside managed task-token context in CI.');
}
const requests = [];
const api = createServer(async (req, res) => {
  let body = '';
  for await (const chunk of req) body += chunk.toString('utf8');
  const request = {
    method: req.method,
    url: req.url,
    headers: req.headers,
    body,
  };
  const status = req.headers.authorization === `Bearer ${invalidToken}` ? 401 : 403;
  requests.push({ ...request, responseStatus: status });
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify({ error: { status, message: status === 401 ? 'Unauthorized' : 'Forbidden' } }));
});
api.listen(0, '127.0.0.1');
await once(api, 'listening');

const home = mkdtempSync(join(tmpdir(), 'multica-mcp-native-denial-'));
process.env.MULTICA_API_URL = `http://127.0.0.1:${api.address().port}`;
process.env.MULTICA_MCP_HOME = home;
process.env.MULTICA_CLI ||= '/usr/local/bin/multica';
const { startHttpServer } = await import('../server.mjs');

function close(server) {
  return new Promise((resolve, reject) => {
    server.closeAllConnections();
    server.close((error) => error ? reject(error) : resolve());
  });
}

after(async () => {
  if (api.listening) await close(api);
  rmSync(home, { recursive: true, force: true });
});

test('pinned native CLI forwards caller bearer identity and fails closed on 401/403', {
  timeout: 30000,
  skip: managedTaskContext ? 'task-scoped CLI credentials cannot be replaced inside a managed task; this probe runs in PR CI' : false,
}, async (t) => {
  const mcp = startHttpServer(0);
  await once(mcp, 'listening');
  t.after(async () => {
    await close(mcp);
  });
  const base = `http://127.0.0.1:${mcp.address().port}/mcp`;
  const call = (token, workspaceId) => fetch(base, {
    method: 'POST',
    headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: {
      name: 'multica__issue__get', arguments: { id: '01a1b749-f45e-73df-b26d-ec906c541ad7', workspace_id: workspaceId },
    } }),
  }).then((response) => response.json());

  const unauthorized = await call(invalidToken, '28378cc8-2c3a-4f8e-af1c-63e308407b17');
  assert.equal(unauthorized.result.isError, true, 'native CLI 401 must not become a successful MCP tool result');
  assert.equal(unauthorized.result.structuredContent, undefined);
  assert.match(unauthorized.result.content[0].text, /401|unauthorized|session has expired/i);
  assert(!JSON.stringify(unauthorized).includes(invalidToken), 'caller bearer must be redacted from the MCP response');
  assert(requests.some((request) => request.headers.authorization === `Bearer ${invalidToken}` && request.responseStatus === 401), 'native CLI must receive the caller bearer and get a native 401');

  const beforeScopeCall = requests.length;
  const forbidden = await call(scopedToken, deniedWorkspace);
  assert.equal(forbidden.result.isError, true, 'native CLI 403 must not become a successful MCP tool result');
  assert.equal(forbidden.result.structuredContent, undefined);
  assert(forbidden.result.content[0].text.length > 0);
  assert(!JSON.stringify(forbidden).includes(scopedToken), 'caller bearer must be redacted from the MCP response');
  const scopeRequests = requests.slice(beforeScopeCall);
  assert(scopeRequests.some((request) => request.headers.authorization === `Bearer ${scopedToken}` && request.responseStatus === 403), 'native CLI must receive the scoped caller bearer and get a native 403');
  assert(scopeRequests.some((request) => request.responseStatus === 403 && JSON.stringify(request).includes(deniedWorkspace)), 'native CLI request must carry the denied workspace scope');
});

test('host-local and file-backed operations stay unavailable without invoking the CLI', { timeout: 30000 }, async () => {
  const mcp = startHttpServer(0);
  await once(mcp, 'listening');
  try {
    const base = `http://127.0.0.1:${mcp.address().port}/mcp`;
    const headers = { authorization: `Bearer ${scopedToken}`, 'content-type': 'application/json' };
    const rpc = (method, params) => fetch(base, {
      method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 2, method, params }),
    }).then((response) => response.json());
    const listed = await rpc('tools/list');
    const names = new Set(listed.result.tools.map((tool) => tool.name));
    for (const name of ['multica__agent__avatar', 'multica__attachment__download', 'multica__attachment__upload']) {
      assert.equal(names.has(name), false, `${name} must not be exposed as an MCP tool`);
    }
    const issueCreate = listed.result.tools.find((tool) => tool.name === 'multica__issue__create');
    assert(issueCreate);
    assert.equal(Object.hasOwn(issueCreate.inputSchema.properties, 'description-file'), false);
    assert.equal(Object.hasOwn(issueCreate.inputSchema.properties, 'attachment'), false);

    const before = requests.length;
    for (const name of ['multica__agent__avatar', 'multica__attachment__download', 'multica__attachment__upload']) {
      const denied = await rpc('tools/call', { name, arguments: {} });
      assert.equal(denied.result.isError, true, `${name} must be denied`);
      assert.match(denied.result.content[0].text, /BLOCKED/);
    }
    const fileFlag = await rpc('tools/call', { name: 'multica__issue__create', arguments: {
      title: 'file-input denial fixture', 'description-file': '/task-private/should-not-be-read',
    } });
    assert.equal(fileFlag.result.isError, true);
    assert.match(fileFlag.result.content[0].text, /unknown argument: description-file/);
    assert.equal(requests.length, before, 'denied host-local/file-backed calls must never reach the native CLI');
  } finally {
    await close(mcp);
  }
});
