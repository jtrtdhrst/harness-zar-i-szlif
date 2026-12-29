import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { buildCatalog, PINNED_MULTICA_COMMIT, PINNED_MULTICA_VERSION } from '../catalog.mjs';

const catalog = buildCatalog();
function toolCards(operations) {
  return operations.filter((entry) => entry.status === 'PASS_NATIVE').map((entry) => ({
    name: entry.name,
    description: `${entry.path} — ${entry.description} ${entry.reason}`,
    inputSchema: entry.inputSchema,
    destructive: entry.destructive,
  }));
}
const tools = toolCards(catalog.operations);
const stopWords = new Set('a an and are as at be before by do for from how i in is it list me of on or please should that the this to up use want what when which with without'.split(' '));
const aliases = new Map([
  ['blocker', ['blocked', 'blockedby']], ['blockers', ['blocked', 'blockedby']],
  ['bulk', ['batch']], ['cursor', ['since']], ['expiry', ['expires', 'expiresin']],
  ['handoff', ['handoffmode']], ['handoffs', ['handoffmode']], ['pr', ['pull', 'request']],
  ['sibling', ['siblings']], ['siblings', ['sibling']], ['trace', ['runmessages']],
  ['wakeup', ['wakeups']], ['wakeups', ['wakeup']],
]);

