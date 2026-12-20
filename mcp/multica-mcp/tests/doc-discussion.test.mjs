import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { once } from 'node:events';

// Contract coverage for the Workspace Docs discussion surface: the two CLI
// operations that exist (list, reply) are exposed as typed tools, while the
// human-only lifecycle (start, edit, resolve, reopen, delete) and permanent
// doc/folder deletion are never advertised or emulated. The fake CLI keeps
// native behaviour: it denies by workspace, returns 401/404 for bad documents,
// and persists replies so a readback proves the forwarded write.

const NL = String.fromCharCode(10);
const TOKEN = 'mat_docdiscussion0123456789';
const ALLOWED_WORKSPACE = '28378cc8-2c3a-4f8e-af1c-63e308407b17';
const DENIED_WORKSPACE = 'f8765432-1234-4abc-9def-1234567890ab';

const dir = mkdtempSync(join(process.cwd(), '.multica-mcp-discussion-'));
const stateFile = join(dir, 'state.json');
const logFile = join(dir, 'invocations.jsonl');
const fakeCli = join(dir, 'fake-multica.mjs');
writeFileSync(stateFile, JSON.stringify({ comments: [] }));
writeFileSync(logFile, '');

const helpText = {
  doc: ['COMMANDS', '  comment: Read and reply to the discussion on a doc', '', 'FLAGS', ''].join(NL),
  'doc comment': ['COMMANDS', '  add: Reply in a doc discussion', '  list: List the comment threads on a doc', '', 'FLAGS', ''].join(NL),
  'doc comment list': ['USAGE', '  multica doc comment list <doc-id> [flags]', '', 'FLAGS',
    '  --include-resolved   Include resolved threads',
    '  --output string      Output format: table or json (default "table")',
    '  --thread string      Only this discussion: its first comment’s id', ''].join(NL),
  'doc comment add': ['USAGE', '  multica doc comment add <doc-id> [flags]', '', 'FLAGS',
    '  --content string        Reply in Markdown',
    '  --content-file string   Read the reply from a UTF-8 file',
    '  --content-stdin         Read the reply from stdin',
    '  --output string         Output format: table or json (default "json")',
    '  --parent string         Comment id in the discussion to reply in (required)', ''].join(NL),
};

const source = [
  '#!/usr/bin/env node',
  'import { readFileSync, appendFileSync, writeFileSync } from "node:fs";',
  'const args = process.argv.slice(2);',
  "if (args[0] === '--version') { console.log('multica 0.15.1 (commit: ad2c3d2f2bed6d0e07b7bb53973fab090d00680e, built test)'); process.exit(0); }",
  'const rest = [];',
  'let workspace = null;',
  'for (let i = 0; i < args.length; i++) {',
  "  if (args[i] === '--server-url') { i++; continue; }",
  "  if (args[i] === '--workspace-id') { workspace = args[i + 1]; i++; continue; }",
  '  rest.push(args[i]);',
  '}',
  "const wantHelp = rest.at(-1) === '--help';",
  "const words = wantHelp ? rest.slice(0, -1) : rest;",
  `const HELP = ${JSON.stringify(helpText)};`,
  `const NL = ${JSON.stringify(NL)};`,
  'const route = words.slice(0, 3).join(" ");',
  'if (wantHelp) {',
  '  if (HELP[route]) { console.log(HELP[route]); process.exit(0); }',
  '  process.exit(1);',
  '}',
  'const action = words[2];',
  'const docId = words[3];',
  'const flags = {};',
  'for (let i = 4; i < rest.length; i++) {',
  '  if (!rest[i].startsWith("--")) continue;',
  '  const name = rest[i].slice(2);',
  '  const next = rest[i + 1];',
  '  if (next !== undefined && !next.startsWith("--")) { flags[name] = next; i++; } else { flags[name] = true; }',
  '}',
  'const entries = [];',
  `for (const line of readFileSync(${JSON.stringify(logFile)}, 'utf8').split(NL)) { if (line.trim()) entries.push(JSON.parse(line)); }`,
  'entries.push({ action, docId, parent: flags.parent ?? null, content: flags.content ?? null, thread: flags.thread ?? null, includeResolved: flags["include-resolved"] === true, workspace, tokenPresent: Boolean(process.env.MULTICA_TOKEN) });',
  `writeFileSync(${JSON.stringify(logFile)}, entries.map((entry) => JSON.stringify(entry) + NL).join(''));`,
  "const fail = (code, message) => { console.error(`Error: ${code} ${message}`); process.exit(1); };",
  "if (docId === 'expired-doc') fail(401, 'Unauthorized: the session has expired');",
  "if (docId === 'missing-doc') fail(404, 'Not Found');",
  `if (workspace === ${JSON.stringify(DENIED_WORKSPACE)}) fail(403, 'Forbidden: workspace access denied');`,
  `const state = JSON.parse(readFileSync(${JSON.stringify(stateFile)}, 'utf8'));`,
  'if (action === "list") { console.log(JSON.stringify(state.comments)); process.exit(0); }',
  'if (action === "add") {',
  '  if (!flags.parent) fail(400, "required flag --parent not set");',
  '  if (!flags.content) fail(400, "required flag --content not set");',
  '  const comment = { id: `comment-${state.comments.length + 1}`, parent_id: flags.parent, content: flags.content, resolved: false };',
  '  state.comments.push(comment);',
  `  writeFileSync(${JSON.stringify(stateFile)}, JSON.stringify(state));`,
  '  console.log(JSON.stringify(comment));',
  '  process.exit(0);',
  '}',
  'fail(400, "unsupported command");',
].join(NL);

