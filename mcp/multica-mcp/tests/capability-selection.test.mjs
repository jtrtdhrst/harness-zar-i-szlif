import test from 'node:test';
import assert from 'node:assert/strict';
import { buildCatalog, PINNED_MULTICA_COMMIT, PINNED_MULTICA_VERSION } from '../catalog.mjs';

const catalog = buildCatalog();
const entries = new Map(catalog.operations.map((entry) => [entry.path, entry]));
const fixtures = [
  { intent: 'Preview a shared bulk issue update without starting runs', path: 'issue.batch.update', properties: ['id', 'dry-run', 'no-start'], description: 'several issues' },
  { intent: 'Add or remove blockers and configure PR auto-complete on one issue', path: 'issue.update', properties: ['id', 'blocked-by', 'remove-blocked-by', 'pr-auto-complete'], description: 'manual blockers' },
  { intent: 'Check current and sibling agent work before retrying', path: 'issue.runs', properties: ['issue-id', 'active', 'siblings'], description: 'in-flight work' },
  { intent: 'Continue reading a run trace after a sequence cursor', path: 'issue.run-messages', properties: ['run-id', 'since'], description: 'sequence-number cursor' },
  { intent: 'Discover valid wakeup event types and filters', path: 'issue.wakeup.events', properties: [], description: 'supported event names' },
  { intent: 'Wait for a stored issue or PR condition, with expiry', path: 'issue.wakeup.create', properties: ['issue-id', 'until-children-done', 'until-pr', 'expires-in', 'filter-actor-id'], description: 'stored-condition wakeup' },
  { intent: 'Inspect registered wakeups for an issue', path: 'issue.wakeup.list', properties: ['issue-id'], description: 'without changing them' },
  { intent: 'Verify which runs a wakeup actually started', path: 'issue.wakeup.runs', properties: ['issue-id', 'wakeup-id'], description: 'verify its effects' },
  { intent: 'Associate an already synced pull request with an issue', path: 'issue.pull-requests.link', properties: ['issue', 'pr-url'], description: 'already-synced pull request' },
  { intent: 'Remove a PR association without closing the GitHub PR', path: 'issue.pull-requests.unlink', properties: ['issue', 'pr'], description: 'does not close' },
  { intent: 'Switch squad handoffs between leader and direct member routing', path: 'squad.update', properties: ['squad-id', 'handoff-mode'], description: 'members to hand work' },
  { intent: 'List active or paused autopilots before triggering one', path: 'autopilot.list', properties: ['status'], description: 'read-only listing' },
];

test('catalog is generated from the exact pinned Multica release', () => {
  assert.equal(catalog.multica.version, PINNED_MULTICA_VERSION);
  assert.equal(catalog.multica.commit, PINNED_MULTICA_COMMIT);
  assert.match(catalog.multica.cliVersion, /0\.13\.0.*35b54a374/s);
});

test('12 capability-selection fixtures resolve to native tools with required guidance and schemas', () => {
  assert.equal(fixtures.length, 12);
  for (const fixture of fixtures) {
    const entry = entries.get(fixture.path);
    assert(entry, `${fixture.intent}: missing ${fixture.path}`);
    assert.equal(entry.status, 'PASS_NATIVE', `${fixture.intent}: ${fixture.path} is not native`);
    assert.match(entry.description, new RegExp(fixture.description, 'i'), fixture.intent);
    for (const property of fixture.properties) {
      assert(Object.hasOwn(entry.inputSchema.properties, property), `${fixture.intent}: missing ${property}`);
    }
  }
  assert.equal(entries.get('issue.batch.update').inputSchema.properties.id.type, 'array');
  assert(entries.get('issue.batch.update').inputSchema.required.includes('id'));
  assert.equal(entries.get('issue.cancel-task').destructive, true);
  assert.equal(entries.get('issue.wakeup.trigger').destructive, true);
  assert.equal(entries.get('autopilot.trigger').destructive, true);
});
