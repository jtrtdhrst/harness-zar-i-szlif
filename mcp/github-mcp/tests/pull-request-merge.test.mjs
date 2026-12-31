import { test } from 'node:test';
import assert from 'node:assert/strict';
import { executeExtension } from '../extended-tools.mjs';
import { makeServer } from '../server.mjs';

const REPO='jtrtdhrst/harness-zar-i-szlif';
const ROOT='/repos/'+REPO;
const HEAD='a'.repeat(40),BASE='b'.repeat(40),MERGE='c'.repeat(40),OTHER='d'.repeat(40);

function fixture(options={}){
  const repo=options.repo??REPO,root='/repos/'+repo;
  const calls=[];
  let reads=0,merged=false;
  const rules=options.rules??(options.bypassTest?[
    {type:'pull_request',ruleset_id:42,ruleset_source_type:'Repository',ruleset_source:repo,
      parameters:{required_approving_review_count:1,require_last_push_approval:true,required_review_thread_resolution:true,allowed_merge_methods:['squash']}},
    {type:'required_status_checks',ruleset_id:42,ruleset_source_type:'Repository',ruleset_source:repo,
      parameters:{strict_required_status_checks_policy:true,required_status_checks:[{context:'CI',integration_id:15368}]}}
  ]:[
    {type:'pull_request',parameters:{required_approving_review_count:1,require_last_push_approval:true}},
    {type:'required_status_checks',parameters:{required_status_checks:[{context:'CI',integration_id:15368}]}}
  ]);
  const reviews=options.reviews??[{id:1,state:'APPROVED',commit_id:HEAD,user:{login:'reviewer'}}];
  const checks=options.checks??[{name:'CI',status:'completed',conclusion:'success',app:{id:15368}}];
  const statuses=options.statuses??[];
  const api=async(method,path)=>{
    calls.push({method,path});
    if(method==='GET'&&path===root+'/pulls/7'){
      reads++;
      return {number:7,state:merged?'closed':'open',draft:options.draft??false,merged,
        merge_commit_sha:merged?(options.badReadback?OTHER:MERGE):null,user:{login:'author'},
        head:{sha:options.head??HEAD,repo:{full_name:options.headRepo??repo}},
        base:{ref:options.baseRef??'main',sha:options.baseRace&&reads>1?OTHER:BASE,repo:{full_name:repo}}};
    }
    if(method==='GET'&&path===root+'/rules/branches/main')return rules;
    if(method==='GET'&&path===root+'/rulesets/42')return {id:42,source_type:'Repository',source:repo,enforcement:'active',current_user_can_bypass:options.bypassActor??'pull_requests_only'};
    if(method==='GET'&&path===root+'/branches/main/protection'){
      if(options.classic)return {};
      throw Object.assign(Error('Not found'),{code:'GITHUB_HTTP_404'});
    }
    if(method==='GET'&&path===root+'/compare/'+BASE+'...'+HEAD)
      return {status:options.comparison??'ahead',merge_base_commit:{sha:BASE}};
    if(method==='GET'&&path.startsWith(root+'/pulls/7/reviews?'))return reviews;
    if(method==='GET'&&path.startsWith(root+'/commits/'+HEAD+'/check-runs?'))
      return {total_count:checks.length,check_runs:checks};
    if(method==='GET'&&path.startsWith(root+'/commits/'+HEAD+'/status?'))
      return {total_count:statuses.length,statuses};
    throw Error('Unexpected request '+method+' '+path);
  };
  const writerGraphqlRequest=async(query,variables)=>{
    calls.push({method:'GRAPHQL',query,variables});
    if(query.includes('BghMergeThreads'))return {data:{repository:{nameWithOwner:repo,pullRequest:{headRefOid:HEAD,
      reviewThreads:{nodes:[{isResolved:!options.unresolved}],pageInfo:{hasNextPage:false,endCursor:null}}}}}};
    assert.deepEqual(variables,{owner:repo.split('/')[0],name:repo.split('/')[1],number:7});
    return {data:{repository:{nameWithOwner:repo,pullRequest:{
      headRefOid:HEAD,baseRefOid:BASE,isDraft:false,state:'OPEN',mergeable:'MERGEABLE',
      mergeStateStatus:'CLEAN',reviewDecision:'APPROVED',...options.graphql
    }}}};
  };
  const writerApi=async(method,path,body)=>{
    calls.push({method,path,body});
    assert.equal(method,'PUT');
    assert.equal(path,root+'/pulls/7/merge');
    assert.deepEqual(body,{sha:HEAD,merge_method:'squash'});
    merged=true;
    return options.unconfirmed?{merged:false}:{merged:true,sha:MERGE};
  };
  const deps={repo,root,api,writerApi,writerGraphqlRequest,
    assertSHA:s=>s,assertPRNumber:n=>n,
    ensureWrite:()=>{if(options.disabled)throw Object.assign(Error('Disabled'),{code:'WRITE_DISABLED'});}};
  return {calls,run:(bypass=false)=>executeExtension('github_merge_pull_request',{pr_number:7,expected_sha:HEAD,use_repository_bypass:bypass},deps)};
}