writeFileSync(fakeCli, source);
chmodSync(fakeCli, 0o755);

process.env.MULTICA_CLI = fakeCli;
process.env.MULTICA_MCP_HOME = join(dir, 'home');

const { startHttpServer } = await import('../server.mjs');

function invocations() {
  return readFileSync(logFile, 'utf8').split(NL).filter(Boolean).map((line) => JSON.parse(line));
}

function close(server) {
  return new Promise((resolve, reject) => {
    server.closeAllConnections();
    server.close((error) => error ? reject(error) : resolve());
  });
}

after(() => rmSync(dir, { recursive: true, force: true }));

async function withServer(t) {
  const server = startHttpServer(0);
  await once(server, 'listening');
  t.after(() => close(server));
  const base = `http://127.0.0.1:${server.address().port}/mcp`;
  const headers = { authorization: `Bearer ${TOKEN}`, 'content-type': 'application/json' };
  let id = 0;
  const rpc = (method, params) => fetch(base, {
    method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: ++id, method, params }),
  }).then((response) => response.json());
  return {
    rpc,
    call: (name, args) => rpc('tools/call', { name, arguments: args }),
    list: () => rpc('tools/list', {}),
  };
}

test('discussion tools are exactly list and reply, typed and confirmation-guarded', async (t) => {
  const { list } = await withServer(t);
  const tools = (await list()).result.tools;
  const names = tools.map((tool) => tool.name);
  for (const name of ['multica__doc__comment__list', 'multica__doc__comment__add']) assert(names.includes(name), `missing ${name}`);
  for (const name of [
    'multica__doc__comment__start', 'multica__doc__comment__edit', 'multica__doc__comment__resolve',
    'multica__doc__comment__reopen', 'multica__doc__comment__delete',
    'multica__doc__delete', 'multica__doc__folder__delete',
  ]) {
    assert(!names.includes(name), `${name} must not be advertised: there is no supported authorized CLI path`);
  }
  const listTool = tools.find((tool) => tool.name === 'multica__doc__comment__list');
  assert.equal(listTool.inputSchema.properties.thread.type, 'string');
  assert.equal(listTool.inputSchema.properties['include-resolved'].type, 'boolean');
  assert.equal(listTool.inputSchema.properties.confirm, undefined, 'reading a discussion is not a mutation');
  assert.match(listTool.description, /reserved for people/i);
  const addTool = tools.find((tool) => tool.name === 'multica__doc__comment__add');
  assert(addTool.inputSchema.required.includes('parent'));
  assert(addTool.inputSchema.required.includes('doc-id'));
  assert.equal(addTool.inputSchema.properties.confirm.type, 'boolean');
  assert.equal(addTool.inputSchema.properties.content.maxLength, 65_536);
  assert.equal(addTool.inputSchema.properties['content-file'], undefined, 'host-local file input must not be exposed');
  assert.equal(addTool.inputSchema.properties['content-stdin'], undefined, 'stdin input must not be exposed');
  assert.match(addTool.description, /reserved for people/i);
});

