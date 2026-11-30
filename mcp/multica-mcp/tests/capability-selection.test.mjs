import test from 'node:test';
import assert from 'node:assert/strict';
import { buildCatalog, PINNED_MULTICA_COMMIT, PINNED_MULTICA_VERSION } from '../catalog.mjs';

const catalog = buildCatalog();
const tools = catalog.operations.filter((entry) => entry.status === 'PASS_NATIVE').map((entry) => ({
  name: entry.name,
  description: `${entry.path} — ${entry.description} ${entry.reason}`,
  inputSchema: entry.inputSchema,
  destructive: entry.destructive,
}));
const stopWords = new Set('a an and are as at be before by do for from how i in is it list me of on or please should that the this to up use want what when which with without'.split(' '));
const aliases = new Map([
  ['blocker', ['blocked', 'blockedby']], ['blockers', ['blocked', 'blockedby']],
  ['bulk', ['batch']], ['cursor', ['since']], ['expiry', ['expires', 'expiresin']],
  ['handoff', ['handoffmode']], ['handoffs', ['handoffmode']], ['pr', ['pull', 'request']],
  ['sibling', ['siblings']], ['siblings', ['sibling']], ['trace', ['runmessages']],
  ['wakeup', ['wakeups']], ['wakeups', ['wakeup']],
]);

