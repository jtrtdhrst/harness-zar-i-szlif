import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { spawn } from 'node:child_process';

const dir = mkdtempSync(join(process.cwd(), '.multica-mcp-test-'));
const fakeCli = join(dir, 'fake-multica.mjs');
writeFileSync(fakeCli, `#!/usr/bin/env node
const args = process.argv.slice(2);
if (args[0] === '--version') { console.log('multica 0.15.1 (commit: ad2c3d2f2bed6d0e07b7bb53973fab090d00680e, built test)'); process.exit(0); }
const help = args.at(-1) === '--help';
const command = args.filter((x) => x !== '--server-url' && x !== '--workspace-id');
const path = command.filter((x) => !x.startsWith('--') && x !== 'https://multica.zariszlif.pl');
if (help && path.length === 1 && path[0] === 'doc') { console.log('COMMANDS\\n  comment: comment\\n  create: create\\n  edit: edit\\n  folder: folder\\n  get: get\\n  history: history\\n  list: list\\n  move: move\\n  restore: restore\\n  search: search\\n  update: update\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.length === 1 && path[0] === 'issue') { console.log('COMMANDS\\n  batch: batch\\n  comment: comment\\n  create: create\\n  edit-description: edit description\\n  get: get\\n  list: list\\n  runs: runs\\n  update: update\\n  wakeup: wakeup\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue create') { console.log('FLAGS\\n  --title string       Issue title (required)\\n  --blocked-by stringArray  Add native blockers\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue get') { console.log('USAGE\\n  multica issue get <id> [flags]\\n\\nFLAGS\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue update') { console.log('USAGE\\n  multica issue update <id> [flags]\\n\\nFLAGS\\n  --blocked-by stringArray  Add a native blocker\\n  --remove-blocked-by stringArray  Remove a native blocker\\n  --status string      New status\\n  --no-start           Do not start an agent\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue list') { console.log('FLAGS\\n  --blocked            Only issues waiting on unfinished blockers\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue runs') { console.log('FLAGS\\n  --active             Only in-flight runs\\n  --siblings           Include sibling issues\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue batch') { console.log('COMMANDS\\n  update: update\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue batch update') { console.log('USAGE\\n  multica issue batch update <id>... [flags]\\n\\nFLAGS\\n  --dry-run            Do not write\\n  --no-start           Do not start runs\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue comment') { console.log('COMMANDS\\n  update: update\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue comment update') { console.log('USAGE\\n  multica issue comment update <comment-id> [flags]\\n\\nFLAGS\\n  --content string       New comment content\\n  --expected-revision int  Current positive revision (required)\\n  --output string        Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue edit-description') { console.log('USAGE\\n  multica issue edit-description <id> [flags]\\n\\nFLAGS\\n  --new string            Replacement text (required)\\n  --old string            Exact text to replace (required)\\n  --output string         Output format\\n  --replace-all           Replace every occurrence\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue wakeup') { console.log('COMMANDS\\n  create: create\\n  disable: disable\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue wakeup create') { console.log('USAGE\\n  multica issue wakeup create <issue-id> [flags]\\n\\nFLAGS\\n  --event string       Event name\\n  --instruction string Instruction\\n'); process.exit(0); }
if (help && path.join(' ') === 'issue wakeup disable') { console.log('USAGE\\n  multica issue wakeup disable <issue-id> <wakeup-id> [flags]\\n\\nFLAGS\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc create') { console.log('FLAGS\\n  --content string     Markdown content\\n  --content-file string Read Markdown from a file\\n  --content-stdin      Read Markdown from stdin\\n  --title string       Document title\\n  --visibility string  Document visibility\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc list') { console.log('FLAGS\\n  --output string      Output format\\n  --scope string       Document scope\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc search') { console.log('USAGE\\n  multica doc search <query> [flags]\\n\\nFLAGS\\n  --output string      Output format\\n  --scope string       Document scope\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc get') { console.log('USAGE\\n  multica doc get <doc-id> [flags]\\n\\nFLAGS\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc update') { console.log('USAGE\\n  multica doc update <doc-id> [flags]\\n\\nFLAGS\\n  --base-revision int  Revision from doc get (required)\\n  --content string     Markdown content\\n  --content-file string Read Markdown from a file\\n  --content-stdin      Read Markdown from stdin\\n  --title string       Document title\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc edit') { console.log('USAGE\\n  multica doc edit <doc-id> [flags]\\n\\nFLAGS\\n  --message string     Change summary\\n  --new string         Replacement text\\n  --new-file string    Replacement file\\n  --old string         Exact text\\n  --old-file string    Exact text file\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc restore') { console.log('USAGE\\n  multica doc restore <doc-id> [flags]\\n\\nFLAGS\\n  --base-revision int  Revision from doc get (required)\\n  --version int        Version number (required)\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc history') { console.log('USAGE\\n  multica doc history <doc-id> [flags]\\n\\nFLAGS\\n  --output string      Output format\\n  --version int        Version number\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc move') { console.log('USAGE\\n  multica doc move <doc-id> [flags]\\n\\nFLAGS\\n  --folder string      Destination folder (required)\\n  --visibility string  Change visibility\\n  --output string      Output format\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc folder') { console.log('COMMANDS\\n  create: create\\n  list: list\\n  move: move\\n  update: update\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'doc comment') { console.log('COMMANDS\\n  add: add\\n  list: list\\n\\nFLAGS\\n'); process.exit(0); }
const commandAt = args.indexOf('doc');
const commandPath = commandAt < 0 ? [] : args.slice(commandAt, commandAt + 2);
const issueAt = args.indexOf('issue');
const issuePath = issueAt < 0 ? [] : args.slice(issueAt, issueAt + 2);
if (issuePath.join(' ') === 'issue update' && args.some((arg) => arg.startsWith('TEST-SELF-CYCLE') || arg.startsWith('TEST-CYCLE-'))) {
  console.error('native dependency cycle rejected');
  process.exit(1);
}
if (commandPath.join(' ') === 'doc get') { console.log(JSON.stringify({ id: 'doc-fixture', revision: 7, content: 'current', argv: args, tokenPresent: Boolean(process.env.MULTICA_TOKEN), tokenMatches: process.env.MULTICA_TOKEN === 'mat_testtoken123456789abc' })); process.exit(0); }
if (commandPath.join(' ') === 'doc update' && args.includes('6')) { console.error('revision conflict: base revision 6 is stale'); process.exit(1); }
if (help && path.length === 1 && path[0] === 'project') { console.log('COMMANDS\\n  delete: delete\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'project delete') { console.log('USAGE\\n  multica project delete <id> [flags]\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.length === 1 && path[0] === 'daemon') { console.log('COMMANDS\\n  status: status\\n\\nFLAGS\\n'); process.exit(0); }
if (help && path.join(' ') === 'daemon status') { console.log('FLAGS\\n  --output string     Output format\\n'); process.exit(0); }
console.log(JSON.stringify({ argv: args, tokenPresent: Boolean(process.env.MULTICA_TOKEN), tokenMatches: process.env.MULTICA_TOKEN === 'mat_testtoken123456789abc', token: process.env.MULTICA_TOKEN || '', workspaceIdFromEnv: process.env.MULTICA_WORKSPACE_ID || null }));
`);
chmodSync(fakeCli, 0o755);
process.env.MULTICA_CLI = fakeCli;
process.env.MULTICA_WORKSPACE_ID = '28378cc8-2c3a-4f8e-af1c-63e308407b17';

