import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServerAdapter } from '../index.mjs';

const run='00000000-0000-4000-8000-000000000001';
const secret='synthetic-run-token-36chars-1234567890';
const ctx=()=>({
 agent:{id:'e3646cdf-8093-4645-a391-0418a0bcdcc4',name:'GitHub PR Reviewer',companyId:'901fdd99-c51e-4542-826d-27b222dd30f0'},
 runId:run,config:{apiBaseUrl:'http://127.0.0.1:18642/p/zari-github-pr-reviewer',apiKey:'synthetic-reviewer-key',timeoutSec:8,sessionKeyStrategy:'issue'},
 context:{taskId:'b40115b4-4f4d-4932-98b8-63a6d5bbe0c7',issueId:'b40115b4-4f4d-4932-98b8-63a6d5bbe0c7'},
 runtimeMcp:{getServers:()=>[{name:'GitHub Bot',url:'https://paperclip.zariszlif.pl/mcp/gateways/gw_'+'a'.repeat(32),token:secret}]},
 onLog: async()=>{}, onMeta:async()=>{}, onDispatch:()=>{}, onEvent:async()=>{},
});
test('Native gateway built-in execute forwards run grant only in private POST body', async()=>{
 const calls=[];
 const old=globalThis.fetch;
 globalThis.fetch=async (input,init)=>{
  const url=String(input);calls.push({url,init});
  if(url.endsWith('/v1/runs'))return new Response(JSON.stringify({run_id:'hermes-test-1',status:'started'}),{status:200,headers:{'content-type':'application/json'}});
  if(url.endsWith('/events'))return new Response('event: run.completed\ndata: {"run_id":"hermes-test-1","status":"completed","output":"done"}\n\n',{status:200,headers:{'content-type':'text/event-stream'}});
  return new Response(JSON.stringify({run_id:'hermes-test-1',status:'completed',output:'done'}),{status:200,headers:{'content-type':'application/json'}});
 };
 try {
  const r=await createServerAdapter().execute(ctx());
  const create=calls.find(c=>c.url.endsWith('/v1/runs'));
  assert.ok(create,'POST /v1/runs was not dispatched');
  assert.equal(create.url,'http://127.0.0.1:18642/p/zari-github-pr-reviewer/v1/runs');
  assert.equal(create.init.headers['Idempotency-Key'],run);
  assert.equal(create.init.headers['X-Paperclip-Run-Id'],run);
  assert.equal(create.init.headers['X-Hermes-Session-Key'],'paperclip:run:'+run);
  const body=JSON.parse(create.init.body);
  assert.equal(body.paperclip_run_mcp.profile,'zari-github-pr-reviewer');
  assert.equal(body.paperclip_run_mcp.run_id,run);
  assert.equal(body.paperclip_run_mcp.servers[0].token,secret);
  assert.ok(!body.input.includes(secret));
  assert.ok(!body.instructions.includes(secret));
  assert.ok(!JSON.stringify(r).includes(secret));
  // The installed vendor transport does not force redirect:error. Do NOT infer
  // redirect safety from an undefined fetch redirect policy; exact loopback
  // routing is necessary but not a full redirect-negative proof.
  assert.ok(calls.every(c=>c.url.startsWith('http://127.0.0.1:18642/p/zari-github-pr-reviewer/')));
  console.log('Gateway wire sent private run-grant envelope; Hermes API request shape matches the owned receiver.');
 } finally {globalThis.fetch=old}
});