test('squashes only an exact, eligible head and verifies the merged result',async()=>{
  const f=fixture();
  assert.deepEqual(await f.run(),{merged:true,repo:REPO,number:7,head_sha:HEAD,merge_sha:MERGE,merge_method:'squash',repository_bypass_used:false});
  assert.equal(f.calls.filter(c=>c.method==='PUT').length,1);
  assert.equal(f.calls.at(-1).path,ROOT+'/pulls/7');
});

test('rejects unsafe or unverified PRs before any merge request',async()=>{
  const cases=[
    [{disabled:true},'WRITE_DISABLED'],
    [{draft:true},'PR_NOT_ELIGIBLE'],
    [{head:OTHER},'PR_NOT_ELIGIBLE'],
    [{headRepo:'someone/else'},'PR_NOT_ELIGIBLE'],
    [{baseRef:'release'},'PR_NOT_ELIGIBLE'],
    [{rules:[]},'RULES_UNVERIFIED'],
    [{reviews:[]},'REVIEW_REQUIRED'],
    [{reviews:[{id:1,state:'APPROVED',commit_id:OTHER,user:{login:'reviewer'}}]},'REVIEW_REQUIRED'],
    [{reviews:[{id:1,state:'APPROVED',commit_id:HEAD,user:{login:'author'}}]},'REVIEW_REQUIRED'],
    [{reviews:[{id:1,state:'APPROVED',commit_id:HEAD,user:{login:'reviewer'}},
      {id:2,state:'CHANGES_REQUESTED',commit_id:HEAD,user:{login:'reviewer'}}]},'REVIEW_REQUIRED'],
    [{checks:[{name:'CI',status:'completed',conclusion:'success',app:{id:99}}]},'CHECKS_NOT_PASSING'],
    [{checks:[{name:'CI',status:'in_progress',conclusion:null,app:{id:15368}}]},'CHECKS_NOT_PASSING'],
    [{statuses:[{context:'CI',state:'failure'}]},'CHECKS_NOT_PASSING'],
    [{graphql:{mergeStateStatus:'BLOCKED'}},'MERGE_BLOCKED'],
    [{graphql:{reviewDecision:'REVIEW_REQUIRED'}},'MERGE_BLOCKED'],
    [{graphql:{headRefOid:OTHER}},'MERGE_BLOCKED'],
    [{baseRace:true},'STALE_BASE']
  ];
  for(const [options,code] of cases){
    const f=fixture(options);
    await assert.rejects(f.run(),e=>e.code===code,JSON.stringify(options));
    assert.equal(f.calls.some(c=>c.method==='PUT'),false,JSON.stringify(options));
  }
});

test('accepts a successful unpinned status when native rules use a status context',async()=>{
  const f=fixture({
    rules:[
      {type:'pull_request',parameters:{required_approving_review_count:0}},
      {type:'required_status_checks',parameters:{required_status_checks:[{context:'external'}]}}
    ],
    checks:[],statuses:[{context:'external',state:'success'}],
    graphql:{reviewDecision:null}
  });
  assert.equal((await f.run()).merged,true);
});

test('reports uncertain merge responses and mismatched readback',async()=>{
  for(const [options,code] of [[{unconfirmed:true},'MERGE_UNCONFIRMED'],[{badReadback:true},'MERGE_READBACK_MISMATCH']]){
    const f=fixture(options);
    await assert.rejects(f.run(),e=>e.code===code);
    assert.equal(f.calls.filter(c=>c.method==='PUT').length,1);
  }
});

