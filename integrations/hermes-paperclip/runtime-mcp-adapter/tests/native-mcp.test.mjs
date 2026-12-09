import { test } from 'node:test';
import assert from 'node:assert/strict';
import { prepareNativeRun, executeNativeRun } from '../native-mcp.mjs';
const reviewer='e3646cdf-8093-4645-a391-0418a0bcdcc4';
const run='00000000-0000-4000-8000-000000000001';
const secret='synthetic-run-bound-test-bearer-1234567';
const url='https://paperclip.zariszlif.pl/mcp/gateways/gw_'+'a'.repeat(32);
const ctx=()=>({agent:{id:reviewer,companyId:'901fdd99-c51e-4542-826d-27b222dd30f0'},runId:run,
 context:{taskId:'b40115b4-4f4d-4932-98b8-63a6d5bbe0c7'},config:{apiBaseUrl:'http://127.0.0.1:18642/p/zari-github-pr-reviewer',
 sessionKeyStrategy:'issue',payloadTemplate:{paperclip_run_mcp:{token:'forged-must-not-be-used'},arbitrary:'unchanged'},
 headers:{'X-Paperclip-Run-Id':'forged-run-id'}},
 runtimeMcp:{getServers:()=>[{name:'GitHub Bot',url,token:secret}]},
 onLog:()=>{},onMeta:()=>{},
});
test('Native token transport is run-bound, not persisted in issue or model text',()=>{
 const p=prepareNativeRun(ctx());assert.equal(p.error,undefined);
 assert.equal(p.ctx.config.sessionKeyStrategy,'run');
 assert.equal(p.ctx.config.headers['X-Paperclip-Run-Id'],run);
 const grant=p.ctx.config.payloadTemplate.paperclip_run_mcp;
 assert.equal(grant.run_id,run);assert.equal(grant.profile,'zari-github-pr-reviewer');
 assert.equal(grant.issue_id,'b40115b4-4f4d-4932-98b8-63a6d5bbe0c7');
 assert.equal(grant.scopes[0],'tools:call');
 assert.equal(grant.servers[0].token,secret);
 assert.equal(grant.servers[0].name,'GitHub_Bot');
 assert.equal(p.ctx.config.payloadTemplate.arbitrary,'unchanged');
 assert.ok(!JSON.stringify(p.ctx.context).includes(secret));
 assert.ok(!JSON.stringify(p.ctx.context).includes('forged-must-not-be-used'));
 assert.ok(!JSON.stringify(ctx().config.payloadTemplate.paperclip_run_mcp).includes(secret));
});
test('Missing or untrusted native grants fail before dispatch',()=>{
 const cases=[
  c=>{c.runtimeMcp=null},
  c=>{c.runtimeMcp={getServers:()=>[]}},
  c=>{c.runtimeMcp={getServers:()=>[{name:'Bot',url:'https://evil.invalid/mcp',token:secret}]}},
  c=>{c.runtimeMcp={getServers:()=>[{name:'Bot',url:url+'?redirect=evil',token:secret}]}},
  c=>{c.runtimeMcp={getServers:()=>[{name:'Bot',url,token:'too-short'}]}},
  c=>{c.runtimeMcp={getServers:()=>[{name:'Bot',url,token:secret},{name:'Bot',url,token:secret}]}},
  c=>{c.config.apiBaseUrl='http://127.0.0.1:18642/p/cho'},
  c=>{c.config.apiBaseUrl='http://evil.invalid/p/zari-github-pr-reviewer'},
  c=>{c.context={}},
  c=>{c.runId='fake-run'},
 ];
 for (const change of cases){const c=ctx();change(c);const p=prepareNativeRun(c);assert.ok(p.error?.errorCode,JSON.stringify(c));}
});
test('Unrelated agents use the built-in gateway without the review transport',async()=>{
 const c=ctx();c.agent.id='another-agent';let calls=0;
 const result=await executeNativeRun(c,async arg=>{calls++;assert.equal(arg,c);return {exitCode:0}});
 assert.equal(calls,1);assert.equal(result.exitCode,0);
});
test('Prepares exact one-hop receiver payload and strips bearer from logs/results',async()=>{
 const c=ctx();const logs=[];const metas=[];c.onLog=async(_,data)=>logs.push(data);
 c.onMeta=async data=>metas.push(data);
 const result=await executeNativeRun(c,async p=>{
  assert.equal(p.config.sessionKeyStrategy,'run');
  assert.equal(p.config.payloadTemplate.paperclip_run_mcp.servers[0].url,url);
  await p.onLog('stdout','test '+secret);
  await p.onMeta({detail:secret});
  return {exitCode:0,summary:'test '+secret,resultJson:{status:'completed',output:'test '+secret}};
 });
 assert.equal(result.exitCode,0);
 assert.ok(!JSON.stringify(result).includes(secret));
 assert.ok(!JSON.stringify(logs).includes(secret));
 assert.ok(!JSON.stringify(metas).includes(secret));
});
test('Core /mcp gateway supports exact endpoints only',()=>{
 for(const endpoint of [url,'https://paperclip.zariszlif.pl/api/mcp/project-tools','https://paperclip.zariszlif.pl/mcp/runtime-tools','https://paperclip-mcp.zariszlif.pl/mcp']){
  const c=ctx();c.agent.id='f0ca0d73-8503-44c6-9ca3-5a568c6a620d';
  c.config.apiBaseUrl='http://127.0.0.1:18642/p/zari-engineer';
  c.runtimeMcp={getServers:()=>[{name:'Paperclip',url:endpoint,token:secret}]};
  assert.equal(prepareNativeRun(c).error,undefined,endpoint);
 }
 for(const endpoint of ['http://paperclip.zariszlif.pl/mcp/gateways/gw_'+'a'.repeat(32),'https://paperclip.zariszlif.pl.evil.com/mcp/gateways/gw_'+'a'.repeat(32),'https://paperclip.zariszlif.pl:8443/mcp/gateways/gw_'+'a'.repeat(32)]){
  const c=ctx();c.agent.id='f0ca0d73-8503-44c6-9ca3-5a568c6a620d';
  c.config.apiBaseUrl='http://127.0.0.1:18642/p/zari-engineer';
  c.runtimeMcp={getServers:()=>[{name:'Paperclip',url:endpoint,token:secret}]};
  assert.equal(prepareNativeRun(c).error.errorCode,'mcp_assignment_invalid');
 }
});
test('Provider/transport failure fails closed without bearer leaks',async()=>{
 const c=ctx();let count=0;
 const r=await executeNativeRun(c,async()=>{count++;throw Error(secret)});
 assert.equal(count,1);assert.equal(r.errorCode,'native_gateway_dispatch_failed');
 assert.ok(!JSON.stringify(r).includes(secret));
});

