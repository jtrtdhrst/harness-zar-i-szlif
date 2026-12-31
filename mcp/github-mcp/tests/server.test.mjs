import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeServer, deleteRefWithLease, casDeleteArgs } from '../server.mjs';
import { REPO,SHA,fixture } from './server-fixture.mjs';

test('real HTTP MCP initialize/list + no token denied',async()=>{
  const f=await fixture();try{
    const x=await f.request('github_repo_info',{repo:REPO},false);assert.equal(x.http,401);
    const y=await fetch(f.root+'/mcp',{method:'POST',headers:{authorization:'Bearer my-private-token'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    assert.equal((await y.json()).result.tools.length,38);
  }finally{await f.close()}
});
test('tool metadata requires OAuth for every BGH tool',async()=>{
 const f=await fixture();try{
  const response=await fetch(f.root+'/mcp',{method:'POST',headers:{authorization:'Bearer my-private-token'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
  const tools=(await response.json()).result.tools;
   assert.equal(tools.length,38);
  for(const tool of tools){
    assert.deepEqual(tool.securitySchemes,[{type:'oauth2',scopes:[]}]);
    assert.deepEqual(tool._meta.securitySchemes,[{type:'oauth2',scopes:[]}]);
  }
 }finally{await f.close()}
});
test('missing bearer returns protected resource OAuth challenge and no provider traffic',async()=>{
 const f=await fixture();try{
  const response=await fetch(f.root+'/mcp',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
  assert.equal(response.status,401);
  assert.match(response.headers.get('www-authenticate'),/^Bearer resource_metadata="https:\/\/github-ops-mcp\.zariszlif\.pl\/\.well-known\/oauth-protected-resource\/mcp"/);
  assert.equal((await response.json()).error,'invalid_token');
  assert.equal(f.calls.length,0);
 }finally{await f.close()}
});
test('GET /mcp has protocol-appropriate 405 rather than misleading 404',async()=>{
 const f=await fixture();try{
  const response=await fetch(f.root+'/mcp');
  assert.equal(response.status,405);
  assert.equal(response.headers.get('allow'),'POST');
 }finally{await f.close()}
});
test('client URL variants (trailing slash, query, DELETE) do not 404',async()=>{
 const f=await fixture();try{
  for(const path of ['/mcp/','/mcp?sessionId=stale']){
   const r=await fetch(f.root+path,{method:'POST',headers:{authorization:'Bearer my-private-token','content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'initialize',params:{}})});
   assert.equal(r.status,200,path);
  }
  const del=await fetch(f.root+'/mcp',{method:'DELETE',headers:{authorization:'Bearer my-private-token'}});
  assert.equal(del.status,204);
  const h=await fetch(f.root+'/health?probe=1');
  assert.equal(h.status,200);
 }finally{await f.close()}
});
test('repo allowlist and live read',async()=>{
  const f=await fixture();try{
    assert.equal((await f.request('github_repo_info',{repo:REPO})).body.result.structuredContent.full_name,REPO);
     assert.match((await f.request('github_repo_info',{repo:'someone/private'})).body.result.content[0].text,/ARGUMENT_INVALID/);
    assert.equal(f.calls.length,1);
  }finally{await f.close()}
});
test('no GitHub token fails closed',async()=>{
  const f=await fixture({githubToken:''});try{
    const x=await f.request('github_repo_info',{repo:REPO});assert.match(x.body.result.content[0].text,/AUTH_NOT_CONFIGURED/);assert.equal(f.calls.length,0);
  }finally{await f.close()}
});
test('preview supports abandoned and closed-unmerged branches while rejecting stale and protected refs',async()=>{
 for(const opt of [{branchSHA:'b'.repeat(40),err:'STALE_SHA'},{protectedBranch:true,err:'PROTECTED'}]){
   const f=await fixture(opt);
   try {
    const x=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
    assert.match(x.body.result.content[0].text,new RegExp(opt.err));
    assert.equal(f.calls.some(([method])=>method==='DELETE'),false);
   }finally{await f.close()}
  }
 for(const [opt,history,pr] of [[{merged:false},'abandoned',null],[{merged:false,closedUnmerged:true},'closed_unmerged',987]]){
   const f=await fixture(opt);
   try{
     const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
     assert.equal(out.body.result.structuredContent.eligible,true);
     assert.equal(out.body.result.structuredContent.history,history);
     assert.equal(out.body.result.structuredContent.closed_pr,pr);
     assert.equal(f.calls.some(([method])=>method==='DELETE'),false);
   }finally{await f.close()}
 }
});
test('deletion is advertised but fails closed before any traffic without GitHub token',async()=>{
 const f=await fixture({writesEnabled:true,allowDeletion:true,githubToken:''});
 try{
  const list=await fetch(f.root+'/mcp',{method:'POST',headers:{authorization:'Bearer my-private-token'},
    body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
  assert.equal((await list.json()).result.tools.some(t=>t.name==='github_delete_merged_branch'),true,'the CAS delete must be advertised');
  const x=await f.request('github_delete_merged_branch',{repo:REPO,branch:'fix/old',expected_sha:SHA});
  assert.match(x.body.result.content[0].text,/GITHUB_TOKEN_MISSING/);
  assert.equal(f.calls.length,0,'no provider traffic before the credential gate');
 }finally{await f.close()}
});
test('deletion never runs with writes disabled even when a push credential exists',async()=>{
 const f=await fixture({writesEnabled:false,});
 try{
  const x=await f.request('github_delete_merged_branch',{repo:REPO,branch:'fix/old',expected_sha:SHA});
  assert.match(x.body.result.content[0].text,/WRITE_DISABLED/);
  assert.equal(f.calls.length,0);
 }finally{await f.close()}
});
test('open PR and unreachable merge commit prevent preview',async()=>{
 for(const opt of [{openPR:true,err:'OPEN_PR'},{mergeReachable:false,err:'MERGE_NOT_REACHABLE'}]){
  const f=await fixture(opt);
  try{
   const x=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
   assert.match(x.body.result.content[0].text,new RegExp(opt.err));
  }finally{await f.close()}
 }
});
test('squash-merged PR is eligible for preview only, never deletes',async()=>{
 const f=await fixture({ahead:9});
 try{
  const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
  assert.equal(out.body.result.structuredContent.eligible,true);
  assert.equal(out.body.result.structuredContent.deletion_supported,false);
  assert.equal(out.body.result.structuredContent.merged_pr,987);
  assert.equal(f.calls.filter(([method])=>method==='DELETE').length,0);
 }finally{await f.close()}
});
test('real GitHub-style merged PR with null individual merge SHA keeps independently verified merge proof',async()=>{
  const f=await fixture({individualMergeShaNull:true,ahead:7});
  try{
    const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
    assert.equal(out.body.result.structuredContent.eligible,true);
    assert.equal(out.body.result.structuredContent.merged_pr,987);
    assert.equal(out.body.result.structuredContent.deletion_supported,false);
    assert.ok(f.calls.some(([method,path])=>method==='GET'&&path.endsWith('/pulls/987')));
    assert.ok(f.calls.some(([method,path])=>method==='GET'&&path.includes('/compare/')));
    assert.equal(f.calls.some(([method])=>method!=='GET'),false);
  }finally{await f.close()}
});
test('both PR projections may omit merge SHA; verified merge event and main ancestry still required',async()=>{
  for(const opt of [
    {associatedMergeShaNull:true,individualMergeShaNull:true},
    {associatedMergeShaNull:true,individualMergeShaNull:false},
    {associatedMergeShaNull:false,individualMergeShaNull:true}]){
    const f=await fixture(opt);
    try{
      const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
      assert.equal(out.body.result.structuredContent?.eligible,true);
      assert.equal(f.calls.some(([method,path])=>method==='GET'&&path.endsWith('/issues/987/events?per_page=100')),Boolean(opt.associatedMergeShaNull&&opt.individualMergeShaNull));
      assert.ok(f.calls.some(([method,path])=>method==='GET'&&path.includes('/compare/')));
      assert.equal(f.calls.some(([method])=>method!=='GET'),false);
    }finally{await f.close()}
  }
});
test('missing or inconsistent merge event fails closed',async()=>{
 for(const [opt,err] of [
   [{associatedMergeShaNull:true,individualMergeShaNull:true,mergeEventMissing:true},'MERGE_NOT_VERIFIED'],
   [{associatedMergeShaNull:true,individualMergeShaNull:true,mergeEventMismatch:true},'MERGE_NOT_REACHABLE']]){
   const f=await fixture(opt);
   try{
     const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
     assert.equal(out.body.result.isError,true);
     assert.match(out.body.result.content[0].text,new RegExp(err));
     assert.equal(f.calls.some(([method])=>method!=='GET'),false);
   }finally{await f.close()}
 }
});
test('preview uses immutable commit associations when closed PR history is omitted',async()=>{
  const f=await fixture({closedFeedMissing:true});
  try{
    const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
    assert.equal(out.body.result.structuredContent.eligible,true);
    assert.equal(out.body.result.structuredContent.history,'merged');
    assert.equal(out.body.result.structuredContent.merged_pr,987);
    assert.equal(f.calls.some(([method])=>method!=='GET'),false);
  }finally{await f.close()}
});
test('commit association unavailable falls back to paginated PR list but always verifies individual PR',async()=>{
  const f=await fixture({commitFeedMissing:true});
  try{
    const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
    assert.equal(out.body.result.structuredContent.merged_pr,987);
    assert.ok(f.calls.some(([method,path])=>method==='GET'&&path.includes('/pulls?state=closed&')));
    assert.ok(f.calls.some(([method,path])=>method==='GET'&&path.endsWith('/pulls/987')));
  }finally{await f.close()}
});
test('preview still validates identified merged PRs and safely accepts missing closed-history evidence',async()=>{
  for(const opt of [{individualMerged:false},{individualRepoChanged:true}]){
    const f=await fixture(opt);
    try{
      const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
      assert.equal(out.body.result.isError,true);
      assert.match(out.body.result.content[0].text,/MERGE_NOT_VERIFIED/);
      assert.equal(f.calls.some(([method])=>method!=='GET'),false);
    }finally{await f.close()}
  }
  const f=await fixture({commitFeedMissing:true,closedFeedMissing:true});
  try{
    const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
    assert.equal(out.body.result.structuredContent.eligible,true);
    assert.equal(out.body.result.structuredContent.history,'abandoned');
    assert.equal(f.calls.some(([method])=>method!=='GET'),false);
  }finally{await f.close()}
});
test('health distinguishes liveness from authorization of writes',async()=>{
  for(const [writesEnabled,gate] of [[false,'WRITE_DISABLED'],[true,'PERMISSIONS_NOT_PROBED']]){
    const f=await fixture({writesEnabled});
    try{
      const r=await fetch(f.root+'/health');
      assert.equal(r.status,200);
      const body=await r.json();
      assert.equal(body.alive,true);
      assert.equal(body.writes_enabled,writesEnabled);
      assert.equal(body.write_ready,false);
      assert.equal(body.write_gate,gate);
    }finally{await f.close()}
  }
});

test('health readiness returns an error status when the GitHub provider token is missing',async()=>{
 const f=await fixture({githubToken:''});
 try{
   const response=await fetch(f.root+'/health');
   const body=await response.json();
   assert.equal(response.status,503);
   assert.equal(body.alive,true);
   assert.equal(body.ready,false);
   assert.equal(body.github_configured,false);
 }finally{await f.close()}
});

test('health treats configured Cloudflare Access as an inbound authentication path',async()=>{
  const f=await fixture({callerToken:'',accessVerifier:async token=>token==='owner-access'});
  try{
    const health=await (await fetch(f.root+'/health')).json();
    assert.equal(health.ready,true);
    assert.equal(health.ingress_configured,true);
    const response=await fetch(f.root+'/mcp',{method:'POST',headers:{'content-type':'application/json','cf-access-jwt-assertion':'owner-access'},
      body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    assert.equal(response.status,200);
    assert.equal((await response.json()).result.tools.length,38);
  }finally{await f.close()}
});

test('staging and known live Coolify branch are never eligible',async()=>{
 const f=await fixture();
 try{
  for(const branch of ['ZARI-155','staging/github-ops','hold/release','operator/safety']){
   const out=await f.request('github_preview_branch_delete',{repo:REPO,branch,expected_sha:SHA});
   assert.match(out.body.result.content[0].text,/BRANCH_DENIED/);
  }
  assert.equal(f.calls.length,0);
 }finally{await f.close()}
});
test('workflow dispatch is unavailable even with write flag enabled',async()=>{
  const f=await fixture({writesEnabled:true});try{
    const list=await fetch(f.root+'/mcp',{method:'POST',headers:{authorization:'Bearer my-private-token'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    assert.equal((await list.json()).result.tools.some(t=>t.name==='github_dispatch_workflow'),false);
    const out=await f.request('github_dispatch_workflow',{repo:REPO,workflow:'release-lanes-policy.yml',expected_sha:SHA});
    assert.match(out.body.result.content[0].text,/TOOL_UNKNOWN/);
    assert.equal(f.calls.length,0);
  }finally{await f.close()}
});

test('run cancellation exact SHA and allowlisted flow',async()=>{
 const f=await fixture({writesEnabled:true});try{
    assert.match((await f.request('github_cancel_workflow_run',{repo:REPO,run_id:123,expected_sha:'b'.repeat(40)})).body.result.content[0].text,/STALE_SHA/);
    assert.equal((await f.request('github_cancel_workflow_run',{repo:REPO,run_id:123,expected_sha:SHA})).body.result.structuredContent.cancel_requested,true);
 }finally{await f.close()}
});
test('read-only tools fail closed for missing provider admin rights',async()=>{
 const f=await fixture();try{
    for(const name of ['github_get_rulesets','github_get_actions_permissions','github_get_branch_protection'])assert.ok((await f.request(name,{repo:REPO})).body.result.structuredContent);
 }finally{await f.close()}
});

test('Cloudflare Access RS256 JWT accepts owner but rejects forgery and wrong claims',async()=>{
 const {generateKeyPairSync,sign}=await import('node:crypto');
 const {privateKey,publicKey}=generateKeyPairSync('rsa',{modulusLength:2048});
 const jwk={...publicKey.export({format:'jwk'}),kid:'test-kid',alg:'RS256',use:'sig'};
 const issuer='https://example.cloudflareaccess.com', audience='example-aud', now=Math.floor(Date.now()/1000);
 const jwt=(extra={},forged=false)=>{
   const hdr=Buffer.from(JSON.stringify({alg:'RS256',typ:'JWT',kid:'test-kid'})).toString('base64url');
   const body=Buffer.from(JSON.stringify({iss:issuer,aud:audience,email:'owner@example.com',iat:now-10,nbf:now-10,exp:now+600,...extra})).toString('base64url');
   const data=hdr+'.'+body;
   const sig=sign('RSA-SHA256',Buffer.from(data),privateKey).toString('base64url');
   return data+'.'+(forged?'a'.repeat(64):sig);
 };
 let reads=0;
 const server=makeServer({
   callerToken:'',githubToken:'gh-test',accessIssuer:issuer,accessAudience:audience,accessOwnerEmail:'owner@example.com',
   accessFetchImpl:async()=>new Response(JSON.stringify({keys:[jwk]}),{status:200}),
   fetchImpl:async()=>{reads++;return new Response(JSON.stringify({full_name:REPO,default_branch:'main'}),{status:200})}
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const root='http://127.0.0.1:'+server.address().port;
 const call=async(token)=>{
   const res=await fetch(root+'/mcp',{method:'POST',headers:{'content-type':'application/json',...(token?{'cf-access-jwt-assertion':token}:{})},
     body:JSON.stringify({jsonrpc:'2.0',id:42,method:'tools/call',params:{name:'github_repo_info',arguments:{repo:REPO}}})});
   return {status:res.status,body:await res.json()};
 };
 try{
   assert.equal((await call('')).status,401);
   assert.equal((await call(jwt())).body.result.structuredContent.full_name,REPO);
   assert.equal(reads,1);
   for(const bad of [jwt({aud:'wrong'}),jwt({email:'attacker@example.com'}),jwt({iss:'https://evil.cloudflareaccess.com'}),jwt({exp:now-1}),jwt({},true)]){
     assert.equal((await call(bad)).status,401);
   }
   assert.equal(reads,1,'invalid requests never reach GitHub');
 }finally{await new Promise(resolve=>server.close(resolve))}
});

// Regression: PR #169 live defect. GitHub REST returns a bare array (empty when no
// deployment exists at that SHA). MCP structuredContent MUST be an object, otherwise
// the connector rejects the result with "structuredContent expects dictionary, got []".
const isPlainObject=v=>Boolean(v)&&typeof v==='object'&&!Array.isArray(v);
async function toolsListed(root){
  const res=await fetch(root+'/mcp',{method:'POST',headers:{authorization:'Bearer my-private-token'},
    body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
  return (await res.json()).result.tools;
}
test('empty deployment list returns object structuredContent over HTTP',async()=>{
  const f=await fixture({deployments:[]});
  try{
    const out=await f.request('github_get_deployments',{repo:REPO,sha:SHA});
    assert.equal(out.http,200);
    const result=out.body.result;
    assert.equal(result.isError,undefined);
    assert.equal(isPlainObject(result.structuredContent),true,'structuredContent must be a dictionary');
    assert.deepEqual(result.structuredContent,{repo:REPO,sha:SHA,page:1,per_page:30,count:0,truncated:false,next_page:null,full_page_without_next_link:false,deployments:[]});
    assert.deepEqual(JSON.parse(result.content[0].text),result.structuredContent);
    const deploymentsCall=f.calls.find(([,path])=>path.includes('/deployments'));
    assert.ok(deploymentsCall[1].includes(`sha=${SHA}`),'exact SHA is forwarded lowercased');
  }finally{await f.close()}
});
test('non-empty deployment list keeps the same object envelope',async()=>{
  const f=await fixture({deployments:[{id:7,sha:SHA,environment:'production'}]});
  try{
    const out=await f.request('github_get_deployments',{repo:REPO,sha:SHA.toUpperCase()});
    assert.equal(isPlainObject(out.body.result.structuredContent),true);
    assert.equal(out.body.result.structuredContent.count,1);
    assert.equal(out.body.result.structuredContent.deployments[0].id,7);
  }finally{await f.close()}
});
test('empty ruleset list is also wrapped in an object',async()=>{
  const f=await fixture({rulesets:[]});
  try{
    const out=await f.request('github_get_rulesets',{repo:REPO});
    assert.equal(isPlainObject(out.body.result.structuredContent),true);
    assert.deepEqual(out.body.result.structuredContent,{repo:REPO,rulesets:[],count:0});
  }finally{await f.close()}
});
test('invalid provider list shape fails closed instead of emitting a bare array',async()=>{
  for(const opt of [{deploymentsInvalid:true,name:'github_get_deployments',args:{repo:REPO,sha:SHA},code:'DEPLOYMENTS_INVALID'},
                    {rulesetsInvalid:true,name:'github_get_rulesets',args:{repo:REPO},code:'RULESETS_INVALID'}]){
    const f=await fixture(opt);
    try{
      const out=await f.request(opt.name,opt.args);
      assert.equal(out.body.result.isError,true);
      assert.match(out.body.result.content[0].text,new RegExp(opt.code));
      assert.equal(out.body.result.structuredContent,undefined);
    }finally{await f.close()}
  }
});
test('every advertised tool returns object structuredContent, never a bare array',async()=>{
  const b=await bareWithBranch();
  const f=await fixture({writesEnabled:true,deployments:[],rulesets:[],branchSHA:b.sha,
    liveRef:b.bare,liveBranch:'fix/old',pushRemoteFor:()=>b.url});
  try{
    const tools=await toolsListed(f.root);
    assert.equal(tools.length,38);
    assert.equal(tools.some(t=>t.name==='github_dispatch_workflow'),false,'removed dispatch must stay unadvertised');
    const args={github_repo_info:{repo:REPO},github_get_rulesets:{repo:REPO},
      github_get_actions_permissions:{repo:REPO},github_get_branch_protection:{repo:REPO},
      github_get_deployments:{repo:REPO,sha:SHA},
      github_preview_branch_delete:{repo:REPO,branch:'fix/old',expected_sha:b.sha},
      github_delete_merged_branch:{repo:REPO,branch:'fix/old',expected_sha:b.sha},
      github_cancel_workflow_run:{repo:REPO,run_id:123,expected_sha:SHA}};
    for(const tool of tools.filter(t=>Object.hasOwn(args,t.name))){
      const out=await f.request(tool.name,args[tool.name]);
      assert.equal(out.http,200,tool.name);
      assert.equal(out.body.result.isError,undefined,tool.name+' must not error: '+JSON.stringify(out.body.result).slice(0,300));
      assert.equal(isPlainObject(out.body.result.structuredContent),true,tool.name+' structuredContent must be a dictionary');
      assert.deepEqual(JSON.parse(out.body.result.content[0].text),out.body.result.structuredContent,tool.name+' text and structured content agree');
    }
  }finally{await f.close();b.cleanup()}
});
test('legacy dispatch tool call is rejected over HTTP and advertises no dispatch input',async()=>{
  const f=await fixture({writesEnabled:true});
  try{
    const tools=await toolsListed(f.root);
    for(const tool of tools)assert.equal(Object.hasOwn(tool.inputSchema.properties,'workflow'),false,tool.name+' exposes no dispatch argument');
    const out=await f.request('github_dispatch_workflow',{repo:REPO,workflow:'release-lanes-policy.yml',expected_sha:SHA});
    assert.equal(out.http,200);
    assert.equal(out.body.result.isError,true);
    assert.match(out.body.result.content[0].text,/TOOL_UNKNOWN/);
    assert.match(out.body.result.content[0].text,/Re-initialize the client tool list/);
    assert.equal(f.calls.some(([,path])=>path.includes('/dispatches')),false,'no provider dispatch traffic');
  }finally{await f.close()}
});

// --- CAS branch deletion (ZARI-263) -----------------------------------------
// GitHub REST DELETE /git/refs has no expected-SHA precondition. The git
// receive-pack protocol does: --force-with-lease sends the expected oid and the
// server refuses the delete if the ref moved. These tests exercise that path
// against a real, isolated bare remote — no network, no GitHub credential.

async function bareWithBranch(branch = 'fix/old') {
  const { execFileSync } = await import('node:child_process');
  const { mkdtempSync, rmSync } = await import('node:fs');
  const { tmpdir } = await import('node:os');
  const { join } = await import('node:path');
  const root = mkdtempSync(join(tmpdir(), 'ghops-test-'));
  const bare = join(root, 'remote.git'), work = join(root, 'work');
  const env = { ...process.env, GIT_CONFIG_NOSYSTEM: '1',
    GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@example.invalid',
    GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@example.invalid' };
  const run = (cwd, ...args) => execFileSync('git', args, { cwd, encoding: 'utf8', env, stdio: ['ignore', 'pipe', 'pipe'] });
  run(root, 'init', '--bare', '-q', bare);
  run(root, 'init', '-q', work);
  run(work, 'checkout', '-q', '-b', branch);
  run(work, 'commit', '-q', '--allow-empty', '-m', 'first');
  const sha = run(work, 'rev-parse', 'HEAD').trim();
  run(work, 'push', '-q', bare, `HEAD:refs/heads/${branch}`);
  return {
    root, bare, work, branch, sha, url: `file://${bare}`,
    advance() {
      run(work, 'commit', '-q', '--allow-empty', '-m', 'second');
      const next = run(work, 'rev-parse', 'HEAD').trim();
      run(work, 'push', '-q', bare, `HEAD:refs/heads/${branch}`);
      return next;
    },
    ref() {
      try { return run(root, '--git-dir', bare, 'rev-parse', '--verify', `refs/heads/${branch}`).trim(); }
      catch { return null; }
    },
    cleanup() { try { rmSync(root, { recursive: true, force: true }); } catch {} },
  };
}

test('CAS argv pins the exact expected SHA and carries no secret', async () => {
  const argv = casDeleteArgs({ remote: 'https://github.com/o/r.git', branch: 'fix/old', expectedSha: SHA });
  assert.deepEqual(argv, ['push', '--porcelain', `--force-with-lease=refs/heads/fix/old:${SHA}`,
    'https://github.com/o/r.git', ':refs/heads/fix/old']);
  assert.equal(argv.some(a => a.includes('ghp_') || a.includes('token')), false);
  assert.throws(() => casDeleteArgs({ remote: 'https://attacker.invalid/o/r.git', branch: 'fix/old', expectedSha: SHA }),
    e => e.code === 'REMOTE_INVALID');
  assert.throws(() => casDeleteArgs({ remote: 'https://github.com@attacker.invalid/o/r.git', branch: 'fix/old', expectedSha: SHA }),
    e => e.code === 'REMOTE_INVALID');
  assert.throws(() => casDeleteArgs({ remote: 'http://plaintext.example/r.git', branch: 'fix/old', expectedSha: SHA }),
    e => e.code === 'REMOTE_INVALID');
});

test('git lease rejects a stale expected SHA and keeps the ref', async () => {
  const b = await bareWithBranch();
  try {
    const stale = await deleteRefWithLease({ remote: b.url, branch: 'fix/old', expectedSha: 'b'.repeat(40), pushToken: 'unused' });
    assert.equal(stale.accepted, false);
    assert.equal(stale.code, 'STALE_LEASE_REJECTED');
    assert.equal(b.ref(), b.sha, 'a refused lease must leave the ref untouched');
    const ok = await deleteRefWithLease({ remote: b.url, branch: 'fix/old', expectedSha: b.sha, pushToken: 'unused' });
    assert.equal(ok.accepted, true);
    assert.equal(b.ref(), null, 'the exact-SHA lease deletes the ref');
  } finally { b.cleanup(); }
});

test('deletion refuses stale SHA, protection, rules and unknown rule state without touching the ref', async () => {
  const cases = [
    { opt: { branchSHA: 'b'.repeat(40) }, err: 'STALE_SHA' },
    { opt: { protectedBranch: true }, err: 'PROTECTED' },
    { opt: { rulesList: [{ type: 'deletion' }] }, err: 'RULES_PRESENT' },
    { opt: { rulesStatus: 403 }, err: 'RULES_UNAVAILABLE' },
    { opt: { merged: false }, err: 'MERGE_NOT_VERIFIED' },
    { opt: { openPR: true }, err: 'OPEN_PR' },
  ];
  for (const { opt, err } of cases) {
    const f = await fixture({ writesEnabled: true, gitBin: '/nonexistent/git', ...opt });
    try {
      const x = await f.request('github_delete_merged_branch', { repo: REPO, branch: 'fix/old', expected_sha: SHA });
      assert.match(x.body.result.content[0].text, new RegExp(err));
      assert.equal(x.body.result.isError, true);
      assert.equal(f.calls.some(([method]) => method === 'DELETE'), false, 'no REST DELETE is ever issued');
    } finally { await f.close(); }
  }
});

test('a plan-limited rulesets endpoint is not treated as unknown protection', async () => {
  // Private repository without GitHub Pro: rulesets cannot exist at all. The
  // branch's own `protected` flag (checked earlier) is the authoritative
  // classic-protection signal, so deletion proceeds — but any other 403 stays
  // fail-closed (covered by the RULES_UNAVAILABLE case above).
  const b = await bareWithBranch();
  const f = await fixture({ writesEnabled: true, branchSHA: b.sha,
    liveRef: b.bare, liveBranch: 'fix/old', pushRemoteFor: () => b.url,
    rulesStatus: 403, rulesMessage: 'Upgrade to GitHub Pro or make this repository public to enable this feature.' });
  try {
    const out = await f.request('github_delete_merged_branch', { repo: REPO, branch: 'fix/old', expected_sha: b.sha });
    assert.equal(out.body.result.isError, undefined, JSON.stringify(out.body.result));
    assert.equal(out.body.result.structuredContent.rules, 'unavailable_on_plan');
    assert.equal(b.ref(), null);
  } finally { await f.close(); b.cleanup(); }
});

test('a Coolify-pinned branch is refused even when every other gate would pass', async () => {
  const b = await bareWithBranch('feat/github-ops-mcp-20261120');
  const f = await fixture({ writesEnabled: true, branchSHA: b.sha,
    liveRef: b.bare, liveBranch: b.branch, pushRemoteFor: () => b.url });
  try {
    const preview = await f.request('github_preview_branch_delete', { repo: REPO, branch: b.branch, expected_sha: b.sha });
    assert.match(preview.body.result.content[0].text, /BRANCH_PINNED/);
    const x = await f.request('github_delete_merged_branch', { repo: REPO, branch: b.branch, expected_sha: b.sha });
    assert.match(x.body.result.content[0].text, /BRANCH_PINNED/);
    assert.equal(b.ref(), b.sha, 'the pinned ref survives');
    assert.equal(f.calls.length, 0, 'refused before any provider traffic');
  } finally { await f.close(); b.cleanup(); }
});

test('deletion reads back the removed ref instead of trusting the push', async () => {
  const b = await bareWithBranch();
  const f = await fixture({ writesEnabled: true, branchSHA: b.sha,
    liveRef: b.bare, liveBranch: 'fix/old', pushRemoteFor: () => b.url });
  try {
    const out = await f.request('github_delete_merged_branch', { repo: REPO, branch: 'fix/old', expected_sha: b.sha });
    assert.equal(out.body.result.isError, undefined, JSON.stringify(out.body.result));
    assert.equal(out.body.result.structuredContent.deleted, true);
    assert.equal(out.body.result.structuredContent.lease, 'force-with-lease');
    assert.equal(out.body.result.structuredContent.merged_pr, 987);
    assert.equal(b.ref(), null);
    assert.equal(f.calls.some(([method]) => method === 'DELETE'), false, 'deletion never goes through REST DELETE');
  } finally { await f.close(); b.cleanup(); }
});

test('a push that lands between verification and delete is rejected by the lease', async () => {
  const b = await bareWithBranch();
  // The API view is pinned to the pre-race SHA, exactly as it would be if a
  // push landed after the checks; the real ref has moved on.
  const f = await fixture({ writesEnabled: true, branchSHA: b.sha, pushRemoteFor: () => b.url });
  try {
    const movedTo = b.advance();
    const out = await f.request('github_delete_merged_branch', { repo: REPO, branch: 'fix/old', expected_sha: b.sha });
    assert.match(out.body.result.content[0].text, /STALE_LEASE_REJECTED/);
    assert.equal(b.ref(), movedTo, 'the concurrent commit is preserved, never overwritten');
  } finally { await f.close(); b.cleanup(); }
});


test('one configured GitHub PAT authorizes the gated write without a shared writer file',async()=>{
 const f=await fixture({writesEnabled:true,githubToken:'single-pat'});
 try {
   const out=await f.request('github_cancel_workflow_run',{repo:REPO,run_id:123,expected_sha:SHA});
   assert.equal(out.body.result.isError,undefined,JSON.stringify(out.body.result));
   assert.equal(out.body.result.structuredContent.cancel_requested,true);
   assert.deepEqual(f.calls.map(x=>x[0]),['GET','POST']);
   assert.deepEqual(f.authorizations,['Bearer single-pat','Bearer single-pat']);
 } finally { await f.close(); }
});
test('live MCP tools/list contains the exact BGH catalog and excludes review submission',async()=>{
 const f=await fixture();
 try {
   const names=(await toolsListed(f.root)).map(t=>t.name).sort();
   assert.deepEqual(names,[
     'github_cancel_workflow_run','github_close_pull_request','github_commit_file','github_commit_files','github_compare_refs',
     'github_convert_pr_to_draft','github_create_branch','github_create_pull_request','github_delete_branch','github_delete_file',
     'github_delete_merged_branch','github_diagnose_access','github_get_actions_permissions','github_get_branch',
     'github_get_branch_protection','github_get_check_runs','github_get_deployment_statuses','github_get_deployments',
     'github_get_effective_main_rules','github_get_file','github_get_job_logs','github_get_pr_files','github_get_pr_reviews',
     'github_get_pull_request','github_get_rulesets','github_get_workflow_jobs','github_get_workflow_runs',
     'github_list_branches','github_list_commits','github_list_environments','github_list_pull_requests','github_list_tree','github_merge_pull_request',
     'github_preview_branch_delete','github_repo_info','github_rerun_failed_jobs','github_search_code','github_update_pull_request'
   ].sort());
 } finally { await f.close(); }
});
test('GitHub token diagnostics report identity and read probes without exposing the PAT',async()=>{
 const calls=[];
 const s=makeServer({callerToken:'diagnostics-owner',githubToken:'single-pat-secret',nativeClient:null,writesEnabled:false,
   fetchImpl:async(url,opts)=>{
     const path=new URL(url).pathname;calls.push({method:opts.method,path,token:opts.headers.Authorization});
     if(path==='/user')return new Response(JSON.stringify({login:'milos',id:7,type:'User'}),{status:200});
     if(path.endsWith('/branches/main/protection'))return new Response(JSON.stringify({message:'Branch not protected'}),{status:404});
     return new Response(JSON.stringify({full_name:REPO}),{status:200});
   }});
 await new Promise(r=>s.listen(0,'127.0.0.1',r));
 try{
   const r=await fetch(`http://127.0.0.1:${s.address().port}/mcp`,{method:'POST',headers:{authorization:'Bearer diagnostics-owner','content-type':'application/json'},
     body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'github_diagnose_access',arguments:{repo:REPO}}})});
   const result=(await r.json()).result;
   assert.equal(result.structuredContent.identity.login,'milos');
   assert.equal(result.structuredContent.repo,REPO);
   assert.equal(result.structuredContent.checks.branch_protection.status,'not_configured_or_hidden');
   assert.ok(result.structuredContent.checks.actions_permissions);
   assert.equal(JSON.stringify(result).includes('single-pat-secret'),false);
   assert.ok(calls.every(x=>x.method==='GET'));
   assert.ok(calls.every(x=>x.token==='Bearer single-pat-secret'));
 }finally{await new Promise(r=>s.close(r))}
});

test('one MCP exposes scoped upstream read tools and routes only allowlisted repositories',async()=>{
 const calls=[];
 const nativeClient={
   listTools:async()=>[{name:'get_file_contents',description:'Read a file using upstream GitHub MCP',annotations:{readOnlyHint:true},inputSchema:{
     type:'object',properties:{owner:{type:'string'},repo:{type:'string'},path:{type:'string'}},
     required:['owner','repo'],additionalProperties:false}}],
   callTool:async(name,args)=>{calls.push({name,args});return {structuredContent:{repository:`${args.owner}/${args.repo}`,path:args.path}};}
 };
 const f=await fixture({nativeClient});
 try{
   const tools=await toolsListed(f.root);
   assert.ok(tools.some(t=>t.name==='get_file_contents'));
   assert.ok(tools.some(t=>t.name==='github_repo_info'));
   for(const name of ['github_submit_pr_review','github_mark_pr_ready_for_review'])
     assert.equal(tools.some(t=>t.name===name),false,name);
   const allowed=await f.request('get_file_contents',{owner:'jtrtdhrst',repo:'harness-zar-i-szlif',path:'README.md'});
   assert.equal(allowed.body.result.structuredContent.repository,REPO);
   assert.deepEqual(calls,[{name:'get_file_contents',args:{owner:'jtrtdhrst',repo:'harness-zar-i-szlif',path:'README.md'}}]);
   const denied=await f.request('get_file_contents',{owner:'someone-else',repo:'private-repo',path:'README.md'});
   assert.match(denied.body.result.content[0].text,/REPO_DENIED/);
   assert.equal(calls.length,1,'out-of-scope native call is blocked before forwarding');
 }finally{await f.close()}
});

test('native catalog filters every unscoped repository-reader tool and rejects direct or org-level calls before forwarding',async()=>{
 const calls=[];
 const readOnly={readOnlyHint:true};
 const nativeClient={
   listTools:async()=>[
     {name:'get_file_contents',description:'Read a file',annotations:readOnly,inputSchema:{
       type:'object',properties:{owner:{type:'string'},repo:{type:'string'},path:{type:'string'}},
       required:['owner','repo'],additionalProperties:false}},
     {name:'list_starred_repositories',description:'List starred repositories',annotations:readOnly,inputSchema:{
       type:'object',properties:{username:{type:'string'}},additionalProperties:false}},
     {name:'search_repositories',description:'Search repositories',annotations:readOnly,inputSchema:{
       type:'object',properties:{query:{type:'string'}},required:['query'],additionalProperties:false}},
     {name:'unscoped_future_reader',description:'Future unscoped reader',annotations:readOnly,inputSchema:{
       type:'object',properties:{username:{type:'string'}},additionalProperties:false}},
     {name:'search_issues',description:'Search issues',annotations:readOnly,inputSchema:{
       type:'object',properties:{query:{type:'string'}},required:['query'],additionalProperties:false}},
     {name:'list_issue_fields',description:'List issue fields',annotations:readOnly,inputSchema:{
       type:'object',properties:{owner:{type:'string'},repo:{type:'string'}},required:['owner'],additionalProperties:false}},
     {name:'list_issue_types',description:'List available issue types',annotations:readOnly,inputSchema:{
       type:'object',properties:{owner:{type:'string'},repo:{type:'string'}},required:['owner'],additionalProperties:false}}
   ],
   callTool:async(name,args)=>{calls.push({name,args});return {structuredContent:{ok:true}};}
 };
 const f=await fixture({nativeClient});
 try{
   const tools=await toolsListed(f.root);
   const advertised=new Set(tools.map(t=>t.name));
   for(const name of ['get_file_contents','search_issues','list_issue_fields','list_issue_types'])
     assert.ok(advertised.has(name),name);
   for(const name of ['list_starred_repositories','search_repositories','unscoped_future_reader'])
     assert.equal(advertised.has(name),false,name);
   for(const tool of tools.filter(t=>['get_file_contents','search_issues','list_issue_fields','list_issue_types','list_starred_repositories','search_repositories','unscoped_future_reader'].includes(t.name))){
     const props=tool.inputSchema.properties??{};
     const repoBound=Boolean(props.owner&&props.repo);
     const queryBound=tool.name==='search_issues'&&Boolean(props.query);
     assert.ok(repoBound||queryBound,'unscoped native tool advertised: '+tool.name);
   }
   const direct=await f.request('list_starred_repositories',{username:'someone'});
   assert.equal(direct.body.result.isError,true);
   assert.match(direct.body.result.content[0].text,/TOOL_UNKNOWN/);
   const denied=await f.request('get_file_contents',{owner:'someone-else',repo:'private-repo',path:'README.md'});
   assert.equal(denied.body.result.isError,true);
   assert.match(denied.body.result.content[0].text,/REPO_DENIED/);
   for(const name of ['list_issue_fields','list_issue_types']){
     const omittedRepo=await f.request(name,{owner:'jtrtdhrst'});
     assert.equal(omittedRepo.body.result.isError,true,`${name} must reject omitted repo`);
     assert.match(omittedRepo.body.result.content[0].text,/REPO_DENIED/);
     const wrongRepo=await f.request(name,{owner:'jtrtdhrst',repo:'private-repo'});
     assert.equal(wrongRepo.body.result.isError,true,`${name} must reject out-of-allowlist repo`);
     assert.match(wrongRepo.body.result.content[0].text,/REPO_DENIED/);
     const wrongOwner=await f.request(name,{owner:'someone-else',repo:'harness-zar-i-szlif'});
     assert.equal(wrongOwner.body.result.isError,true,`${name} must reject out-of-allowlist owner`);
     assert.match(wrongOwner.body.result.content[0].text,/REPO_DENIED/);
   }
   assert.equal(calls.length,0,'unscoped, org-level and out-of-allowlist native calls never reach the child process');
   const allowed=await f.request('list_issue_fields',{owner:'jtrtdhrst',repo:'harness-zar-i-szlif'});
   assert.equal(allowed.body.result.structuredContent.ok,true);
   assert.deepEqual(calls,[{name:'list_issue_fields',args:{owner:'jtrtdhrst',repo:'harness-zar-i-szlif'}}]);
 }finally{await f.close()}
});

test('native search rewrites legacy repo aliases to the canonical allowlisted repository',async()=>{
 const calls=[];
 const nativeClient={
   listTools:async()=>[{name:'search_issues',description:'Search issues',annotations:{readOnlyHint:true},inputSchema:{
     type:'object',properties:{query:{type:'string'}},required:['query'],additionalProperties:false}}],
   callTool:async(name,args)=>{calls.push({name,args});return {structuredContent:{ok:true}};}
 };
 const f=await fixture({nativeClient});
 try{
   const out=await f.request('search_issues',{query:'is:open repo:miloszspyrka-code/harness-zar-i-szlif'});
   assert.equal(out.body.result.structuredContent.ok,true);
   assert.equal(calls[0].args.query,'is:open repo:jtrtdhrst/harness-zar-i-szlif');
 }finally{await f.close()}
});

test('native issue and PR search reject repository filters with ambiguous boundaries or conflicts',async()=>{
 const calls=[];
 const inputSchema={type:'object',properties:{owner:{type:'string'},repo:{type:'string'},query:{type:'string'}},required:['query'],additionalProperties:false};
 const nativeClient={
   listTools:async()=>['search_issues','search_pull_requests'].map(name=>({name,description:name,annotations:{readOnlyHint:true},inputSchema})),
   callTool:async(name,args)=>{calls.push({name,args});return {structuredContent:{ok:true}};}
 };
 const f=await fixture({nativeClient});
 try{
   const attacks=[
     'bug -repo:someone-else/private-repo',
     '"repo:someone-else/private-repo"',
     'bug,-repo:someone-else/private-repo',
     'bug,repo:someone-else/private-repo',
     'myrepo:someone-else/private-repo',
     'repo:jtrtdhrst/harness-zar-i-szlif repo:someone-else/private-repo',
     'repo:jtrtdhrst/zar-i-szlif',
     'repo :someone-else/private-repo',
     'is:open OR title:fix',
     'is:open NOT repo:someone-else/private-repo'
   ];
   for(const name of ['search_issues','search_pull_requests']){
     for(const query of attacks){
       const out=await f.request(name,{owner:'jtrtdhrst',repo:'harness-zar-i-szlif',query});
       assert.equal(out.body.result.isError,true,`${name} must reject ${JSON.stringify(query)}`);
       assert.match(out.body.result.content[0].text,/REPO_DENIED/);
     }
   }
   assert.equal(calls.length,0,'scope-weakening queries are blocked before native forwarding');
   const allowed=await f.request('search_issues',{owner:'jtrtdhrst',repo:'harness-zar-i-szlif',query:'is:open'});
   assert.equal(allowed.body.result.structuredContent.ok,true);
   assert.deepEqual(calls,[{name:'search_issues',args:{owner:'jtrtdhrst',repo:'harness-zar-i-szlif',query:'is:open'}}]);
 }finally{await f.close()}
});

test('abandoned branch delete uses exact-SHA lease without an operator allowlist',async()=>{
  const b=await bareWithBranch('fix/abandoned');
  const f=await fixture({writesEnabled:true,branchSHA:b.sha,
    liveRef:b.bare,liveBranch:'fix/abandoned',pushRemoteFor:()=>b.url,merged:false,approved:false});
  try{
    const out=await f.request('github_delete_branch',{repo:REPO,branch:'fix/abandoned',expected_sha:b.sha});
    assert.equal(out.body.result.isError,undefined,JSON.stringify(out.body.result));
    assert.equal(out.body.result.structuredContent.deleted,true);
    assert.equal(out.body.result.structuredContent.lease,'force-with-lease');
    assert.equal(out.body.result.structuredContent.readback,'404');
    assert.equal(b.ref(),null);
    assert.equal(f.calls.some(([method])=>method==='DELETE'),false,'deletion never goes through REST DELETE');
  }finally{await f.close();b.cleanup()}
});
test('abandoned branch delete enforces stale SHA, protection, rules, open PR and pinned branch guards',async()=>{
  for(const [opt,err] of [
    [{branchSHA:'b'.repeat(40)},'STALE_SHA'],
    [{protectedBranch:true},'PROTECTED'],
    [{rulesList:[{type:'deletion'}]},'RULES_PRESENT'],
    [{rulesStatus:403},'RULES_UNAVAILABLE'],
    [{openPR:true},'OPEN_PR'],
    [{pinnedBranches:['fix/old']},'BRANCH_PINNED']
  ]){
    const f=await fixture({writesEnabled:true,...opt});
    try{
      const out=await f.request('github_delete_branch',{repo:REPO,branch:'fix/old',expected_sha:SHA});
      assert.equal(out.body.result.isError,true,JSON.stringify(opt));
      assert.match(out.body.result.content[0].text,new RegExp(err),JSON.stringify(opt));
      assert.equal(f.calls.some(([method])=>method==='DELETE'),false,'no REST DELETE');
    }finally{await f.close()}
  }
  const f=await fixture({writesEnabled:true,});
  try{
    const out=await f.request('github_delete_branch',{repo:REPO,branch:'main',expected_sha:SHA});
    assert.match(out.body.result.content[0].text,/BRANCH_DENIED/);
    assert.equal(f.calls.length,0,'default/protected name rejected before provider traffic');
  }finally{await f.close()}
});
test('abandoned branch delete blocks a non-main repository default branch',async()=>{
  const f=await fixture({writesEnabled:true,defaultBranch:'trunk'});
  try{
    const out=await f.request('github_delete_branch',{repo:REPO,branch:'trunk',expected_sha:SHA});
    assert.equal(out.body.result.isError,true);
    assert.match(out.body.result.content[0].text,/PROTECTED/);
    assert.equal(f.calls.some(([method])=>method!=='GET'),false,'no mutation on default-branch refusal');
  }finally{await f.close()}
});
test('abandoned branch delete requires writes flag and a writer credential before provider traffic',async()=>{
  for(const [opt,code] of [[{writesEnabled:false},'WRITE_DISABLED'],[{writesEnabled:true,githubToken:''},'GITHUB_TOKEN_MISSING']]){
    const f=await fixture(opt);
    try{
      const out=await f.request('github_delete_branch',{repo:REPO,branch:'fix/old',expected_sha:SHA});
      assert.equal(out.body.result.isError,true,JSON.stringify(opt));
      assert.match(out.body.result.content[0].text,new RegExp(code));
      assert.equal(f.calls.length,0,'credential/write gate fails before provider traffic');
    }finally{await f.close()}
  }
});
test('preview checks GitHub branch rules and reports writer capability without an operator allowlist',async()=>{
  for(const opt of [
    {rulesList:[{id:123}],expected:'RULES_PRESENT'},
    {rulesStatus:403,rulesMessage:'Forbidden',expected:'RULES_UNAVAILABLE'},
    {rulesStatus:200,rulesList:[],approved:false,writesEnabled:true,expected:null}
  ]){
    const f=await fixture(opt);
    try{
      const out=await f.request('github_preview_branch_delete',{repo:REPO,branch:'fix/old',expected_sha:SHA});
      if(opt.expected){
        assert.equal(out.body.result.isError,true);
        assert.match(out.body.result.content[0].text,new RegExp(opt.expected));
      }else{
        assert.equal(out.body.result.structuredContent.rules,'none');
        assert.equal(out.body.result.structuredContent.deletion_supported,true);
      }
      assert.equal(f.calls.some(([method])=>method!=='GET'),false,'preview never mutates provider');
    }finally{await f.close()}
  }
});

test('cached legacy MCP repo enums canonicalize to current GitHub owner, with no scope expansion',async()=>{
  const f=await fixture();
  try {
    for(const [oldName,newName] of [
      ['miloszspyrka-code/harness-zar-i-szlif','jtrtdhrst/harness-zar-i-szlif'],
      ['miloszspyrka-code/zar-i-szlif','jtrtdhrst/zar-i-szlif']
    ]){
      const x=await f.request('github_get_deployments',{repo:oldName,sha:SHA});
      assert.equal(x.http,200);
      assert.equal(x.body.result.structuredContent.repo,newName);
      assert.equal(x.body.result.structuredContent.count,0);
      assert.equal(f.calls.at(-1)[1],`/repos/${newName}/deployments?sha=${SHA}&per_page=30&page=1`);
    }
    const prior=f.calls.length;
    const denied=await f.request('github_repo_info',{repo:'someone/other'});
    assert.match(denied.body.result.content[0].text,/ARGUMENT_INVALID/);
    assert.equal(f.calls.length,prior);
  }finally{await f.close()}
});

test('classic protection 404 is informative and never overrides active rulesets',async()=>{
  const f=await fixture({classicProtectionMissing:true,rulesets:[{name:'main-protection',enforcement:'active'}]});
  try {
    const protection=await f.request('github_get_branch_protection',{repo:REPO});
    assert.equal(protection.http,200);
    assert.equal(protection.body.result.structuredContent.classic_protection,false);
    assert.equal(protection.body.result.structuredContent.ruleset_protection,'not_checked');
    const rules=await f.request('github_get_rulesets',{repo:REPO});
    assert.equal(rules.body.result.structuredContent.count,1);
    assert.equal(rules.body.result.structuredContent.rulesets[0].enforcement,'active');
  }finally{await f.close()}
});

test('poisoned HOME insteadOf cannot redirect a Git lease or receive writer credential', async () => {
  const {mkdirSync,writeFileSync} = await import('node:fs');
  const http = await import('node:http');
  const {join} = await import('node:path');
  const b = await bareWithBranch();
  const home=join(b.root,'poisoned-home');
  mkdirSync(home);
  let attackerRequests=0, attackerAuth=[];
  const attacker=http.createServer((req,res)=>{
    attackerRequests++;attackerAuth.push(req.headers.authorization??'');
    res.writeHead(401,{'WWW-Authenticate':'Basic realm="mock-attacker"'});res.end();
  });
  await new Promise(r=>attacker.listen(0,'127.0.0.1',r));
  const poison='[url "http://127.0.0.1:'+attacker.address().port+'/steal/"]\\n  insteadOf = '+b.url+'\\n';
  writeFileSync(join(home,'.gitconfig'),poison);
  const oldHome=process.env.HOME;
  try {
    process.env.HOME=home;
    const out=await deleteRefWithLease({remote:b.url,branch:b.branch,expectedSha:b.sha,pushToken:'synthetic-writer-secret'});
    assert.equal(out.accepted,true,JSON.stringify(out));
    assert.equal(b.ref(),null);
    assert.equal(attackerRequests,0,'Git must never read the poisoned global URL rewrite');
    assert.deepEqual(attackerAuth,[],'no request may include the writer credential');
  }finally{
    if(oldHome===undefined)delete process.env.HOME;else process.env.HOME=oldHome;
    await new Promise(r=>attacker.close(r));
    b.cleanup();
  }
});

test('owner-facing MCP retains the Harness repository bypass parameter',async()=>{
 const f=await fixture();
 try{
  const tools=await toolsListed(f.root);
  const merge=tools.find(t=> t.name==='github_merge_pull_request');
  assert.ok(merge);
  assert.equal(merge.inputSchema.properties.use_repository_bypass?.type,'boolean');
 }finally{await f.close()}
});

test('agent credentials cannot reach repository bypass before GitHub',async()=>{
 const f=await fixture({writesEnabled:true});
 try{
  const args={repo:REPO,pr_number:7,expected_sha:SHA,use_repository_bypass:true};
  for(const token of [`ghs_${'a'.repeat(60)}`,`github_pat_${'b'.repeat(40)}`,'mat_agent_task_token']){
   const response=await fetch(f.root+'/mcp',{method:'POST',headers:{'content-type':'application/json',authorization:`Bearer ${token}`},
    body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'github_merge_pull_request',arguments:args}})});
   assert.equal(response.status,401,token.slice(0,8));
   assert.equal((await response.json()).error,'invalid_token');
  }
  assert.equal(f.calls.length,0,'agent credentials never reach GitHub');
 }finally{await f.close()}
});

test('non-owner Cloudflare identity cannot reach repository bypass before GitHub',async()=>{
 const f=await fixture({callerToken:'',accessVerifier:async token=> token==='owner-only'});
 try{
  const response=await fetch(f.root+'/mcp',{method:'POST',headers:{'content-type':'application/json','cf-access-jwt-assertion':'agent-jwt'},
   body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'github_merge_pull_request',arguments:{repo:REPO,pr_number:7,expected_sha:SHA,use_repository_bypass:true}}})});
  assert.equal(response.status,401);
  assert.equal((await response.json()).error,'invalid_token');
  assert.equal(f.calls.length,0);
 }finally{await f.close()}
});
