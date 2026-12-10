import assert from 'node:assert/strict';
import test from 'node:test';
import { createServerAdapter, prepareHermesRun, executeHermesAcp, type } from '../index.mjs';

const ID = 'a4441248-5acc-4c49-87ef-a2a65b875351';
const COMPANY = '901fdd99-c51e-4542-826d-27b222dd30f0';
const ctx = (overrides = {}) => ({
  agent: { id: ID, companyId: COMPANY }, runId: 'run-test',
  onLog: async () => {},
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
  assert.equal(a.runtimeToolDelivery, 'native_mcp');
});

test('runs exclusively through Hermes ACP with no Codex/OpenCode fallback', async () => {
  let captured;
  const adapter = createServerAdapter({executeAcp: async x => { captured = x; return {exitCode: 0}; }});
  assert.deepEqual(await adapter.execute(ctx()), {exitCode: 0});
  assert.equal(captured.config.agentCommand, '/opt/hermes/bin/hermes -p harness-engineer acp');
  assert.equal(captured.config.agent, 'custom');
  assert.equal(captured.config.acpxAgent, undefined);
  assert.equal(captured.config.mode, 'oneshot');
  assert.equal(captured.config.permissionMode, 'deny');
  assert.equal(captured.config.nonInteractivePermissions, 'deny');
  assert.equal(captured.runId, 'run-test');
  assert.equal(captured.config.env.GITHUB_TOKEN, 'synthetic-fixture-not-a-token');
  assert.equal(captured.config.cwd, '/tmp/worktree');
});

test('passes issuer-scoped native MCP grants into the actual ACP engine without persisting credentials', async () => {
  const grant = { name: 'GitHub Bot', url: 'https://paperclip.zariszlif.pl/mcp/gateways/gw_test',
    token: 'synthetic-only-not-a-secret', connectionId: 'staging-grant' };
  const runtimeMcp = { getServers: () => [grant] };
  let received;
  const adapter = createServerAdapter({ executeAcp: async ctx => {
    received = ctx;
    return { exitCode: 0 };
  } });
  await adapter.execute(ctx({runtimeMcp}));
  assert.equal(received.runtimeMcp, runtimeMcp);
  assert.deepEqual(received.runtimeMcp.getServers(), [grant]);
  assert.equal(received.config.env.GITHUB_TOKEN, 'synthetic-fixture-not-a-token');
  assert.equal(received.config.runtimeMcp, undefined);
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
    {profile: 'default'}, {agent: 'claude'}, {provider: 'codex'}, {mode: 'persistent'},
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
    assert.deepEqual(argv.slice(0, 2), ['-p', 'harness-engineer']);
    const action = argv.slice(2).join(' ');
    return {stdout: action === 'acp --check' ? 'Hermes ACP check OK\n'
      : action === 'config get model.default' ? 'gpt-6-luna\n'
      : action === 'config get model.provider' ? 'openai-codex\n' : ''};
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


test('delivers real successful ACP final summary to Paperclip when streaming is absent', async () => {
  const seen=[];
  const result = await executeHermesAcp(ctx({onLog:async (stream,chunk)=>seen.push({stream,chunk})}),
    async () => ({exitCode:0,summary:'HERMES_ACP_PER_RUN_STAGING_PASS'}));
  assert.equal(result.exitCode,0);
  assert.equal(seen.length,1);
  assert.deepEqual(JSON.parse(seen[0].chunk),{type:'acpx.text_delta',text:'HERMES_ACP_PER_RUN_STAGING_PASS',channel:'output',tag:'final'});
});

test('does not duplicate streamed output or promote errors/fallback status to assistant speech', async () => {
  const make = async (engine) => {
    const seen=[];
    await executeHermesAcp(ctx({onLog:async (_stream,chunk)=>seen.push(chunk)}),engine);
    return seen;
  };
  const streamed=await make(async input=>{
    await input.onLog('stdout',JSON.stringify({type:'acpx.text_delta',channel:'output',text:'hello'}));
    return {exitCode:0,summary:'hello'};
  });
  assert.equal(streamed.length,1);
  assert.equal((await make(async()=>({exitCode:1,summary:'error detail'}))).length,0);
  assert.equal((await make(async()=>({exitCode:0,summary:'completed'}))).length,0);
});

test('rejects a missing profile model pin in the native executable readiness check', async () => {
  const a=createServerAdapter({checkBinary:async (_cmd,args)=>({stdout:args.includes('--check')?'Hermes ACP check OK\n': ''})});
  assert.equal((await a.testEnvironment({config:{}})).status,'fail');
});


test('Hermes assistant text may arrive as many ACP chunks; forward them unchanged and once', async () => {
  const chunks=[];
  const result=await executeHermesAcp(ctx({onLog:async (_stream,chunk)=>chunks.push(chunk)}), async input=>{
    const text='HERMES_ACP_PER_RUN_STAGING_PASS';
    for (const piece of text.match(/.{1,4}/g)) {
      await input.onLog('stdout',JSON.stringify({type:'acpx.text_delta',channel:'output',text:piece,tag:'agent_message_chunk'})+'\n');
    }
    return {exitCode:0,summary:text};
  });
  assert.equal(result.exitCode,0);
  assert.equal(chunks.length,8);
  assert.equal(chunks.map(x=>JSON.parse(x).text).join(''),'HERMES_ACP_PER_RUN_STAGING_PASS');
  assert.equal(chunks.filter(x=>JSON.parse(x).tag==='final').length,0);
});