test('All eight delivery agents map only to their own named Hermes profile',()=>{
 const pairs=[
  ['f0ca0d73-8503-44c6-9ca3-5a568c6a620d','zari-engineer'],
  ['a4441248-5acc-4c49-87ef-a2a65b875351','zari-harness-engineer'],
  ['d1bfaecc-430b-4971-a88a-74497df70617','zari-cto'],
  ['7a169068-165a-4bef-a54f-a21ce586d652','zari-cho'],
  ['cc206bfe-fdc6-4d44-829a-6f9ab509a3b0','zari-coo'],
  ['88cdeddf-9106-4692-afc1-ecf0df3f1a2f','zari-mcp-engineer'],
  ['c95016db-207d-4d6f-b907-1f125317b959','zari-ui-qa'],
  [reviewer,'zari-github-pr-reviewer'],
 ];
 for (const [id,profile] of pairs){
  const c=ctx();c.agent.id=id;c.config.apiBaseUrl=`http://127.0.0.1:18642/p/${profile}`;
  const prepared=prepareNativeRun(c);assert.equal(prepared.error,undefined);
  assert.equal(prepared.ctx.config.payloadTemplate.paperclip_run_mcp.profile,profile);
  assert.equal(prepared.ctx.config.payloadTemplate.paperclip_run_mcp.agent_id,id);
  assert.equal(prepared.ctx.config.payloadTemplate.paperclip_run_mcp.servers.length,1);
  c.agent.companyId='foreign-company';assert.equal(prepareNativeRun(c).error.errorCode,'agent_company_mismatch');
  c.agent.companyId='901fdd99-c51e-4542-826d-27b222dd30f0';
  c.config.apiBaseUrl=`http://127.0.0.1:18642/p/${profile==='zari-engineer'?'zari-cto':'zari-engineer'}`;
  assert.equal(prepareNativeRun(c).error.errorCode,'profile_endpoint_invalid');
 }
});
test('Ordinary text-only tasks receive no fabricated grant; forged static envelopes are denied',()=>{
 const c=ctx();c.agent.id='f0ca0d73-8503-44c6-9ca3-5a568c6a620d';
 c.config.apiBaseUrl='http://127.0.0.1:18642/p/zari-engineer';c.runtimeMcp=undefined;
 assert.equal(prepareNativeRun(c).error.errorCode,'static_mcp_envelope_denied');
 c.config.payloadTemplate=JSON.stringify({paperclip_run_mcp:{token:'forged'}});
 assert.equal(prepareNativeRun(c).error.errorCode,'static_mcp_envelope_denied');
 delete c.config.payloadTemplate;
 assert.equal(prepareNativeRun(c).passthrough,true);
 c.runtimeMcp={getServers:()=>[]};assert.equal(prepareNativeRun(c).passthrough,true);
 c.runtimeMcp={getServers:()=>({unexpected:'shape'})};assert.equal(prepareNativeRun(c).error.errorCode,'mcp_assignment_unavailable');
 c.runtimeMcp={getServers:()=>{throw Error('issuer failure')}};assert.equal(prepareNativeRun(c).error.errorCode,'mcp_assignment_unavailable');
});


