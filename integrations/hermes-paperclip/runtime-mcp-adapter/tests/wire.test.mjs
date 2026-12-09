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
test('Concurrent native gateway runs forward distinct grants only to their own profile', async()=>{
 const calls=[];
 const old=globalThis.fetch;
 const engineer=ctx();
 engineer.agent.id='f0ca0d73-8503-44c6-9ca3-5a568c6a620d';
 engineer.agent.name='Engineer';
 engineer.runId='00000000-0000-4000-8000-000000000002';
 engineer.config.apiBaseUrl='http://127.0.0.1:18642/p/zari-engineer';
 const engineerToken='synthetic-engineer-token-123456789012345';
 engineer.runtimeMcp={getServers:()=>[{name:'Assigned tools',url:'https://paperclip.zariszlif.pl/mcp/gateways/gw_'+'b'.repeat(32),token:engineerToken}]};
 globalThis.fetch=async (input,init)=>{
  const url=String(input);calls.push({url,init});
  const runId=url.includes('/p/zari-engineer/')?'hermes-engineer-2':'hermes-reviewer-1';
  if(url.endsWith('/v1/runs'))return new Response(JSON.stringify({run_id:runId,status:'started'}),{status:200,headers:{'content-type':'application/json'}});
  if(url.endsWith('/events'))return new Response('event: run.completed\ndata: '+JSON.stringify({run_id:runId,status:'completed',output:'done'})+'\n\n',{status:200,headers:{'content-type':'text/event-stream'}});
  return new Response(JSON.stringify({run_id:runId,status:'completed',output:'done'}),{status:200,headers:{'content-type':'application/json'}});
 };
 try {
  const cases=[[ctx(),'zari-github-pr-reviewer',secret,engineerToken],[engineer,'zari-engineer',engineerToken,secret]];
  const adapter=createServerAdapter();
  assert.equal(adapter.runtimeToolDelivery,'native_mcp');
  assert.equal(adapter.supportsLocalAgentJwt,false);
  const outputs=await Promise.all(cases.map(([c])=>adapter.execute(c)));
  for(const [c,profile,token,foreignToken] of cases){
   const prefix=`http://127.0.0.1:18642/p/${profile}/`;
   const own=calls.filter(x=>x.url.startsWith(prefix));
   const create=own.find(x=>x.url.endsWith('/v1/runs'));
   assert.ok(create,'POST /v1/runs was not dispatched');
   assert.equal(create.init.headers['Idempotency-Key'],c.runId);
   assert.equal(create.init.headers['X-Paperclip-Run-Id'],c.runId);
   assert.equal(create.init.headers['X-Hermes-Session-Key'],'paperclip:run:'+c.runId);
   const body=JSON.parse(create.init.body);
   assert.equal(body.paperclip_run_mcp.profile,profile);
   assert.equal(body.paperclip_run_mcp.run_id,c.runId);
   assert.equal(body.paperclip_run_mcp.servers[0].token,token);
   assert.ok(!JSON.stringify(own).includes(foreignToken));
   assert.ok(!body.input.includes(token));assert.ok(!body.instructions.includes(token));
   assert.ok(own.every(x=>x.init.redirect==='error'));
  }
  assert.ok(outputs.every(r=>!JSON.stringify(r).includes(secret)&&!JSON.stringify(r).includes(engineerToken)));
  console.log('Concurrent gateway wire fixture: separate run IDs, profile routes, tokens and redirect guards.');
 } finally {globalThis.fetch=old}
});