const { startHttpServer } = await import('../server.mjs');

test('HTTP transport authenticates, exposes the CLI catalog, and forwards caller token/context', async (t) => {
  const server = startHttpServer(0);
  await new Promise((resolve) => server.once('listening', resolve));
  t.after(() => new Promise((resolve) => {
    server.closeAllConnections();
    server.close(resolve);
  }));
  const base = `http://127.0.0.1:${server.address().port}`;
  const unauth = await fetch(`${base}/mcp`, { method: 'POST', body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }) });
  assert.equal(unauth.status, 401);

  const queryHeaders = { 'content-type': 'application/json' };
  const queryAuth = await fetch(`${base}/mcp?key=mat_testtoken123456789abc`, { method: 'POST', headers: queryHeaders, body: JSON.stringify({ jsonrpc: '2.0', id: 20, method: 'tools/list' }) });
  assert.equal(queryAuth.status, 200);
  const queryListing = await queryAuth.json();
  assert(queryListing.result.tools.some((tool) => tool.name === 'multica__issue__create'));
  const queryCall = await fetch(`${base}/mcp?key=mat_testtoken123456789abc`, {
    method: 'POST', headers: queryHeaders,
    body: JSON.stringify({ jsonrpc: '2.0', id: 21, method: 'tools/call', params: {
      name: 'multica__issue__get', arguments: { id: '01a1b749-f45e-73df-b26d-ec906c541ad7' },
    } }),
  }).then((r) => r.json());
  assert.equal(queryCall.result.isError, false);
  assert.equal(queryCall.result.structuredContent.tokenMatches, true);
  assert.equal(queryCall.result.structuredContent.workspaceIdFromEnv, '28378cc8-2c3a-4f8e-af1c-63e308407b17');
  assert.deepEqual(queryCall.result.structuredContent.argv.slice(0, 4), ['--server-url', 'https://multica.zariszlif.pl', '--workspace-id', '28378cc8-2c3a-4f8e-af1c-63e308407b17']);

  const headers = { authorization: 'Bearer mat_testtoken123456789abc', 'content-type': 'application/json' };
  const init = await fetch(`${base}/mcp`, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'initialize', params: { protocolVersion: '2025-06-18' } }) }).then((r) => r.json());
  assert.equal(init.result.serverInfo.name, 'multica-control-plane');
  assert.match(init.result.instructions, /v0\.15\.1/);
  const listing = await fetch(`${base}/mcp`, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 3, method: 'tools/list' }) }).then((r) => r.json());
  const names = listing.result.tools.map((tool) => tool.name);
  assert(names.includes('multica__issue__create'));
  assert(!names.includes('multica__daemon__status'));

  const resources = await fetch(`${base}/mcp`, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 30, method: 'resources/list' }) }).then((r) => r.json());
  assert(resources.result.resources.some((resource) => resource.uri === 'multica://capabilities/v0.15.1.json'));
  const catalog = await fetch(`${base}/mcp`, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 31, method: 'resources/read', params: { uri: 'multica://capabilities/v0.15.1.json' } }) }).then((r) => r.json());
  assert.equal(JSON.parse(catalog.result.contents[0].text).multica.version, '0.15.1');

  const result = await fetch(`${base}/mcp`, {
    method: 'POST', headers,
    body: JSON.stringify({ jsonrpc: '2.0', id: 4, method: 'tools/call', params: {
      name: 'multica__issue__create', arguments: { workspace_id: 'f45460f5-76a8-4c2f-b3eb-5d025a8f8726', title: 'catalog e2e', confirm: true },
    } }),
  }).then((r) => r.json());
  assert.equal(result.result.isError, false);
  assert.equal(result.result.structuredContent.tokenPresent, true);
  assert.equal(result.result.structuredContent.tokenMatches, true);
  assert.equal(result.result.structuredContent.workspaceIdFromEnv, '28378cc8-2c3a-4f8e-af1c-63e308407b17');
  assert(!JSON.stringify(result).includes('mat_testtoken'));
  assert.deepEqual(result.result.structuredContent.argv.slice(0, 4), ['--server-url', 'https://multica.zariszlif.pl', '--workspace-id', 'f45460f5-76a8-4c2f-b3eb-5d025a8f8726']);
  assert(result.result.structuredContent.argv.includes('--output'));

  const invalid = await fetch(`${base}/mcp`, {
    method: 'POST', headers,
    body: JSON.stringify({ jsonrpc: '2.0', id: 5, method: 'tools/call', params: {
      name: 'multica__issue__create', arguments: { title: 'x', unknown: 'bad', confirm: true },
    } }),
  }).then((r) => r.json());
  assert.equal(invalid.result.isError, true);
  assert.match(invalid.result.content[0].text, /unknown argument/);

  const destructive = await fetch(`${base}/mcp`, {
    method: 'POST', headers,
    body: JSON.stringify({ jsonrpc: '2.0', id: 6, method: 'tools/call', params: {
      name: 'multica__project__delete', arguments: { id: 'fixture' },
    } }),
  }).then((r) => r.json());
  assert.equal(destructive.result.isError, true);
  assert.match(destructive.result.content[0].text, /confirm=true/);
});

