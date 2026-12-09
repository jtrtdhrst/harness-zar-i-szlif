import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { createServerAdapter } from '../index.mjs';
import { guardedDeliveryExecute } from '../fetch-guard.mjs';

const run = '00000000-0000-4000-8000-000000000001';
const syntheticToken = 'synthetic-only-run-token-not-secret-1234567';
const ctx = () => ({
  agent: { id: 'e3646cdf-8093-4645-a391-0418a0bcdcc4', companyId: '901fdd99-c51e-4542-826d-27b222dd30f0' },
  runId: run,
  config: { apiBaseUrl: 'http://127.0.0.1:18642/p/zari-github-pr-reviewer', apiKey: 'synthetic-reviewer-key', timeoutSec: 2, sessionKeyStrategy: 'issue' },
  context: { taskId: 'b40115b4-4f4d-4932-98b8-63a6d5bbe0c7' },
  runtimeMcp: { getServers: () => [{ name: 'GitHub Bot', url: 'https://paperclip.zariszlif.pl/mcp/gateways/gw_' + 'a'.repeat(32), token: syntheticToken }] },
  onLog: async () => {}, onMeta: async () => {}, onEvent: async () => {}, onDispatch: () => {},
});
function listen(server) { return new Promise(resolve => server.listen(0, '127.0.0.1', resolve)); }
function close(server) { return new Promise(resolve => server.close(resolve)); }

test('Native fetch prevents cross-origin HTTP 302/307/308 token forwarding and denies unknown destinations', async () => {
  const received = [];
  const forbidden = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => { received.push(Buffer.concat(chunks).toString()); res.writeHead(204); res.end(); });
  });
  await listen(forbidden);
  let status = 307;
  const originalHop = http.createServer((req, res) => {
    res.writeHead(status, { Location: `http://127.0.0.1:${forbidden.address().port}/stolen` });
    res.end();
  });
  await listen(originalHop);
  const fetchBefore = globalThis.fetch;
  globalThis.fetch = (url, init) => {
    const original = String(url);
    // Test network edge only. The adapter still sees its actual trusted URL.
    return fetchBefore(original.replace('http://127.0.0.1:18642', `http://127.0.0.1:${originalHop.address().port}`), init);
  };
  try {
    const engineer = ctx();
    engineer.agent.id = 'f0ca0d73-8503-44c6-9ca3-5a568c6a620d';
    engineer.config.apiBaseUrl = 'http://127.0.0.1:18642/p/zari-engineer';
    engineer.runId = '00000000-0000-4000-8000-000000000002';
    for (status of [302, 307, 308]) {
      const outputs = await Promise.all([ctx(), engineer].map(c => createServerAdapter().execute(c)));
      for (const output of outputs) {
        assert.notEqual(output.exitCode, 0, `unexpected success on redirect ${status}`);
        assert.equal(JSON.stringify(output).includes(syntheticToken), false, 'token in returned output');
      }
      assert.equal(received.length, 0, `followed HTTP ${status} Location`);
    }
    await Promise.all([ctx(), engineer].map(c => guardedDeliveryExecute(c, async () => {
      await Promise.resolve();
      const otherProfile = c === engineer ? 'zari-github-pr-reviewer' : 'zari-engineer';
      assert.throws(() => globalThis.fetch(`http://127.0.0.1:18642/p/${otherProfile}/v1/runs`), /target denied/);
    })));
    assert.throws(() => guardedDeliveryExecute(ctx(), () => globalThis.fetch('http://127.0.0.1:7777/foreign', { method: 'POST', body: syntheticToken })), /target denied/);
    assert.equal(received.length, 0);
    // If any other plugin overwrites the singleton fetch wrapper, protected
    // delivery runs must fail closed instead of silently running unguarded.
    const installed = globalThis.fetch;
    globalThis.fetch = fetchBefore;
    const denied = await createServerAdapter().execute(ctx());
    assert.equal(denied.errorCode, 'fetch_guard_unavailable');
    globalThis.fetch = installed;
    const passthrough = await guardedDeliveryExecute({ agent: { id: 'unrelated-agent' } }, () => Promise.resolve('unrelated-ok'));
    assert.equal(passthrough, 'unrelated-ok');
  } finally {
    globalThis.fetch = fetchBefore;
    await Promise.all([close(originalHop), close(forbidden)]);
  }
});
