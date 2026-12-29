import test from 'node:test';
import assert from 'node:assert/strict';
import { buildCatalog, isHostLocalFlag, isLocalOnly, isPinnedMulticaCli, parseFlags, parsePositionals, parseSubcommands } from '../catalog.mjs';

test('reads Cobra command and flag metadata without losing repeated values', () => {
  assert.deepEqual(parseSubcommands('COMMANDS\n  create: Create one\n  get: Read one\n\nFLAGS\n'), ['create', 'get']);
  const flags = parseFlags(`FLAGS\n  --title string       Issue title (required)\n  --labels strings     Repeatable labels\n  --dry-run            Do not write\n  -h, --help           help for create\n\nINHERITED FLAGS\n`);
  assert.deepEqual(flags.map((flag) => [flag.name, flag.schema.type, flag.required]), [
    ['title', 'string', true],
    ['labels', 'array', false],
    ['dry-run', 'boolean', false],
  ]);
});

test('distinguishes host-local files from native logical paths and attachment IDs', () => {
  assert.equal(isHostLocalFlag('skill.files.upsert', 'path'), false);
  assert.equal(isHostLocalFlag('issue.create', 'attachment-id'), false);
  assert.equal(isHostLocalFlag('issue.create', 'attachment'), true);
  assert.equal(isHostLocalFlag('skill.files.upsert', 'content-file'), true);
});

test('maps required positional arguments separately from flags', () => {
  assert.deepEqual(parsePositionals('Example: multica issue status <id> cancelled --duplicate-of <original>\n\nUSAGE\n  multica issue status <id> <status> [flags]\n', 'issue.status'), [
    { name: 'id', required: true, repeated: false },
    { name: 'status', required: true, repeated: false },
  ]);
});

test('keeps positional arguments that list value alternatives', () => {
  assert.deepEqual(parsePositionals('USAGE\n  multica runtime concurrency <runtime-id> <limit|none> [flags]\n', 'runtime.concurrency'), [
    { name: 'runtime-id', required: true, repeated: false },
    { name: 'limit', required: true, repeated: false },
  ]);
});

test('keeps optional positional alternatives and blocks the shared-profile switch', () => {
  assert.deepEqual(parsePositionals('USAGE\n  multica workspace get [workspace-id|slug|prefix] [flags]\n', 'workspace.get'), [
    { name: 'workspace-id', required: false, repeated: false },
  ]);
  assert.deepEqual(parsePositionals('USAGE\n  multica project workflow set <project-id> <workflow|default> [flags]\n', 'project.workflow.set'), [
    { name: 'project-id', required: true, repeated: false },
    { name: 'workflow', required: true, repeated: false },
  ]);
  assert.equal(isLocalOnly('workspace.switch'), true);
  assert.equal(isLocalOnly('workspace.get'), false);
});

test('parses required repeated positionals in Cobra form', () => {
  assert.deepEqual(parsePositionals('USAGE\n  multica issue batch update <id>... [flags]\n', 'issue.batch.update'), [
    { name: 'id', required: true, repeated: true },
  ]);
});