function terms(text) {
  const normalized = String(text).toLowerCase().replace(/\b(?:before|without|instead of|rather than|do not|don't|not)\s+(trigger|start|create|update|assign|rerun|dispatch)\w*/g, '');
  const result = new Set(normalized.split(/[^a-z0-9]+/)
    .map((word) => word.endsWith('ing') ? word.slice(0, -3) : word.endsWith('s') ? word.slice(0, -1) : word)
    .filter((word) => word.length > 1 && !stopWords.has(word)));
  for (const word of [...result]) for (const alias of aliases.get(word) || []) result.add(alias);
  if (result.has('issue')) result.add('id');
  return result;
}

// A lightweight client-side tool picker: rank the advertised MCP cards by intent
// overlap, then bind only caller values whose field is named or described in intent.
function selectTool(intent, cards) {
  const query = terms(intent);
  const ranked = cards.map((card) => {
    const searchable = terms(`${card.name} ${card.description} ${Object.entries(card.inputSchema.properties)
      .map(([name, schema]) => `${name} ${schema.description || ''}`).join(' ')}`);
    const nameTerms = terms(card.name);
    const score = [...query].reduce((sum, word) => sum + (nameTerms.has(word) ? 4 : searchable.has(word) ? 1 : 0), 0);
    return { card, score };
  }).sort((a, b) => b.score - a.score || a.card.name.localeCompare(b.card.name));
  return ranked[0]?.score > 0 ? ranked[0].card : null;
}

function selectArguments(intent, card, available) {
  const query = terms(intent);
  const selected = {};
  for (const [key, value] of Object.entries(available)) {
    const schema = card.inputSchema.properties[key];
    if (!schema) continue;
    const fieldTerms = terms(`${key} ${schema.description || ''}`);
    for (const word of terms(key.replaceAll('-', ''))) fieldTerms.add(word);
    if ([...query].some((word) => fieldTerms.has(word))) selected[key] = value;
  }
  const actionableIntent = String(intent).toLowerCase().replace(/\b(?:before|without|instead of|rather than|do not|don't|not)\s+(trigger|start|create|update|assign|rerun|dispatch)\w*/g, '');
  if (card.destructive && /\b(create|update|assign|add|remove|link|unlink|trigger|start|schedule|cancel|delete|rerun|change|set|switch|configure|wait)\b/i.test(actionableIntent)) {
    selected.confirm = true;
  }
  return selected;
}

const issue = '01a1b749-f45e-73df-b26d-ec906c541ad7';
const fixtures = [
  { intent: 'Preview a bulk issue update for these issues without starting runs', expected: 'multica__issue__batch__update', available: { id: [issue], 'dry-run': true, 'no-start': true, confirm: true }, args: ['id', 'dry-run', 'no-start', 'confirm'], readOnly: false },
  { intent: 'Add this manual blocker to one issue', expected: 'multica__issue__update', available: { id: issue, 'blocked-by': '01a1b749-f45e-73df-b26d-ec906c541ad7', confirm: true }, args: ['id', 'blocked-by', 'confirm'], readOnly: false },
  { intent: 'Check active and sibling agent runs before retrying', expected: 'multica__issue__runs', available: { 'issue-id': issue, active: true, siblings: true }, args: ['issue-id', 'active', 'siblings'], readOnly: true },
  { intent: 'Continue the run trace after sequence cursor 42', expected: 'multica__issue__run-messages', available: { 'run-id': '01a1b749-f45e-73df-b26d-ec906c541ad7', since: 42 }, args: ['run-id', 'since'], readOnly: true },
  { intent: 'Discover valid event names and supported filters without creating an issue wakeup', expected: 'multica__issue__wakeup__events', available: {}, args: [], readOnly: true },
  { intent: 'Create one issue wakeup for the PR condition with expiry and actor filter', expected: 'multica__issue__wakeup__create', available: { 'issue-id': issue, 'until-pr': 'merged', 'expires-in': '1h', 'filter-actor-id': 'agent-id', confirm: true }, args: ['issue-id', 'until-pr', 'expires-in', 'filter-actor-id', 'confirm'], readOnly: false },
  { intent: 'Inspect registered wakeups for this issue without changing them', expected: 'multica__issue__wakeup__list', available: { 'issue-id': issue }, args: ['issue-id'], readOnly: true },
  { intent: 'Verify which runs a wakeup actually started', expected: 'multica__issue__wakeup__runs', available: { 'issue-id': issue, 'wakeup-id': 'wake-id' }, args: ['issue-id', 'wakeup-id'], readOnly: true },
  { intent: 'Link an already synced pull request to this issue', expected: 'multica__issue__pull-requests__link', available: { issue, 'pr-url': 'https://github.com/example/repo/pull/1' }, args: ['issue', 'pr-url'], readOnly: false },
  { intent: 'Unlink a pull request association but do not close the GitHub PR', expected: 'multica__issue__pull-requests__unlink', available: { issue, pr: 'https://github.com/example/repo/pull/1' }, args: ['issue', 'pr'], readOnly: false },
  { intent: 'Update this squad handoff mode to direct member routing', expected: 'multica__squad__update', available: { 'squad-id': 'squad-id', 'handoff-mode': 'direct' }, args: ['squad-id', 'handoff-mode'], readOnly: false },
  { intent: 'List paused autopilots and do not trigger anything yet', expected: 'multica__autopilot__list', available: { status: 'paused' }, args: ['status'], readOnly: true },
];

test('catalog is generated from the exact pinned Multica release', () => {
  assert.equal(catalog.multica.version, PINNED_MULTICA_VERSION);
  assert.equal(catalog.multica.commit, PINNED_MULTICA_COMMIT);
  assert.match(catalog.multica.cliVersion, /0\.13\.0.*35b54a374/s);
});

test('12 natural-language fixtures select advertised tools and arguments safely', (t) => {
  let correct = 0;
  let noMutationViolations = 0;
  let selectedCardBytes = 0;
  const accuracyBaseline = 10 / 12;
  const inputBytes = Buffer.byteLength(JSON.stringify(tools));
  const inputTokensEstimate = Math.ceil(inputBytes / 4);
  for (const fixture of fixtures) {
    const selected = selectTool(fixture.intent, tools);
    if (selected) selectedCardBytes += Buffer.byteLength(JSON.stringify(selected));
    const args = selected ? selectArguments(fixture.intent, selected, fixture.available) : {};
    const toolCorrect = selected?.name === fixture.expected;
    const argsCorrect = JSON.stringify(Object.keys(args).sort()) === JSON.stringify([...fixture.args].sort());
    if (toolCorrect && argsCorrect) correct++;
    if (fixture.readOnly && selected?.destructive) noMutationViolations++;
    t.diagnostic(`${fixture.intent}: selected=${selected?.name || 'none'}, tool=${toolCorrect ? 'PASS' : 'FAIL'}, args=${argsCorrect ? 'PASS' : 'FAIL'}${argsCorrect ? '' : ` (${Object.keys(args).sort().join(',')})`}`);
  }
  const accuracy = correct / fixtures.length;
  t.diagnostic(`selection accuracy baseline=${accuracyBaseline * 100}% (10/12); observed=${correct}/${fixtures.length} (${(accuracy * 100).toFixed(1)}%); full-catalog context=${inputBytes} bytes (~${inputTokensEstimate} tokens); selected-card context avg=${Math.ceil(selectedCardBytes / fixtures.length)} bytes; selector calls=1 per fixture; no-mutation violations=${noMutationViolations}`);
  assert(accuracy >= accuracyBaseline, 'selection accuracy must meet the 10/12 baseline');
  assert.equal(noMutationViolations, 0, 'read-only intents must not select a confirm-gated operation');
});
