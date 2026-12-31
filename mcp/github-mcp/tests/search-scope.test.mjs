import assert from 'node:assert/strict';
import test from 'node:test';
import { makeServer } from '../server.mjs';

const REPO = 'jtrtdhrst/harness-zar-i-szlif';
const SHA = 'a'.repeat(40);

async function harness(options = {}) {
  const searchRepository = options.searchRepository ?? REPO;
  const nativeTools = options.nativeTools ?? [];
  const requests = [];
  const nativeCalls = [];
  const nativeClient = {
    listTools: async function () { return nativeTools; },
    callTool: async function (name, args) {
      nativeCalls.push({ name, args });
      return { structuredContent: { ok: true } };
    },
  };
  const fake = async function (url, opts) {
    const u = new URL(url);
    requests.push({ method: opts.method, path: u.pathname, search: u.search });
    if (opts.method === 'GET' && u.pathname === '/search/code') {
      return new Response(JSON.stringify({
        total_count: 1,
        incomplete_results: false,
        items: [{ name: 'x', path: 'src/x', sha: SHA, html_url: 'https://github.com/file', repository: { full_name: searchRepository } }],
      }), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    throw new Error('Unexpected provider route ' + opts.method + ' ' + u.pathname + u.search);
  };
  const server = makeServer({ callerToken: 'test-auth', githubToken: 'test-token', nativeClient, fetchImpl: fake });
  await new Promise(function (resolve) { server.listen(0, '127.0.0.1', resolve); });
  const uri = 'http://127.0.0.1:' + server.address().port + '/mcp';
  const call = async function (name, args) {
    const response = await fetch(uri, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: 'Bearer test-auth' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }),
    });
    assert.equal(response.status, 200);
    return (await response.json()).result;
  };
  return {
    call,
    requests,
    nativeCalls,
    close: function () { return new Promise(function (resolve) { server.close(resolve); }); },
  };
}

test('custom code search rejects ambiguous qualifiers, Boolean operators and foreign repositories', async function () {
  const h = await harness();
  try {
    const attacks = [
      'secret repo:someone/else',
      'filename:Dockerfile "x"repo:github/github-mcp-server',
      'filename:Dockerfile "x"-repo:github/github-mcp-server',
      'filename:Dockerfile xrepo:github/github-mcp-server',
      'filename:Dockerfile re"po":github/github-mcp-server',
      'secret repo :someone/else',
      'example OR secret',
      'example AND secret',
      'NOT secret',
      'example (secret)',
    ];
    for (const query of attacks) {
      const out = await h.call('github_search_code', { repo: REPO, query });
      assert.equal(out.isError, true, query);
      assert.match(out.content[0].text, /SEARCH_SCOPE_DENIED/, query);
    }
    assert.equal(h.requests.length, 0, 'rejected queries never reach GitHub');
    const allowed = await h.call('github_search_code', { repo: REPO, query: 'filename:Dockerfile' });
    assert.equal(allowed.isError, undefined, JSON.stringify(allowed));
    assert.equal(allowed.structuredContent.results[0].repository, REPO);
    assert.equal(h.requests.length, 1);
  } finally {
    await h.close();
  }
  const foreign = await harness({ searchRepository: 'github/github-mcp-server' });
  try {
    const out = await foreign.call('github_search_code', { repo: REPO, query: 'filename:Dockerfile' });
    assert.equal(out.isError, true);
    assert.match(out.content[0].text, /SEARCH_SCOPE_DENIED/);
    assert.equal(out.structuredContent, undefined);
    assert.equal(foreign.requests.length, 1);
  } finally {
    await foreign.close();
  }
});

test('native search rejects quote-normalized repository qualifiers with zero child calls', async function () {
  const tools = ['search_issues', 'search_pull_requests', 'search_code', 'search_commits'].map(function (name) {
    return {
      name,
      description: name,
      annotations: { readOnlyHint: true },
      inputSchema: {
        type: 'object',
        properties: { owner: { type: 'string' }, repo: { type: 'string' }, query: { type: 'string' } },
        required: ['query'],
        additionalProperties: false,
      },
    };
  });
  const h = await harness({ nativeTools: tools });
  try {
    const attacks = [
      're"po":github/github-mcp-server',
      '"x"repo:github/github-mcp-server',
      'bug -repo:someone-else/private-repo',
      'is:open O"R" title:fix',
      'is:open N"OT" title:fix',
      'is:open A"ND" title:fix',
    ];
    for (const name of ['search_issues', 'search_pull_requests']) {
      for (const query of attacks) {
        const out = await h.call(name, { owner: 'jtrtdhrst', repo: 'harness-zar-i-szlif', query });
        assert.equal(out.isError, true, name + ': ' + query);
        assert.match(out.content[0].text, /REPO_DENIED/, name + ': ' + query);
      }
    }
    assert.equal(h.nativeCalls.length, 0, 'scope-weakening native search is blocked before child forwarding');
    for (const name of ['search_issues', 'search_pull_requests']) {
      const out = await h.call(name, { owner: 'jtrtdhrst', repo: 'harness-zar-i-szlif', query: '"exact phrase" is:open' });
      assert.equal(out.isError, undefined, name + ': ' + JSON.stringify(out));
    }
    assert.equal(h.nativeCalls.length, 2);
    assert.equal(h.nativeCalls[0].args.query, '"exact phrase" is:open');
  } finally {
    await h.close();
  }
});