test('Native connection controls reach task-bound development runs, not low-trust reviews',()=>{
 const control={name:'Paperclip connections',url:'https://paperclip.zariszlif.pl/mcp/runtime-tools',token:'synthetic-control-token-123456789'};
 const assigned={name:'Assigned tools',url,token:secret};
 const r=ctx();r.runtimeMcp={getServers:()=>[control]};
 assert.equal(prepareNativeRun(r).error.errorCode,'review_assignment_unavailable');
 r.runtimeMcp={getServers:()=>[control,assigned]};
 const reviewed=prepareNativeRun(r);assert.equal(reviewed.error,undefined);
 assert.equal(reviewed.ctx.config.payloadTemplate.paperclip_run_mcp.servers.length,1);
 assert.ok(!JSON.stringify(reviewed.ctx.config.payloadTemplate).includes(control.token));
 r.runtimeMcp={getServers:()=>[assigned,{...control,url:'https://paperclip.zariszlif.pl/api/mcp/project-tools'}]};
 assert.equal(prepareNativeRun(r).error.errorCode,'review_project_control_denied');
 const e=ctx();e.agent.id='f0ca0d73-8503-44c6-9ca3-5a568c6a620d';e.config.apiBaseUrl='http://127.0.0.1:18642/p/zari-engineer';e.runtimeMcp={getServers:()=>[control]};
 const dev=prepareNativeRun(e);assert.equal(dev.error,undefined);assert.equal(dev.ctx.config.payloadTemplate.paperclip_run_mcp.servers[0].token,control.token);
 e.context={};delete e.config.payloadTemplate;assert.equal(prepareNativeRun(e).passthrough,true);
 e.runtimeMcp={getServers:()=>[assigned]};assert.equal(prepareNativeRun(e).error.errorCode,'task_scope_missing');
});