test('official catalog exposes native queue/dependency controls and safe docs lifecycle', () => {
  const catalog = buildCatalog();
  const { operations, multica } = catalog;
  assert.equal(multica.version, '0.19.0');
  const byPath = new Map(operations.map((operation) => [operation.path, operation]));
  const create = byPath.get('issue.create');
  const update = byPath.get('issue.update');
  const list = byPath.get('issue.list');
  const runs = byPath.get('issue.runs');
  const batch = byPath.get('issue.batch.update');
  assert(create.inputSchema.properties['blocked-by']);
  assert(update.inputSchema.properties['blocked-by']);
  assert(update.inputSchema.properties['remove-blocked-by']);
  assert.match(update.description, /done or closed\/cancelled/);
  assert.match(update.description, /failed runs alone do not release blockers/i);
  assert.match(update.description, /backlog still suppresses auto-start/i);
  assert.equal(list.inputSchema.properties.blocked.type, 'boolean');
  assert.equal(runs.inputSchema.properties.active.type, 'boolean');
  assert.equal(runs.inputSchema.properties.siblings.type, 'boolean');
  assert.equal(batch.inputSchema.properties['dry-run'].type, 'boolean');
  assert.equal(batch.inputSchema.properties['no-start'].type, 'boolean');

  const docCreate = byPath.get('doc.create');
  const docUpdate = byPath.get('doc.update');
  const docGet = byPath.get('doc.get');
  const docRestore = byPath.get('doc.restore');
  const docList = byPath.get('doc.list');
  const docSearch = byPath.get('doc.search');
  const docMove = byPath.get('doc.move');
  assert(docCreate && docUpdate && docGet && docRestore);
  assert(docUpdate.inputSchema.required.includes('base-revision'));
  assert(docRestore.inputSchema.required.includes('base-revision'));
  assert(docRestore.inputSchema.required.includes('version'));
  assert.equal(docGet.positionals[0].name, 'doc-id');
  assert.equal(docList.inputSchema.properties.scope.type, 'string');
  assert.equal(docSearch.inputSchema.properties.scope.type, 'string');
  assert.equal(docCreate.inputSchema.properties.visibility.type, 'string');
  assert.match(docMove.description, /cross-scope visibility changes are human-only/i);
  assert.equal(docCreate.inputSchema.properties['content-file'], undefined);
  assert.equal(docCreate.inputSchema.properties['content-stdin'], undefined);
  assert.equal(byPath.has('doc.delete'), false, 'the official CLI has no permanent doc delete operation');

  const docCommentList = byPath.get('doc.comment.list');
  const docCommentAdd = byPath.get('doc.comment.add');
  assert(docCommentList && docCommentAdd, 'the official CLI exposes discussion list and reply');
  assert.equal(docCommentList.inputSchema.properties.thread.type, 'string');
  assert.equal(docCommentList.inputSchema.properties['include-resolved'].type, 'boolean');
  assert(docCommentAdd.inputSchema.required.includes('parent'));
  assert.equal(docCommentAdd.inputSchema.properties['content-file'], undefined);
  assert.equal(docCommentAdd.inputSchema.properties['content-stdin'], undefined);
  assert.equal(docCommentAdd.inputSchema.properties.confirm?.type, 'boolean');
  assert.match(docCommentList.description, /reserved for people/i);
  assert.match(docCommentAdd.description, /reserved for people/i);
  for (const action of ['doc.comment.start', 'doc.comment.edit', 'doc.comment.resolve', 'doc.comment.reopen', 'doc.comment.delete', 'doc.delete', 'doc.folder.delete']) {
    assert.equal(byPath.has(action), false, `${action} must not be advertised as a tool`);
    const recorded = catalog.humanOnly.find((capability) => capability.action === action);
    assert(recorded, `${action} must be recorded as human-only`);
    assert.equal(recorded.status, 'HUMAN_ONLY');
    assert.match(recorded.requiredAction, /web UI|upstream adds|Archive/);
    assert.match(recorded.reason, /does not bypass native checks/);
  }
});

test('all exposed mutators carry a confirmation guard while read-only commands do not', () => {
  const { operations } = buildCatalog();
  const byPath = new Map(operations.map((operation) => [operation.path, operation]));
  const mutators = [
    'agent.copy', 'autopilot.trigger-rotate-url', 'chat.wakeup.checkin', 'chat.wakeup.finish',
    'issue.comment.pin', 'issue.comment.resolve', 'issue.comment.unpin', 'issue.comment.unresolve',
    'issue.comment.update', 'issue.edit-description', 'issue.label.add', 'issue.metadata.set',
    'issue.property.unset', 'issue.pull-requests.link', 'issue.pull-requests.unlink', 'issue.reorder',
    'issue.wakeup.disable', 'property.unarchive', 'project.status', 'repo.checkout', 'runtime.concurrency',
    'skill.files.upsert', 'skill.import', 'skill.refresh', 'squad.member.set-role', 'squad.update',
    'view.duplicate',
  ];
  for (const path of mutators) {
    const operation = byPath.get(path);
    assert(operation, `missing native operation ${path}`);
    assert.equal(operation.inputSchema.properties.confirm?.type, 'boolean', `${path} must expose confirm`);
    assert.equal(operation.destructive, true, `${path} must be guarded at dispatch`);
    assert.match(operation.description, /set confirm=true/, `${path} must explain confirmation`);
  }
  for (const path of ['autopilot.trigger-list', 'issue.list', 'doc.get']) {
    assert.equal(byPath.get(path)?.destructive, false, `${path} is read-only`);
  }
});

test('accepts the real full pinned CLI version and rejects foreign commits', () => {
  // Actual release-image output: the full 40-hex commit followed by ", built:".
  const full = 'multica 0.19.0 (commit: f1decae6d078061f91ef6b96245836139eb16ff7, built: unknown)\ngo: go1.27.5, os/arch: linux/amd64';
  assert.equal(isPinnedMulticaCli(full), true);
  assert.equal(isPinnedMulticaCli("multica 0.19.0 (commit: f1decae6d, built: unknown)"), true);
  // Local builds print the short commit; it stays an unambiguous pinned prefix.
  assert.equal(isPinnedMulticaCli('multica 0.19.0 (commit: f1decae6d0, built: 2026-12-14T10:21:57Z)'), true);
  // A longer hex string that merely shares the leading characters is foreign.
  assert.equal(isPinnedMulticaCli('multica 0.19.0 (commit: f1decae6d0deadbeefdeadbeefdeadbeefdeadbeef, built: unknown)'), false);
  assert.equal(isPinnedMulticaCli('multica 0.15.0 (commit: f1decae6d078061f91ef6b96245836139eb16ff7, built: unknown)'), false);
  assert.equal(isPinnedMulticaCli('multica 0.19.0 (commit: deadbeef, built: unknown)'), false);
  assert.equal(isPinnedMulticaCli('multica 0.19.0 (commit: ad2c3d2f)'), false);
});
