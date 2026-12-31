import { test } from 'node:test';
import assert from 'node:assert/strict';
import { executeExtension } from '../extended-tools.mjs';

const REPO='jtrtdhrst/harness-zar-i-szlif';
const ROOT='/repos/'+REPO;
const HEAD='a'.repeat(40),BASE='b'.repeat(40),MERGE='c'.repeat(40),OTHER='d'.repeat(40);

function fixture(options={}){
  const calls=[];
  let reads=0,merged=false;
  const rules=options.rules??[
    {type:'pull_request',parameters:{required_approving_review_count:1,require_last_push_approval:true}},
    {type:'required_status_checks',parameters:{required_status_checks:[{context:'CI',integration_id:15368}]}}
  ];
  const reviews=options.reviews??[{id:1,state:'APPROVED',commit_id:HEAD,user:{login:'reviewer'}}];
  const checks=options.checks??[{name:'CI',status:'completed',conclusion:'success',app:{id:15368}}];
  const statuses=options.statuses??[];
  const api=async(method,path)=>{
    calls.push({method,path});
    if(method==='GET'&&path===ROOT+'/pulls/7'){
      reads++;
      return {number:7,state:merged?'closed':'open',draft:options.draft??false,merged,
        merge_commit_sha:merged?(options.badReadback?OTHER:MERGE):null,user:{login:'author'},
        head:{sha:options.head??HEAD,repo:{full_name:options.headRepo??REPO}},
        base:{ref:options.baseRef??'main',sha:options.baseRace&&reads>1?OTHER:BASE,repo:{full_name:REPO}}};
    }
    if(method==='GET'&&path===ROOT+'/rules/branches/main')return rules;
    if(method==='GET'&&path.startsWith(ROOT+'/pulls/7/reviews?'))return reviews;
    if(method==='GET'&&path.startsWith(ROOT+'/commits/'+HEAD+'/check-runs?'))
      return {total_count:checks.length,check_runs:checks};
    if(method==='GET'&&path.startsWith(ROOT+'/commits/'+HEAD+'/status?'))
      return {total_count:statuses.length,statuses};
    throw Error('Unexpected request '+method+' '+path);
  };
  const writerGraphqlRequest=async(query,variables)=>{
    calls.push({method:'GRAPHQL',query,variables});
    assert.deepEqual(variables,{owner:'jtrtdhrst',name:'harness-zar-i-szlif',number:7});
    return {data:{repository:{nameWithOwner:REPO,pullRequest:{
      headRefOid:HEAD,baseRefOid:BASE,isDraft:false,state:'OPEN',mergeable:'MERGEABLE',
      mergeStateStatus:'CLEAN',reviewDecision:'APPROVED',...options.graphql
    }}}};
  };
  const writerApi=async(method,path,body)=>{
    calls.push({method,path,body});
    assert.equal(method,'PUT');
    assert.equal(path,ROOT+'/pulls/7/merge');
    assert.deepEqual(body,{sha:HEAD,merge_method:'squash'});
    merged=true;
    return options.unconfirmed?{merged:false}:{merged:true,sha:MERGE};
  };
  const deps={repo:REPO,root:ROOT,api,writerApi,writerGraphqlRequest,
    assertSHA:s=>s,assertPRNumber:n=>n,
    ensureWrite:()=>{if(options.disabled)throw Object.assign(Error('Disabled'),{code:'WRITE_DISABLED'});}};
  return {calls,run:()=>executeExtension('github_merge_pull_request',{pr_number:7,expected_sha:HEAD},deps)};
}

test('squashes only an exact, eligible head and verifies the merged result',async()=>{
  const f=fixture();
  assert.deepEqual(await f.run(),{merged:true,repo:REPO,number:7,head_sha:HEAD,merge_sha:MERGE,merge_method:'squash'});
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
