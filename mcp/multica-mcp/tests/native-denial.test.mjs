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
const allowedWorkspace = '28378cc8-2c3a-4f8e-af1c-63e308407b17';
const deniedWorkspace = 'f8765432-1234-4abc-9def-1234567890ab';
const ownPrivateDoc = 'c1234567-89ab-4cde-8fab-1234567890ab';
const otherOwnersPrivateDoc = 'd1234567-89ab-4cde-8fab-1234567890ab';
const deniedRepository = 'https://github.com/example/private-repo.git';
const principalScopes = new Map([[`Bearer ${scopedToken}`, new Set([allowedWorkspace])]]);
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
  const requestText = JSON.stringify(request);
  const requestPath = new URL(req.url || '/', 'http://localhost').pathname;
  const docId = requestPath.startsWith('/api/docs/')
    ? decodeURIComponent(requestPath.slice('/api/docs/'.length).split('/')[0])
    : null;
  const requestedWorkspace = [allowedWorkspace, deniedWorkspace].find((id) => requestText.includes(id));
  const requestsDeniedRepository = requestText.includes(deniedRepository);
  const requestsOtherOwnersPrivateDoc = requestText.includes(otherOwnersPrivateDoc);
  const token = req.headers.authorization;
  const status = token === `Bearer ${invalidToken}`
    ? 401
    : principalScopes.has(token)
      ? (requestsDeniedRepository || requestsOtherOwnersPrivateDoc || (requestedWorkspace && !principalScopes.get(token).has(requestedWorkspace)) ? 403 : 200)
      : 401;
  requests.push({ ...request, responseStatus: status });
  res.writeHead(status, { 'content-type': 'application/json' });
  const responseBody = status !== 200
    ? { error: { status, message: status === 401 ? 'Unauthorized' : 'Forbidden' } }
    : docId
      ? requestPath.endsWith('/comments')
        ? { comments: [] }
        : {
          id: docId,
          workspace_id: allowedWorkspace,
          folder_id: null,
          title: 'Caller-owned private document',
          position: null,
          revision: 1,
          version_count: 1,
          visibility: 'private',
          owner_id: 'e1234567-89ab-4cde-8fab-1234567890ab',
          created_by_type: 'member',
          created_by_id: 'e1234567-89ab-4cde-8fab-1234567890ab',
          updated_by_type: 'member',
          updated_by_id: 'e1234567-89ab-4cde-8fab-1234567890ab',
          created_at: '2026-12-12T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
          content: 'Private document fixture content',
        }
      : { id: 'fixture-issue', identifier: 'FIX-1', title: 'Allowed workspace test issue', status: 'todo', workspace_id: allowedWorkspace };
  res.end(JSON.stringify(responseBody));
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

  const unauthorized = await call(invalidToken, allowedWorkspace);
  assert.equal(unauthorized.result.isError, true, 'native CLI 401 must not become a successful MCP tool result');
  assert.equal(unauthorized.result.structuredContent, undefined);
  assert.match(unauthorized.result.content[0].text, /401|unauthorized|session has expired/i);
  assert(!JSON.stringify(unauthorized).includes(invalidToken), 'caller bearer must be redacted from the MCP response');
  assert(requests.some((request) => request.headers.authorization === `Bearer ${invalidToken}` && request.responseStatus === 401), 'native CLI must receive the caller bearer and get a native 401');

  const beforeAllowedCall = requests.length;
  const allowed = await call(scopedToken, allowedWorkspace);
  assert.notEqual(allowed.result.isError, true, 'a scoped principal must succeed in its allowed workspace');
  assert.match(JSON.stringify(allowed.result), /Allowed workspace test issue/);
  const allowedRequests = requests.slice(beforeAllowedCall);
  assert(allowedRequests.some((request) => request.headers.authorization === `Bearer ${scopedToken}` && request.responseStatus === 200 && JSON.stringify(request).includes(allowedWorkspace)), 'the scoped principal must receive 200 only for its allowed workspace');

  const beforeScopeCall = requests.length;
  const forbidden = await call(scopedToken, deniedWorkspace);
  assert.equal(forbidden.result.isError, true, 'native CLI 403 must not become a successful MCP tool result');
  assert.equal(forbidden.result.structuredContent, undefined);
  assert(forbidden.result.content[0].text.length > 0);
  assert(!JSON.stringify(forbidden).includes(scopedToken), 'caller bearer must be redacted from the MCP response');
  const scopeRequests = requests.slice(beforeScopeCall);
  assert(scopeRequests.some((request) => request.headers.authorization === `Bearer ${scopedToken}` && request.responseStatus === 403), 'native CLI must receive the scoped caller bearer and get a 403 outside its scope');
  assert(scopeRequests.some((request) => request.responseStatus === 403 && JSON.stringify(request).includes(deniedWorkspace)), 'native CLI request must carry a workspace outside the principal’s allowlist');

  const callDoc = (docId) => fetch(`http://127.0.0.1:${mcp.address().port}/mcp`, {
    method: 'POST',
    headers: { authorization: `Bearer ${scopedToken}`, 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: {
      name: 'multica__doc__get', arguments: { 'doc-id': docId, workspace_id: allowedWorkspace },
    } }),
  }).then((response) => response.json());

  const ownDocument = await callDoc(ownPrivateDoc);
  assert.notEqual(ownDocument.result.isError, true, 'the caller may read its own private document');
  assert.equal(ownDocument.result.structuredContent?.id, ownPrivateDoc);
  assert.equal(ownDocument.result.structuredContent?.content, 'Private document fixture content');
  assert(requests.some((request) => request.headers.authorization === `Bearer ${scopedToken}`
    && request.responseStatus === 200 && JSON.stringify(request).includes(ownPrivateDoc)),
  'the native CLI must receive the caller bearer for an owned private document');

  const otherOwnersDocument = await callDoc(otherOwnersPrivateDoc);
  assert.equal(otherOwnersDocument.result.isError, true, 'another principal’s private document must remain denied');
  assert.equal(otherOwnersDocument.result.structuredContent, undefined);
  assert(!JSON.stringify(otherOwnersDocument).includes(scopedToken), 'private-document denial must not expose the caller bearer');
  assert(requests.some((request) => request.headers.authorization === `Bearer ${scopedToken}`
    && request.responseStatus === 403 && JSON.stringify(request).includes(otherOwnersPrivateDoc)),
  'the native CLI must enforce private-document ownership');

  const callDiscussion = (docId) => fetch(`http://127.0.0.1:${mcp.address().port}/mcp`, {
    method: 'POST',
    headers: { authorization: `Bearer ${scopedToken}`, 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 3, method: 'tools/call', params: {
      name: 'multica__doc__comment__list', arguments: { 'doc-id': docId, workspace_id: allowedWorkspace },
    } }),
  }).then((response) => response.json());

  const ownDiscussion = await callDiscussion(ownPrivateDoc);
  assert.notEqual(ownDiscussion.result.isError, true, 'the caller may read its own document discussion');
  assert.deepEqual(ownDiscussion.result.structuredContent, { items: [] });
  const otherDiscussion = await callDiscussion(otherOwnersPrivateDoc);
  assert.equal(otherDiscussion.result.isError, true, 'another principal’s private document discussion must remain denied');
  assert.equal(otherDiscussion.result.structuredContent, undefined);
  assert(requests.some((request) => request.method === 'GET'
    && request.headers.authorization === `Bearer ${scopedToken}`
    && request.responseStatus === 403 && request.url.includes(otherOwnersPrivateDoc) && request.url.includes('/comments')),
  'the native CLI must enforce private-document ownership for discussion reads');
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
      title: 'file-input denial fixture', 'description-file': '/task-private/should-not-be-read', confirm: true,
    } });
    assert.equal(fileFlag.result.isError, true);
    assert.match(fileFlag.result.content[0].text, /unknown argument: description-file/);
    assert.equal(requests.length, before, 'denied host-local/file-backed calls must never reach the native CLI');
  } finally {
    await close(mcp);
  }
});

test('foreign repository access is denied independently of workspace scope', { timeout: 30000 }, async (t) => {
  const mcp = startHttpServer(0);
  await once(mcp, 'listening');
  t.after(async () => close(mcp));
  const result = await fetch(`http://127.0.0.1:${mcp.address().port}/mcp`, {
    method: 'POST',
    headers: { authorization: `Bearer ${scopedToken}`, 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 3, method: 'tools/call', params: {
      name: 'multica__repo__add', arguments: { url: [deniedRepository], workspace_id: allowedWorkspace, confirm: true },
    } }),
  }).then((response) => response.json());
  assert.equal(result.result.isError, true, 'foreign repository denial must remain an MCP error');
  assert.equal(result.result.structuredContent, undefined);
  assert(requests.some((request) => request.headers.authorization === `Bearer ${scopedToken}`
    && request.responseStatus === 403 && JSON.stringify(request).includes(deniedRepository)),
  `the native CLI request must independently receive 403 for the foreign repository; response=${JSON.stringify(result.result)}; observed=${JSON.stringify(requests.map(({ url, responseStatus, body }) => ({ url, responseStatus, hasRepo: String(body).includes('private-repo') })))}`);
});