test('the HTTP MCP routes protected merge and reads back the provider result',async()=>{
  const requests=[];
  let merged=false;
  const fetchImpl=async(url,options)=>{
    const path=new URL(url).pathname,method=options.method;
    const body=options.body?JSON.parse(options.body):null;
    requests.push({method,path,body});
    let value;
    if(method==='GET'&&path===ROOT+'/pulls/7'){
      value={number:7,state:merged?'closed':'open',draft:false,merged,
        merge_commit_sha:merged?MERGE:null,user:{login:'author'},
        head:{sha:HEAD,repo:{full_name:REPO}},base:{ref:'main',sha:BASE,repo:{full_name:REPO}}};
    }else if(method==='GET'&&path===ROOT+'/rules/branches/main'){
      value=[{type:'pull_request',parameters:{required_approving_review_count:1,require_last_push_approval:true}},
        {type:'required_status_checks',parameters:{required_status_checks:[{context:'CI',integration_id:15368}]}}];
    }else if(method==='GET'&&path===ROOT+'/pulls/7/reviews'){
      value=[{id:1,state:'APPROVED',commit_id:HEAD,user:{login:'reviewer'}}];
    }else if(method==='GET'&&path===ROOT+'/commits/'+HEAD+'/check-runs'){
      value={total_count:1,check_runs:[{name:'CI',status:'completed',conclusion:'success',app:{id:15368}}]};
    }else if(method==='GET'&&path===ROOT+'/commits/'+HEAD+'/status'){
      value={total_count:0,statuses:[]};
    }else if(method==='POST'&&path==='/graphql'){
      assert.match(body.query,/headRefOid baseRefOid/);
      value={data:{repository:{nameWithOwner:REPO,pullRequest:{headRefOid:HEAD,baseRefOid:BASE,
        isDraft:false,state:'OPEN',mergeable:'MERGEABLE',mergeStateStatus:'CLEAN',reviewDecision:'APPROVED'}}}};
    }else if(method==='PUT'&&path===ROOT+'/pulls/7/merge'){
      assert.deepEqual(body,{sha:HEAD,merge_method:'squash'});
      merged=true;value={merged:true,sha:MERGE};
    }else throw Error('Unexpected provider request '+method+' '+path);
    return new Response(JSON.stringify(value),{status:200,headers:{'content-type':'application/json'}});
  };
  const server=makeServer({callerToken:'test-auth',githubToken:'test-github',writesEnabled:true,nativeClient:null,fetchImpl});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    const response=await fetch('http://127.0.0.1:'+server.address().port+'/mcp',{
      method:'POST',headers:{authorization:'Bearer test-auth','content-type':'application/json'},
      body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',
        params:{name:'github_merge_pull_request',arguments:{repo:REPO,pr_number:7,expected_sha:HEAD}}})
    });
    assert.equal(response.status,200);
    const result=(await response.json()).result;
    assert.equal(result.isError,undefined,JSON.stringify(result));
    assert.equal(result.structuredContent.merged,true);
    assert.equal(result.structuredContent.merge_sha,MERGE);
    assert.equal(requests.filter(x=>x.method==='PUT').length,1);
    assert.equal(requests.at(-1).path,ROOT+'/pulls/7');
  }finally{await new Promise(resolve=>server.close(resolve));}
});

test('Harness can use only its verified native pull-request bypass',async()=>{
  const f=fixture({bypassTest:true,reviews:[],graphql:{mergeStateStatus:'BLOCKED',reviewDecision:'REVIEW_REQUIRED'}});
  const result=await f.run(true);
  assert.equal(result.repository_bypass_used,true);
  assert.equal(f.calls.some(c=>c.path?.includes('/reviews?')),false);
  assert.equal(f.calls.filter(c=>c.method==='PUT').length,1);
});

test('bypass fails closed for Product, missing permission, other rules, stale bases and unresolved reviews',async()=>{
  const cases=[
    [{repo:'jtrtdhrst/zar-i-szlif'},'BYPASS_DENIED'],
    [{bypassActor:'never'},'BYPASS_DENIED'],
    [{classic:true},'BYPASS_UNVERIFIED'],
    [{comparison:'behind'},'STALE_BASE'],
    [{unresolved:true},'REVIEW_THREADS_BLOCKED'],
    [{graphql:{mergeStateStatus:'BLOCKED',reviewDecision:'CHANGES_REQUESTED'}},'MERGE_BLOCKED'],
    [{checks:[{name:'CI',status:'completed',conclusion:'failure',app:{id:15368}}]},'CHECKS_NOT_PASSING'],
    [{rules:[{type:'pull_request',parameters:{required_approving_review_count:1}},
      {type:'required_status_checks',parameters:{required_status_checks:[{context:'CI'}]}},
      {type:'required_signatures'}]},'BYPASS_UNVERIFIED']
  ];
  for(const [options,code] of cases){
    const f=fixture({bypassTest:true,reviews:[],graphql:{mergeStateStatus:'BLOCKED',reviewDecision:'REVIEW_REQUIRED'},...options});
    await assert.rejects(f.run(true),e=>e.code===code,JSON.stringify(options));
    assert.equal(f.calls.some(c=>c.method==='PUT'),false,JSON.stringify(options));
  }
});


test('normal protected merge remains blocked for stale, unapproved, check and review-thread failures',async()=>{
 const threadRules=[
  {type:'pull_request',parameters:{required_approving_review_count:1,required_review_thread_resolution:true}},
  {type:'required_status_checks',parameters:{required_status_checks:[{context:'CI',integration_id:15368}]}}
 ];
 const cases=[
  [{reviews:[]},'REVIEW_REQUIRED'],
  [{reviews:[{id:1,state:'APPROVED',commit_id:OTHER,user:{login:'reviewer'}}]},'REVIEW_REQUIRED'],
  [{head:OTHER},'PR_NOT_ELIGIBLE'],
  [{baseRace:true},'STALE_BASE'],
  [{checks:[{name:'CI',status:'completed',conclusion:'failure',app:{id:15368}}]},'CHECKS_NOT_PASSING'],
  [{checks:[{name:'CI',status:'in_progress',conclusion:null,app:{id:15368}}]},'CHECKS_NOT_PASSING'],
  [{rules:threadRules,graphql:{mergeStateStatus:'BLOCKED',reviewDecision:'APPROVED'}},'MERGE_BLOCKED'],
  [{rules:[]},'RULES_UNVERIFIED']
 ];
 for(const [options,code] of cases){
  const f=fixture(options);
  await assert.rejects(f.run(false),e=>e.code===code,JSON.stringify(options));
  assert.equal(f.calls.some(c=>c.method==='PUT'),false,JSON.stringify(options));
 }
});
