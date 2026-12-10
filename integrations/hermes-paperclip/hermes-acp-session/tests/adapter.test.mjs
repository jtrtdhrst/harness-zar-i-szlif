import assert from 'node:assert/strict';
import test from 'node:test';
import { createServerAdapter, prepareHermesRun, type } from '../index.mjs';

const ID = 'a4441248-5acc-4c49-87ef-a2a65b875351';
const COMPANY = '901fdd99-c51e-4542-826d-27b222dd30f0';
const ctx = (overrides = {}) => ({
  agent: { id: ID, companyId: COMPANY }, runId: 'run-test',
  config: { model: 'gpt-6-luna', cwd: '/tmp/worktree',
    env: { GH_TOKEN: 'synthetic-fixture-not-a-token', GITHUB_TOKEN: 'synthetic-fixture-not-a-token' } },
  ...overrides,
});

test('adapter is a separate owned type and preserves session codec', () => {
  const a = createServerAdapter();
  assert.equal(type, 'zari_hermes_acp');
  assert.equal(a.type, type);
  assert.ok(a.sessionCodec);
  assert.equal(a.supportsLocalAgentJwt, true);
  assert.equal(a.runtimeToolDelivery, undefined);
});

test('runs exclusively through Hermes ACP with no Codex/OpenCode fallback', async () => {
  let captured;
  const adapter = createServerAdapter({executeAcp: async x => { captured = x; return {exitCode: 0}; }});
  assert.deepEqual(await adapter.execute(ctx()), {exitCode: 0});
  assert.equal(captured.config.agentCommand, '/opt/hermes/bin/hermes -p harness-engineer acp');
  assert.equal(captured.config.acpxAgent, 'custom');
  assert.equal(captured.config.mode, 'oneshot');
  assert.equal(captured.config.permissionMode, 'deny');
  assert.equal(captured.config.nonInteractivePermissions, 'deny');
  assert.equal(captured.runId, 'run-test');
  assert.equal(captured.config.env.GITHUB_TOKEN, 'synthetic-fixture-not-a-token');
  assert.equal(captured.config.cwd, '/tmp/worktree');
});

test('rejects other agents, company, missing run ID and remote execution', () => {
  const bad = [
    ctx({agent: {id: 'another-agent', companyId: COMPANY}}),
    ctx({agent: {id: ID, companyId: 'other-company'}}),
    ctx({runId: ''}),
    ctx({executionTarget: {kind: 'remote', transport: 'sandbox'}}),
  ];
  for (const input of bad) assert.throws(() => prepareHermesRun(input), /denied|not qualified/);
});

test('rejects unsafe configuration overrides and model switches', () => {
  const overrides = [{agentCommand: 'sh -c whoami'}, {acpxAgent: 'codex'},
    {profile: 'default'}, {provider: 'codex'}, {mode: 'persistent'},
    {permissionMode: 'approve-all'}, {nonInteractivePermissions: 'approve-all'},
    {warmHandleIdleMs: 60000}, {model: 'other-model'}];
  for (const invalid of overrides) {
    assert.throws(() => prepareHermesRun(ctx({config: {...ctx().config, ...invalid}})),
      /immutable|approved/);
  }
});

test('never advertises sandbox capability; rejects low-trust local review', () => {
  assert.throws(() => prepareHermesRun(ctx({trustPreset: {name: 'low_trust_review'}})), /sandbox/);
  assert.throws(() => prepareHermesRun(ctx({trustPreset: 'low_trust_review'})), /sandbox/);
  assert.throws(() => prepareHermesRun(ctx({permissions: {trustPreset: 'low_trust_review'}})), /sandbox/);
});

test('testEnvironment requires authentic Hermes ACP check, not a generic HTTP 200', async () => {
  const ok = createServerAdapter({checkBinary: async (cmd, argv) => {
    assert.equal(cmd, '/opt/hermes/bin/hermes');
    assert.deepEqual(argv, ['-p', 'harness-engineer', 'acp', '--check']);
    return {stdout: 'Hermes ACP check OK\n'};
  }});
  assert.equal((await ok.testEnvironment({config: {}})).status, 'pass');
  const fail = createServerAdapter({checkBinary: async () => { throw Error('binary missing'); }});
  assert.equal((await fail.testEnvironment({config: {}})).status, 'fail');
});


test('unauthorized scope rejection never prints secrets or credentials', () => {
  const synthetic = 'SYNTHETIC_GITHUB_ACCESS_VALUE_SHOULD_NOT_APPEAR';
  const input = ctx({agent: {id: 'bad', companyId: COMPANY}, config: {env: {GITHUB_TOKEN: synthetic}}});
  assert.throws(() => prepareHermesRun(input), e => !String(e).includes(synthetic) && /denied/.test(String(e)));
});