test('mutating operations require explicit confirmation and do not forward it to the CLI', async (t) => {
  const server = startHttpServer(0);
  await new Promise((resolve) => server.once('listening', resolve));
  t.after(() => new Promise((resolve) => {
    server.closeAllConnections();
    server.close(resolve);
  }));
  const base = `http://127.0.0.1:${server.address().port}/mcp`;
  const headers = { authorization: 'Bearer mat_testtoken123456789abc', 'content-type': 'application/json' };
  const call = (name, args, id) => fetch(base, {
    method: 'POST', headers,
    body: JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } }),
  }).then((response) => response.json());

  for (const [id, name, args] of [
    [40, 'multica__issue__update', { id: 'issue-id', status: 'todo' }],
    [41, 'multica__issue__wakeup__create', { 'issue-id': 'issue-id', event: 'issue.updated' }],
  ]) {
    const denied = await call(name, args, id);
    assert.equal(denied.result.isError, true);
    assert.match(denied.result.content[0].text, /confirm=true/);
  }
  const newlyExposedMutators = [
    ['multica__issue__edit-description', { id: 'issue-id', old: 'draft', new: 'ready' }],
    ['multica__issue__wakeup__disable', { 'issue-id': 'issue-id', 'wakeup-id': 'wakeup-id' }],
    ['multica__issue__comment__update', { 'comment-id': 'comment-id', content: 'updated', 'expected-revision': 1 }],
  ];
  for (const [name, args] of newlyExposedMutators) {
    const denied = await call(name, args, 51);
    assert.equal(denied.result.isError, true, `${name} must reject omitted confirmation`);
    assert.match(denied.result.content[0].text, /confirm=true/);
  }
  for (const [id, name, args] of [
    [43, 'multica__issue__update', { id: 'issue-id', status: 'todo', confirm: true }],
    [44, 'multica__issue__wakeup__create', { 'issue-id': 'issue-id', event: 'issue.updated', confirm: true }],
  ]) {
    const allowed = await call(name, args, id);
    assert.equal(allowed.result.isError, false);
    assert.equal(allowed.result.structuredContent.argv.includes('--confirm'), false, 'confirmation is adapter-only and must not be passed through');
  }
  for (const [name, args] of newlyExposedMutators) {
    const allowed = await call(name, { ...args, confirm: true }, 52);
    assert.equal(allowed.result.isError, false, `${name} should dispatch when explicitly confirmed: ${JSON.stringify(allowed.result)}`);
    assert.equal(allowed.result.structuredContent.argv.includes('--confirm'), false, 'confirmation is adapter-only and must not be passed through');
  }

  const dependency = await call('multica__issue__update', { id: 'TEST-B', 'blocked-by': ['TEST-A'], 'no-start': true, confirm: true }, 45);
  assert.equal(dependency.result.isError, false);
  assert(dependency.result.structuredContent.argv.includes('--blocked-by'));
  assert(dependency.result.structuredContent.argv.includes('TEST-A'));
  assert(dependency.result.structuredContent.argv.includes('--no-start'));
  const selfCycle = await call('multica__issue__update', { id: 'TEST-SELF-CYCLE', 'blocked-by': ['TEST-SELF-CYCLE'], confirm: true }, 48);
  assert.equal(selfCycle.result.isError, true);
  assert.match(selfCycle.result.content[0].text, /native dependency cycle rejected/);
  assert.equal(selfCycle.result.structuredContent, undefined, 'native cycle denial must not be reported as a successful update');
  const graphCycle = await call('multica__issue__update', { id: 'TEST-CYCLE-B', 'blocked-by': ['TEST-CYCLE-A'], confirm: true }, 49);
  assert.equal(graphCycle.result.isError, true);
  assert.match(graphCycle.result.content[0].text, /native dependency cycle rejected/);
  assert.equal(graphCycle.result.structuredContent, undefined, 'native graph-cycle denial must fail closed');
  const createBlocked = await call('multica__issue__create', { title: 'TEST blocked issue', 'blocked-by': ['TEST-A'], confirm: true }, 50);
  assert.equal(createBlocked.result.isError, false);
  assert(createBlocked.result.structuredContent.argv.includes('--blocked-by'));
  assert(createBlocked.result.structuredContent.argv.includes('TEST-A'));
  const removal = await call('multica__issue__update', { id: 'TEST-B', 'remove-blocked-by': ['TEST-A'], confirm: true }, 46);
  assert.equal(removal.result.isError, false);
  assert(removal.result.structuredContent.argv.includes('--remove-blocked-by'));
  const blockedQueue = await call('multica__issue__list', { blocked: true }, 47);
  assert.equal(blockedQueue.result.isError, false);
  assert(blockedQueue.result.structuredContent.argv.includes('--blocked'));

  const listed = await fetch(base, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 42, method: 'tools/list' }) }).then((response) => response.json());
  for (const name of ['multica__issue__update', 'multica__issue__wakeup__create']) {
    const tool = listed.result.tools.find((candidate) => candidate.name === name);
    assert.equal(tool.inputSchema.properties.confirm.type, 'boolean');
  }
});