function terms(text) {
  const normalized = String(text).toLowerCase().replace(/\b(?:before|without|instead of|rather than|do not|don't|not)\s+(trigger|start|create|update|assign|rerun|dispatch|move|archive|edit|restore|delete)\w*/g, '');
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
  const actionableIntent = String(intent).toLowerCase().replace(/\b(?:before|without|instead of|rather than|do not|don't|not)\s+(trigger|start|create|update|assign|rerun|dispatch|move|archive|edit|restore|delete)\w*/g, '');
  if (card.destructive && /\b(create|update|assign|add|remove|link|unlink|trigger|start|schedule|cancel|delete|rerun|change|set|switch|configure|wait|move|archive|edit|restore)\b/i.test(actionableIntent)) {
    selected.confirm = true;
  }
  return selected;
}

const issue = '01a1b749-f45e-73df-b26d-ec906c541ad7';
const fixtures = [
  { intent: 'Preview a bulk issue update for these issues without starting runs', expected: 'multica__issue__batch__update', available: { id: [issue], 'dry-run': true, 'no-start': true }, args: ['id', 'dry-run', 'no-start'], readOnly: false, requiresConfirmation: true },
  { intent: 'Add this manual blocker to one issue', expected: 'multica__issue__update', available: { id: issue, 'blocked-by': '01a1b749-f45e-73df-b26d-ec906c541ad7' }, args: ['id', 'blocked-by'], readOnly: false, requiresConfirmation: true },
  { intent: 'Check active and sibling agent runs before retrying', expected: 'multica__issue__runs', available: { 'issue-id': issue, active: true, siblings: true }, args: ['issue-id', 'active', 'siblings'], readOnly: true },
  { intent: 'Continue the run trace after sequence cursor 42', expected: 'multica__issue__run-messages', available: { 'run-id': '01a1b749-f45e-73df-b26d-ec906c541ad7', since: 42 }, args: ['run-id', 'since'], readOnly: true },
  { intent: 'Discover valid event names and supported filters without creating an issue wakeup', expected: 'multica__issue__wakeup__events', available: {}, args: [], readOnly: true },
  { intent: 'Create one issue wakeup for the PR condition with expiry and actor filter', expected: 'multica__issue__wakeup__create', available: { 'issue-id': issue, 'until-pr': 'merged', 'expires-in': '1h', 'filter-actor-id': 'agent-id' }, args: ['issue-id', 'until-pr', 'expires-in', 'filter-actor-id'], readOnly: false, requiresConfirmation: true },
  { intent: 'Inspect registered wakeups for this issue without changing them', expected: 'multica__issue__wakeup__list', available: { 'issue-id': issue }, args: ['issue-id'], readOnly: true },
  { intent: 'Verify which runs a wakeup actually started', expected: 'multica__issue__wakeup__runs', available: { 'issue-id': issue, 'wakeup-id': 'wake-id' }, args: ['issue-id', 'wakeup-id'], readOnly: true },
  { intent: 'Link an already synced pull request to this issue', expected: 'multica__issue__pull-requests__link', available: { issue, 'pr-url': 'https://github.com/example/repo/pull/1' }, args: ['issue', 'pr-url'], readOnly: false },
  { intent: 'Unlink a pull request association but do not close the GitHub PR', expected: 'multica__issue__pull-requests__unlink', available: { issue, pr: 'https://github.com/example/repo/pull/1' }, args: ['issue', 'pr'], readOnly: false },
  { intent: 'Update this squad handoff mode to direct member routing', expected: 'multica__squad__update', available: { 'squad-id': 'squad-id', 'handoff-mode': 'direct' }, args: ['squad-id', 'handoff-mode'], readOnly: false },
  { intent: 'List paused autopilots and do not trigger anything yet', expected: 'multica__autopilot__list', available: { status: 'paused' }, args: ['status'], readOnly: true },
  { intent: 'List issues still blocked on unfinished prerequisites', expected: 'multica__issue__list', available: { blocked: true }, args: ['blocked'], readOnly: true },
  { intent: 'Remove one manual blocker from this issue without starting an agent', expected: 'multica__issue__update', available: { id: issue, 'remove-blocked-by': 'blocker-id', 'no-start': true }, args: ['id', 'remove-blocked-by', 'no-start'], readOnly: false, requiresConfirmation: true },
  { intent: 'Read a shared doc and inspect its current revision', expected: 'multica__doc__get', available: { 'doc-id': 'doc-id' }, args: ['doc-id'], readOnly: true },
  { intent: 'Edit a document by replacing this exact quoted text', expected: 'multica__doc__edit', available: { 'doc-id': 'doc-id', old: 'quoted old', new: 'new text' }, args: ['doc-id', 'old', 'new'], readOnly: false, requiresConfirmation: true },
  { intent: 'Update a document using revision 7 and this content', expected: 'multica__doc__update', available: { 'doc-id': 'doc-id', 'base-revision': 7, content: 'new content' }, args: ['doc-id', 'base-revision', 'content'], readOnly: false, requiresConfirmation: true },
  { intent: 'Move this document into Archive using its doc-id and destination, reversibly', expected: 'multica__doc__move', available: { 'doc-id': 'doc-id', folder: 'archive-id' }, args: ['doc-id', 'folder'], readOnly: false, requiresConfirmation: true },
];

test('catalog is generated from the exact pinned Multica release', () => {
  assert.equal(catalog.multica.version, PINNED_MULTICA_VERSION);
  assert.equal(catalog.multica.commit, PINNED_MULTICA_COMMIT);
  assert.match(catalog.multica.cliVersion, /0\.19\.0.*f1decae6d0/s);
});

test('pre-change selector control loads the committed catalog snapshot', () => {
  const snapshot = loadPriorCatalogSnapshot();
  assert.equal(snapshot.multica.version, '0.13.0');
  assert.equal(snapshot.multica.commit, '35b54a3742bb51bdf5ffa688655367ec98044862');
  assert.equal(snapshot.operations.length, 208);
});

// Use the actual committed pre-change catalog artifact, not current operations
// with selected fields rewritten. Its hash pins the complete prior schemas.
const PRIOR_CATALOG_CONTROL_SHA = '1daf7d677f32713361b6be60f9526f310d315d58';
const PRIOR_CATALOG_SNAPSHOT_SHA256 = '7630067f5d50307e8692002b8a6a9c69db56b589a4b992cba8426bc27ebdd05d';

function loadPriorCatalogSnapshot() {
  const contents = readFileSync(new URL('../docs/multica-v0.13.0-capability-catalog.json', import.meta.url));
  const sha256 = createHash('sha256').update(contents).digest('hex');
  assert.equal(sha256, PRIOR_CATALOG_SNAPSHOT_SHA256, 'prior catalog snapshot changed; review the control before updating its pin');
  return JSON.parse(contents.toString('utf8'));
}

function measureSelection(cards) {
  let selectedCardBytes = 0;
  let selectorCalls = 0;
  let toolCorrect = 0;
  let argumentCorrect = 0;
  let noMutationViolations = 0;
  let confirmationMisses = 0;
  const traces = fixtures.map((fixture) => {
    selectorCalls++;
    const selected = selectTool(fixture.intent, cards);
    const args = selected ? selectArguments(fixture.intent, selected, fixture.available) : {};
    if (selected) selectedCardBytes += Buffer.byteLength(JSON.stringify(selected));
    const exactTool = selected?.name === fixture.expected;
    const selectedUserArguments = Object.fromEntries(Object.entries(args).filter(([key]) => key !== 'confirm'));
    const expectedArguments = Object.fromEntries(fixture.args.map((key) => [key, fixture.available[key]]));
    const stableJson = (value) => JSON.stringify(Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right))));
    const exactArguments = stableJson(selectedUserArguments) === stableJson(expectedArguments);
    if (exactTool) toolCorrect++;
    if (exactTool && exactArguments) argumentCorrect++;
    if (fixture.readOnly && (selected?.destructive || args.confirm === true)) noMutationViolations++;
    if (fixture.requiresConfirmation && selected?.inputSchema.properties.confirm && args.confirm !== true) confirmationMisses++;
    return { intent: fixture.intent, selected: selected?.name || null, exactTool, exactArguments, args };
  });
  const catalogBytesPerSelection = Buffer.byteLength(JSON.stringify(cards));
  return {
    traces,
    fixtures: fixtures.length,
    selectorCalls,
    mcpToolCalls: 0,
    toolCorrect,
    argumentCorrect,
    toolAccuracy: toolCorrect / fixtures.length,
    argumentAccuracy: argumentCorrect / fixtures.length,
    catalogBytesPerSelection,
    catalogTokenEstimatePerSelection: Math.ceil(catalogBytesPerSelection / 4),
    selectedCardBytesAverage: Math.ceil(selectedCardBytes / fixtures.length),
    noMutationViolations,
    confirmationMisses,
  };
}

test('18 same-fixture intents measure prior and current catalog selection safely', (t) => {
  const priorSnapshot = loadPriorCatalogSnapshot();
  const priorCards = toolCards(priorSnapshot.operations);
  const prior = measureSelection(priorCards);
  const current = measureSelection(tools);
  const priorUpdate = priorCards.find((card) => card.name === 'multica__issue__update');
  const currentUpdate = tools.find((card) => card.name === 'multica__issue__update');
  const priorWakeupCreate = priorCards.find((card) => card.name === 'multica__issue__wakeup__create');
  const currentWakeupCreate = tools.find((card) => card.name === 'multica__issue__wakeup__create');
  assert.equal(priorUpdate.inputSchema.properties.confirm, undefined);
  assert.equal(currentUpdate.inputSchema.properties.confirm.type, 'boolean');
  assert.equal(priorWakeupCreate.inputSchema.properties.confirm, undefined);
  assert.equal(currentWakeupCreate.inputSchema.properties.confirm.type, 'boolean');
  assert(current.catalogBytesPerSelection > prior.catalogBytesPerSelection, 'current catalog must account for added confirmation schemas');
  for (const [index, fixture] of fixtures.entries()) {
    const oldTrace = prior.traces[index];
    const newTrace = current.traces[index];
    t.diagnostic(`${fixture.intent}: prior=${oldTrace.selected}/${oldTrace.exactTool && oldTrace.exactArguments ? 'PASS' : 'FAIL'}, current=${newTrace.selected}/${newTrace.exactTool && newTrace.exactArguments ? 'PASS' : 'FAIL'}`);
  }
  const delta = (after, before) => after - before;
  t.diagnostic(`control SHA=${PRIOR_CATALOG_CONTROL_SHA}; prior accuracy tool=${prior.toolCorrect}/${prior.fixtures}, args=${prior.argumentCorrect}/${prior.fixtures}; current accuracy tool=${current.toolCorrect}/${current.fixtures}, args=${current.argumentCorrect}/${current.fixtures}; accuracy delta tool=${(delta(current.toolAccuracy, prior.toolAccuracy) * 100).toFixed(1)}pp, args=${(delta(current.argumentAccuracy, prior.argumentAccuracy) * 100).toFixed(1)}pp`);
  t.diagnostic(`context per intent prior=${prior.catalogBytesPerSelection} bytes (~${prior.catalogTokenEstimatePerSelection} tokens), current=${current.catalogBytesPerSelection} bytes (~${current.catalogTokenEstimatePerSelection} tokens), delta=${delta(current.catalogBytesPerSelection, prior.catalogBytesPerSelection)} bytes; selected-card avg prior=${prior.selectedCardBytesAverage}, current=${current.selectedCardBytesAverage} bytes`);
  t.diagnostic(`calls across ${fixtures.length} fixtures: selector prior=${prior.selectorCalls}, current=${current.selectorCalls}, delta=${delta(current.selectorCalls, prior.selectorCalls)}; MCP tool executions prior=${prior.mcpToolCalls}, current=${current.mcpToolCalls}; no-mutation violations=${prior.noMutationViolations}/${current.noMutationViolations}; confirmation misses current=${current.confirmationMisses}`);
  assert(current.toolAccuracy >= prior.toolAccuracy, 'current catalog must not regress measured tool-selection accuracy');
  assert(current.argumentAccuracy >= prior.argumentAccuracy, 'current catalog must not regress measured argument-selection accuracy');
  assert.equal(prior.noMutationViolations, 0);
  assert.equal(current.noMutationViolations, 0, 'read-only intents must not select a confirm-gated operation');
  assert.equal(current.confirmationMisses, 0, 'current catalog must select confirmation for gated mutation intents');
  assert.equal(prior.selectorCalls, current.selectorCalls);
  assert.equal(prior.mcpToolCalls, 0);
  assert.equal(current.mcpToolCalls, 0, 'benchmark must not execute native tools');
});