test('list and reply forward caller identity and a reply is readable back', async (t) => {
  const { call } = await withServer(t);
  const empty = await call('multica__doc__comment__list', { 'doc-id': 'doc-1', 'include-resolved': true, thread: 'thread-1', output: 'json' });
  assert.equal(empty.result.isError, false, JSON.stringify(empty.result));
  assert.deepEqual(empty.result.structuredContent, { items: [] });

  const reply = await call('multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'Can you clarify the release step?', confirm: true });
  assert.equal(reply.result.isError, false, JSON.stringify(reply.result));
  assert.equal(reply.result.structuredContent.parent_id, 'thread-1');

  const readback = await call('multica__doc__comment__list', { 'doc-id': 'doc-1' });
  assert.equal(readback.result.isError, false);
  assert.equal(readback.result.structuredContent.items.length, 1);
  assert.equal(readback.result.structuredContent.items[0].content, 'Can you clarify the release step?');

  const entries = invocations();
  assert.equal(entries.length, 3);
  assert(entries.every((entry) => entry.tokenPresent), 'the caller bearer must reach the native CLI');
  assert.deepEqual(entries.map((entry) => entry.action), ['list', 'add', 'list']);
  assert.equal(entries[0].thread, 'thread-1');
  assert.equal(entries[0].includeResolved, true);
});

test('validation refuses unsafe or unsupported input before the CLI runs', async (t) => {
  const { call } = await withServer(t);
  const before = invocations().length;
  const cases = [
    ['multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'x' }, /confirm=true/],
    ['multica__doc__comment__add', { 'doc-id': 'doc-1', content: 'x', confirm: true }, /missing required argument: parent/],
    ['multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'x', 'content-file': '/etc/passwd', confirm: true }, /unknown argument: content-file/],
    ['multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'x', 'content-stdin': true, confirm: true }, /unknown argument: content-stdin/],
    ['multica__doc__comment__list', { 'doc-id': 'doc-1', confirm: true }, /unknown argument: confirm/],
    ['multica__doc__comment__list', { 'doc-id': 'doc-1', unknown: 'x' }, /unknown argument: unknown/],
    ['multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'é'.repeat(32_769), confirm: true }, /exceeds the 65536-byte limit/],
  ];
  for (const [name, args, expected] of cases) {
    const result = await call(name, args);
    assert.equal(result.result.isError, true, `${name} ${JSON.stringify(Object.keys(args))} must fail`);
    assert.match(result.result.content[0].text, expected);
    assert.equal(result.result.structuredContent, undefined);
  }
  assert.equal(invocations().length, before, 'refused calls must never reach the native CLI');
});

test('native denials propagate: forbidden workspace, expired session and missing document', async (t) => {
  const { call } = await withServer(t);
  const denied = await call('multica__doc__comment__list', { 'doc-id': 'doc-1', workspace_id: DENIED_WORKSPACE });
  assert.equal(denied.result.isError, true);
  assert.match(denied.result.content[0].text, /403|forbidden/i);
  assert.equal(denied.result.structuredContent, undefined);

  const deniedWrite = await call('multica__doc__comment__add', { 'doc-id': 'doc-1', parent: 'thread-1', content: 'x', workspace_id: DENIED_WORKSPACE, confirm: true });
  assert.equal(deniedWrite.result.isError, true, 'a write outside the caller workspace must remain denied');
  assert.match(deniedWrite.result.content[0].text, /403|forbidden/i);

  const expired = await call('multica__doc__comment__list', { 'doc-id': 'expired-doc' });
  assert.equal(expired.result.isError, true);
  assert.match(expired.result.content[0].text, /401|expired|unauthorized/i);

  const missing = await call('multica__doc__comment__list', { 'doc-id': 'missing-doc' });
  assert.equal(missing.result.isError, true);
  assert.match(missing.result.content[0].text, /404|not found/i);

  const entries = invocations();
  assert(entries.some((entry) => entry.workspace === DENIED_WORKSPACE), 'the denied workspace must reach the native authorization check');
  assert(entries.some((entry) => entry.docId === 'expired-doc'));
});

test('retries are forwarded again (no adapter dedupe) and a denied write can be retried', async (t) => {
  const { call } = await withServer(t);
  const args = { 'doc-id': 'doc-1', parent: 'thread-1', content: 'retry fixture', confirm: true };
  const first = await call('multica__doc__comment__add', args);
  const second = await call('multica__doc__comment__add', args);
  assert.equal(first.result.isError, false);
  assert.equal(second.result.isError, false);
  assert.equal(invocations().filter((entry) => entry.content === 'retry fixture').length, 2, 'each call is forwarded once; Multica owns idempotency');

  const denied = await call('multica__doc__comment__add', { ...args, workspace_id: DENIED_WORKSPACE });
  assert.equal(denied.result.isError, true);
  const retried = await call('multica__doc__comment__add', args);
  assert.equal(retried.result.isError, false, 'a native denial does not poison a later authorized retry');
});

test('human-only operations are refused without invoking the CLI', async (t) => {
  const { call } = await withServer(t);
  const before = invocations().length;
  for (const name of [
    'multica__doc__comment__start', 'multica__doc__comment__edit', 'multica__doc__comment__resolve',
    'multica__doc__comment__reopen', 'multica__doc__comment__delete',
    'multica__doc__delete', 'multica__doc__folder__delete',
  ]) {
    const result = await call(name, { 'doc-id': 'doc-1', confirm: true });
    assert.equal(result.result.isError, true, `${name} must fail closed`);
    assert.match(result.result.content[0].text, /Unknown Multica operation/);
  }
  assert.equal(invocations().length, before, 'human-only names must never reach the native CLI');
});