test('docs tools expose native revisions, inline content, caller identity, and stale-revision denial', async (t) => {
  const server = startHttpServer(0);
  await new Promise((resolve) => server.once('listening', resolve));
  t.after(() => new Promise((resolve) => {
    server.closeAllConnections();
    server.close(resolve);
  }));
  const base = `http://127.0.0.1:${server.address().port}/mcp`;
  const headers = { authorization: 'Bearer mat_testtoken123456789abc', 'content-type': 'application/json' };
  const call = (name, args, id) => fetch(base, {
    method: 'POST', headers,
    body: JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } }),
  }).then((response) => response.json());

  const listed = await fetch(base, { method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 60, method: 'tools/list' }) }).then((response) => response.json());
  const names = listed.result.tools.map((tool) => tool.name);
  for (const name of ['multica__doc__list', 'multica__doc__search', 'multica__doc__get', 'multica__doc__create', 'multica__doc__edit', 'multica__doc__update', 'multica__doc__history', 'multica__doc__restore', 'multica__doc__move', 'multica__doc__folder__create']) assert(names.includes(name), `missing ${name}`);
  assert(!names.includes('multica__doc__delete'), 'permanent delete is not an official CLI operation');
  const updateTool = listed.result.tools.find((tool) => tool.name === 'multica__doc__update');
  assert(updateTool.inputSchema.required.includes('base-revision'));
  assert.equal(updateTool.inputSchema.properties['base-revision'].type, 'integer');
  assert(updateTool.description.includes('optimistic concurrency'));
  const createTool = listed.result.tools.find((tool) => tool.name === 'multica__doc__create');
  assert.equal(createTool.inputSchema.properties['content-file'], undefined);
  assert.equal(createTool.inputSchema.properties['content-stdin'], undefined);
  assert.equal(createTool.inputSchema.properties.content.maxLength, 65_536);

  const created = await call('multica__doc__create', { title: 'TEST adapter doc', content: 'initial content', visibility: 'private', confirm: true }, 66);
  assert.equal(created.result.isError, false);
  assert(created.result.structuredContent.argv.includes('initial content'));
  const docs = await call('multica__doc__list', { scope: 'private' }, 67);
  assert.equal(docs.result.isError, false);
  assert(docs.result.structuredContent.argv.includes('--scope'));
  assert(docs.result.structuredContent.argv.includes('private'));
  const searched = await call('multica__doc__search', { query: 'TEST adapter doc' }, 68);
  assert.equal(searched.result.isError, false);
  assert(searched.result.structuredContent.argv.includes('TEST adapter doc'));

  const got = await call('multica__doc__get', { 'doc-id': 'doc-fixture' }, 61);
  assert.equal(got.result.isError, false);
  assert.equal(got.result.structuredContent.revision, 7);
  assert.equal(got.result.structuredContent.tokenMatches, true);

  const edited = await call('multica__doc__edit', { 'doc-id': 'doc-fixture', old: 'initial', new: 'edited', confirm: true }, 69);
  assert.equal(edited.result.isError, false);
  assert(edited.result.structuredContent.argv.includes('--old'));
  assert(edited.result.structuredContent.argv.includes('--new'));
  const history = await call('multica__doc__history', { 'doc-id': 'doc-fixture' }, 70);
  assert.equal(history.result.isError, false);
  assert(history.result.structuredContent.argv.includes('history'));

  const noRevision = await call('multica__doc__update', { 'doc-id': 'doc-fixture', content: 'updated', confirm: true }, 62);
  assert.equal(noRevision.result.isError, true);
  assert.match(noRevision.result.content[0].text, /missing required argument: base-revision/);

  const stale = await call('multica__doc__update', { 'doc-id': 'doc-fixture', 'base-revision': 6, content: 'stale write', confirm: true }, 63);
  assert.equal(stale.result.isError, true);
  assert.match(stale.result.content[0].text, /revision conflict.*stale/);

  const unsafeInline = 'line with $(touch /tmp/mcp-doc-shell-injection)';
  const updated = await call('multica__doc__update', { 'doc-id': 'doc-fixture', 'base-revision': 7, content: unsafeInline, workspace_id: 'f45460f5-76a8-4c2f-b3eb-5d025a8f8726', confirm: true }, 64);
  assert.equal(updated.result.isError, false);
  assert.equal(updated.result.structuredContent.tokenMatches, true);
  assert(updated.result.structuredContent.argv.includes(unsafeInline), 'inline content remains one literal argument; shell is never invoked');
  assert.deepEqual(updated.result.structuredContent.argv.slice(0, 4), ['--server-url', 'https://multica.zariszlif.pl', '--workspace-id', 'f45460f5-76a8-4c2f-b3eb-5d025a8f8726']);

  const restored = await call('multica__doc__restore', { 'doc-id': 'doc-fixture', 'base-revision': 7, version: 1, confirm: true }, 71);
  assert.equal(restored.result.isError, false, JSON.stringify(restored.result));
  assert(restored.result.structuredContent.argv.includes('7'));
  const archived = await call('multica__doc__move', { 'doc-id': 'doc-fixture', folder: 'archive-folder', confirm: true }, 72);
  assert.equal(archived.result.isError, false);
  assert(archived.result.structuredContent.argv.includes('archive-folder'));

  const tooLarge = await call('multica__doc__create', { title: 'oversized', content: 'é'.repeat(32_769), confirm: true }, 65);
  assert.equal(tooLarge.result.isError, true);
  assert.match(tooLarge.result.content[0].text, /exceeds the 65536-byte limit/);
});

test('stdio transport returns MCP initialization and tool call responses', { timeout: 60000 }, async () => {
  const proc = spawn(process.execPath, [join(import.meta.dirname, '..', 'server.mjs'), 'stdio'], {
    env: { ...process.env, MULTICA_TOKEN: 'mat_stdio_test_token_123456789' },
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  const lines = [];
  let stdoutBuffer = '';
  let stderr = '';
  let spawnError;
  proc.on('error', (error) => { spawnError = error; });
  proc.stdin.on('error', (error) => { spawnError = error; });
  proc.stdout.setEncoding('utf8');
  proc.stderr.setEncoding('utf8');
  proc.stderr.on('data', (chunk) => { stderr += chunk; });
  proc.stdout.on('data', (chunk) => {
    stdoutBuffer += chunk;
    let index;
    while ((index = stdoutBuffer.indexOf('\n')) >= 0) {
      const line = stdoutBuffer.slice(0, index).trim();
      stdoutBuffer = stdoutBuffer.slice(index + 1);
      if (line) lines.push(line);
    }
  });

  try {
    proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2024-11-05' } }) + '\n');
    proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'multica__issue__get', arguments: { id: '01a1b749-f45e-73df-b26d-ec906c541ad7' } } }) + '\n');

    await new Promise((resolve, reject) => {
      const interval = setInterval(() => {
        if (spawnError) { cleanup(); reject(spawnError); }
        else if (lines.length >= 2) { cleanup(); resolve(); }
        else if (proc.exitCode !== null || proc.signalCode !== null) {
          cleanup();
          reject(new Error('stdio process exited before two responses: ' + stderr.slice(-500)));
        }
      }, 20);
      const deadline = setTimeout(() => {
        cleanup();
        reject(new Error('stdio response timeout: ' + stderr.slice(-500)));
      }, 45000);
      function cleanup() { clearInterval(interval); clearTimeout(deadline); }
    });

    proc.stdin.end();
    const init = JSON.parse(lines[0]);
    const call = JSON.parse(lines[1]);
    assert.equal(init.result.serverInfo.name, 'multica-control-plane');
    assert.equal(call.result.isError, false);
    assert.equal(call.result.structuredContent.tokenPresent, true);
    assert(call.result.structuredContent.argv.includes('01a1b749-f45e-73df-b26d-ec906c541ad7'));

    await new Promise((resolve, reject) => {
      if (proc.exitCode !== null) {
        if (proc.exitCode === 0) resolve();
        else reject(new Error('stdio child failed with exit code ' + proc.exitCode));
        return;
      }
      const deadline = setTimeout(() => {
        proc.kill('SIGKILL');
        reject(new Error('stdio exit timeout'));
      }, 5000);
      proc.once('exit', (code) => {
        clearTimeout(deadline);
        if (code === 0) resolve();
        else reject(new Error('stdio child exited with code ' + code));
      });
    });
  } finally {
    if (!proc.stdin.destroyed) proc.stdin.end();
    if (proc.exitCode === null && proc.signalCode === null) proc.kill('SIGKILL');
  }
});

test.after(() => rmSync(dir, { recursive: true, force: true }));
