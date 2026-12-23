import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeServer } from '../server.mjs';

const REPO='jtrtdhrst/harness-zar-i-szlif';
const SHA='a'.repeat(40),MERGE_SHA='b'.repeat(40),BLOB='c'.repeat(40);
const TREE='d'.repeat(40),NEW_BLOB='e'.repeat(40),NEW_TREE='f'.repeat(40),RACED='1'.repeat(40),ANCESTOR='9'.repeat(40);
async function harness(config={}){
  const requests=[];
  let branchHead=SHA,prHead=SHA,prState='open',prMerged=false,prDraft=Boolean(config.prDraft);
  const prAuthor=config.prAuthor??'author';
  const rules=config.rules??[{type:'pull_request',parameters:{
    required_approving_review_count:1,dismiss_stale_reviews_on_push:true,require_last_push_approval:true}},
    {type:'required_status_checks',parameters:{strict_required_status_checks_policy:true,required_status_checks:[
      {context:'PR baseline',integration_id:15368},
      {context:'Verify GitHub PR and main checkout',integration_id:15368},
      {context:'COO release approval',integration_id:5774969}]}}];
  const statuses=config.statuses??[{id:62415340248,context:'COO release approval',state:'success',
    created_at:'2026-12-23T18:06:00Z',description:'COO release approval'}];
  const reviews=config.reviews??[{id:6482387160,user:{login:'reviewer'},state:'APPROVED',
    commit_id:SHA,submitted_at:'2026-12-23T16:05:00Z',body:`APPROVED (exact head ${SHA})`}];
  const fake=async(url,opts)=>{
    const u=new URL(url),method=opts.method,route=u.pathname;
    requests.push({method,route,search:u.search,auth:opts.headers.Authorization,body:opts.body?JSON.parse(opts.body):null});
    let status=200,v={};
    if(method==='GET'&&route==='/repos/'+REPO)
      v={full_name:REPO,node_id:'R_kgDO12345678'};
    else if(method==='GET'&&route.endsWith('/contents/src/example.txt')){
      v={type:'file',encoding:'base64',sha:BLOB,size:6,content:Buffer.from('hello\n').toString('base64')};
    }else if(method==='GET'&&route.endsWith('/rules/branches/main')){
      if(config.rulesStatus&&config.rulesStatus!==200){status=config.rulesStatus;v={message:'Forbidden'};}
      else v=rules;
    }
    else if(method==='GET'&&route.endsWith('/branches/main'))
      v={name:'main',protected:true,commit:{sha:SHA}};
    else if(method==='GET'&&route.endsWith('/branches/feat/safe'))
      v={name:'feat/safe',protected:false,commit:{sha:branchHead}};
    else if(method==='GET'&&route.endsWith('/branches'))
      v=[{name:'main',protected:true,commit:{sha:SHA}}];
    else if(method==='GET'&&route.endsWith('/git/commits/'+SHA))
      v={sha:SHA,tree:{sha:TREE}};
    else if(method==='GET'&&route.endsWith('/pulls'))
      v=[];
    else if(method==='GET'&&route.endsWith('/pulls/42/reviews')){
      if(config.mergeHeadRace)prHead=RACED;
      v=reviews;
    }
    else if(method==='GET'&&route.endsWith('/pulls/42'))
      v={number:42,title:'safe PR',state:prState,draft:prDraft,node_id:'PR_kwDO12345678',user:{login:prAuthor},head:{ref:'feat/safe',sha:prHead,repo:{full_name:REPO}},
        base:{ref:'main',sha:SHA},merged:prMerged,merge_commit_sha:prMerged?MERGE_SHA:null,html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    else if(method==='GET'&&route.endsWith('/pulls/42/files'))
      v=[{filename:'src/example.txt',patch:'@@ -1 +1 @@',status:'modified',additions:1,deletions:1}];
    else if(method==='GET'&&route.endsWith('/check-runs'))
      v={total_count:1,check_runs:[{name:'PR baseline',status:'completed',conclusion:'success'}]};
    else if(method==='GET'&&route.endsWith('/commits/'+SHA+'/statuses')){
      if(config.statusesStatus&&config.statusesStatus!==200){status=config.statusesStatus;v={message:'Forbidden'};}
      else v=statuses;
    }
    else if(method==='GET'&&route.endsWith('/actions/runs'))
      v={total_count:1,workflow_runs:[{id:73,head_sha:SHA,name:'CI',status:'completed',conclusion:'success'}]};
    else if(method==='POST'&&route.endsWith('/git/refs')){status=201;v={ref:'refs/heads/feat/safe',object:{sha:SHA}};}
    else if(method==='POST'&&route.endsWith('/git/blobs')){status=201;v={sha:NEW_BLOB};}
    else if(method==='POST'&&route.endsWith('/git/trees')){status=201;v={sha:NEW_TREE};}
    else if(method==='POST'&&route.endsWith('/git/commits')){status=201;v={sha:MERGE_SHA};}
    else if(method==='POST'&&route==='/graphql'){
      const input=JSON.parse(opts.body).variables?.input;
      if(input?.pullRequestId){
        if(input.pullRequestId!=='PR_kwDO12345678')v={errors:[{message:'Unknown pull request'}]};
        else{
          if(config.simulateDraftRace)prHead=RACED;
          prDraft=true;
          v={data:{convertPullRequestToDraft:{pullRequest:{number:42,isDraft:true}}}};
        }
      }else{
        const update=input?.refUpdates?.[0];
        if(config.simulateBranchRace)branchHead=RACED;
        if(config.simulateAncestorRewind)branchHead=ANCESTOR;
        if(!input||input.repositoryId!=='R_kgDO12345678'||!update||
           update.name!=='refs/heads/feat/safe'||update.force!==false)
          v={errors:[{message:'Invalid ref update'}]};
        else if(update.beforeOid!==branchHead)
          v={errors:[{message:'Expected ref beforeOid mismatch'}]};
        else {branchHead=update.afterOid;v={data:{updateRefs:{clientMutationId:input.clientMutationId}}};}
      }
    }
    else if(method==='POST'&&route.endsWith('/pulls')){
      status=201;prHead=config.simulatePRRace?RACED:branchHead;
      v={number:42,head:{sha:prHead,ref:'feat/safe'},base:{ref:'main'},html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    }
    else if(method==='PATCH'&&route.endsWith('/pulls/42')){prState='closed';v={number:42,state:prState};}
    else if(method==='PUT'&&route.endsWith('/pulls/42/merge')){status=200;prMerged=true;v={merged:true,sha:MERGE_SHA};}
    else throw Error('Unexpected provider route '+method+' '+route+u.search);
    return new Response(JSON.stringify(v),{status,headers:{'content-type':'application/json'}});
  };
  const server=makeServer({callerToken:'test-auth',githubToken:'reader-grant',
    writerToken:'separate-writer-grant',mergeAllowlist:[REPO+':42@'+SHA],
    fetchImpl:fake,...config});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const uri='http://127.0.0.1:'+server.address().port+'/mcp';
  const call=async(name,params)=>{
    const r=await fetch(uri,{method:'POST',headers:{authorization:'Bearer test-auth','content-type':'application/json'},
      body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:{repo:REPO,...params}}})});
    assert.equal(r.status,200);
    return (await r.json()).result;
  };
  const close=()=>new Promise(r=>server.close(r));
  return {call,requests,close,uri};
}
test('twenty-four live MCP tools have expected schemas, no ready operation and no legacy workflow dispatch',async()=>{
  const h=await harness();
  try{
    const r=await fetch(h.uri,{method:'POST',headers:{authorization:'Bearer test-auth','content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    const tools=(await r.json()).result.tools;
    assert.equal(tools.length,24);
    for(const name of ['github_get_effective_main_rules','github_list_environments','github_get_pr_reviews','github_convert_pr_to_draft'])assert.ok(tools.some(t=>t.name===name),name);
    assert.equal(tools.some(t=>t.name==='github_dispatch_workflow'),false);
    // A HOLD projection is one-way: the same server cannot mark ready or auto-merge.
    assert.equal(tools.some(t=>/ready|auto_merge|enable_auto/i.test(t.name)),false);
    const f=tools.find(t=>t.name==='github_commit_file');
    assert.deepEqual(f.inputSchema.required,['repo','branch','path','content','commit_message','expected_sha']);
    assert.equal(f.inputSchema.properties.blob_sha.pattern,'^[a-f0-9]{40}$');
  }finally{await h.close()}
});
test('eight new read-only actions return structured source, branch, PR and CI evidence',async()=>{
  const h=await harness();
  try{
    const calls=[
      ['github_get_file',{path:'src/example.txt'},x=>assert.equal(x.content,'hello\n')],
      ['github_get_branch',{branch:'main'},x=>assert.equal(x.sha,SHA)],
      ['github_list_branches',{},x=>assert.equal(x.branches[0].name,'main')],
      ['github_list_pull_requests',{},x=>assert.equal(x.count,0)],
      ['github_get_pull_request',{pr_number:42,expected_sha:SHA},x=>assert.equal(x.head_sha,SHA)],
      ['github_get_pr_files',{pr_number:42},x=>assert.equal(x.files[0].patch,'@@ -1 +1 @@')],
      ['github_get_check_runs',{sha:SHA},x=>assert.equal(x.checks[0].conclusion,'success')],
      ['github_get_workflow_runs',{sha:SHA},x=>assert.equal(x.runs[0].id,73)]
    ];
    for(const [name,args,verify] of calls){
      const result=await h.call(name,args);
      assert.equal(result.isError,undefined,name+': '+JSON.stringify(result));
      assert.ok(result.structuredContent && !Array.isArray(result.structuredContent),name);
      verify(result.structuredContent);
    }
    assert.equal(h.requests.every(x=>x.method==='GET'),true);
    const denied=await h.call('github_get_file',{path:'../.env'});
    assert.match(denied.content[0].text,/PATH_DENIED/);
  }finally{await h.close()}
});
test('all new write actions are unavailable before flag and writer credential checks',async()=>{
  const h=await harness({writesEnabled:false});
  try{
    for(const [name,args] of [
      ['github_create_branch',{branch:'feat/safe',expected_sha:SHA}],
      ['github_commit_file',{branch:'feat/safe',path:'src/example.txt',content:'ok',commit_message:'Update',expected_sha:SHA}],
      ['github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'PR'}],
      ['github_merge_pull_request',{pr_number:42,expected_sha:SHA}]
    ]){
      const result=await h.call(name,args);
      assert.match(result.content[0].text,/WRITE_DISABLED/,name);
    }
    assert.equal(h.requests.length,0);
  }finally{await h.close()}
});
test('operator exact SHA, safe refs and grant checks reject writes before provider mutations',async()=>{
  const h=await harness({writesEnabled:true,mergeAllowlist:[]});
  try{
    const cases=[
      ['github_create_branch',{branch:'main',expected_sha:SHA},/BRANCH_DENIED/],
      ['github_create_branch',{branch:'feat/safe',expected_sha:MERGE_SHA},/STALE_SHA/],
      ['github_commit_file',{branch:'main',path:'src/example.txt',content:'ok',commit_message:'Update',expected_sha:SHA},/BRANCH_DENIED/],
      ['github_create_pull_request',{head:'feat/safe',base:'prod',expected_sha:SHA,title:'PR'},/BASE_DENIED/],
      ['github_merge_pull_request',{pr_number:42,expected_sha:SHA},/MERGE_NOT_APPROVED/]
    ];
    for(const [name,args,code] of cases)assert.match((await h.call(name,args)).content[0].text,code,name);
    assert.equal(h.requests.every(r=>r.method==='GET'),true);
  }finally{await h.close()}
});
test('approved operator flow writes immutable Git objects then advances only exact parent',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    assert.equal((await h.call('github_create_branch',{branch:'feat/safe',expected_sha:SHA})).structuredContent.created,true);
    const committed=await h.call('github_commit_file',{branch:'feat/safe',path:'src/example.txt',
      content:'new content',commit_message:'feat: update example',expected_sha:SHA,blob_sha:BLOB});
    assert.equal(committed.structuredContent.commit_sha,MERGE_SHA);
    assert.equal(committed.structuredContent.blob_sha,NEW_BLOB);
    assert.equal((await h.call('github_create_pull_request',{head:'feat/safe',expected_sha:MERGE_SHA,title:'safe PR'})).structuredContent.number,42);
    const writes=h.requests.filter(r=>r.method!=='GET');
    assert.deepEqual(writes.map(x=>x.method),['POST','POST','POST','POST','POST','POST']);
    assert.equal(writes.every(x=>x.auth==='Bearer separate-writer-grant'),true);
    assert.equal(h.requests.filter(x=>x.method==='GET').every(x=>x.auth==='Bearer reader-grant'),true);
    const refUpdate=writes.find(x=>x.method==='POST'&&x.route==='/graphql');
    assert.equal(refUpdate.body.variables.input.repositoryId,'R_kgDO12345678');
    assert.deepEqual(refUpdate.body.variables.input.refUpdates,[{name:'refs/heads/feat/safe',beforeOid:SHA,afterOid:MERGE_SHA,force:false}]);
    const tree=writes.find(x=>x.route.endsWith('/git/trees'));
    assert.equal(tree.body.base_tree,TREE);
    const commit=writes.find(x=>x.route.endsWith('/git/commits'));
    assert.deepEqual(commit.body.parents,[SHA]);
  }finally{await h.close()}
});
test('concurrent branch movement rejects file commit without overwriting the changed ref',async()=>{
  const h=await harness({writesEnabled:true,simulateBranchRace:true});
  try{
    const result=await h.call('github_commit_file',{branch:'feat/safe',path:'src/example.txt',
      content:'new content',commit_message:'race rejection',expected_sha:SHA,blob_sha:BLOB});
    assert.match(result.content[0].text,/STALE_SHA/);
    assert.equal(h.requests.some(x=>x.method==='PUT'&&x.route.includes('/contents/')),false);
    const cas=h.requests.find(x=>x.method==='POST'&&x.route==='/graphql');
    assert.equal(cas.body.variables.input.refUpdates[0].beforeOid,SHA);
    const branch=await h.call('github_get_branch',{branch:'feat/safe'});
    assert.equal(branch.structuredContent.sha,RACED);
  }finally{await h.close()}
});
test('ancestor rewind is rejected atomically and never resurrects removed commits',async()=>{
  const h=await harness({writesEnabled:true,simulateAncestorRewind:true});
  try{
    const result=await h.call('github_commit_file',{branch:'feat/safe',path:'src/example.txt',
      content:'do not restore rewound data',commit_message:'must fail',expected_sha:SHA,blob_sha:BLOB});
    assert.match(result.content[0].text,/STALE_SHA/);
    const cas=h.requests.find(x=>x.route==='/graphql');
    assert.equal(cas.method,'POST');
    assert.equal(cas.body.variables.input.refUpdates[0].beforeOid,SHA);
    assert.equal(cas.body.variables.input.refUpdates[0].force,false);
    const branch=await h.call('github_get_branch',{branch:'feat/safe'});
    assert.equal(branch.structuredContent.sha,ANCESTOR);
  }finally{await h.close()}
});
test('concurrent PR head movement is compensated by immediately closing the created PR',async()=>{
  const h=await harness({writesEnabled:true,simulatePRRace:true});
  try{
    const result=await h.call('github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'safe PR'});
    assert.match(result.content[0].text,/STALE_SHA/);
    const writes=h.requests.filter(x=>x.method!=='GET');
    assert.deepEqual(writes.map(x=>x.method),['POST','PATCH']);
    assert.equal(writes[1].route.endsWith('/pulls/42'),true);
    assert.deepEqual(writes[1].body,{state:'closed'});
  }finally{await h.close()}
});
test('merge succeeds with a current-head approval and verified native review protection',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.merged,true);
    assert.equal(out.structuredContent.approval.review_id,6482387160);
    assert.equal(out.structuredContent.approval.reviewer,'reviewer');
    assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
  }finally{await h.close()}
});
test('merge accepts a formal approval whose body mentions an older commit SHA',async()=>{
  const OLD='2'.repeat(40);
  const h=await harness({writesEnabled:true,reviews:[{id:12,user:{login:'reviewer'},state:'APPROVED',
    commit_id:SHA,submitted_at:'2026-12-23T16:05:00Z',body:`APPROVED for the current head; previously reviewed ${OLD}`}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.merged,true);
    assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
  }finally{await h.close()}
});
test('merge rejects a review whose commit_id is not the exact head',async()=>{
  const h=await harness({writesEnabled:true,reviews:[{id:7,user:{login:'reviewer'},state:'APPROVED',
    commit_id:'3'.repeat(40),submitted_at:'2026-12-23T16:05:00Z',body:'APPROVED'}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/MERGE_REVIEW_STALE/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge rejects a self-approval by the pull request author',async()=>{
  const h=await harness({writesEnabled:true,prAuthor:'writer',reviews:[{id:8,user:{login:'writer'},state:'APPROVED',
    commit_id:SHA,submitted_at:'2026-12-23T16:05:00Z',body:'APPROVED'}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/MERGE_REVIEW_SELF/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge fails closed on missing approval evidence',async()=>{
  for(const reviews of [[],[{id:9,user:{login:'reviewer'},state:'COMMENTED',commit_id:SHA,body:'nit'}]]){
    const h=await harness({writesEnabled:true,reviews});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.match(out.content[0].text,/MERGE_REVIEW_MISSING/);
      assert.equal(h.requests.some(r=>r.method==='PUT'),false);
    }finally{await h.close()}
  }
});
test('merge fails closed when native main review protection is absent or unreadable',async()=>{
  for(const [config,code] of [
    [{rules:[]},/MERGE_NATIVE_RULES_UNVERIFIED/],
    [{rules:[{type:'pull_request',parameters:{required_approving_review_count:1,dismiss_stale_reviews_on_push:false,require_last_push_approval:true}}]},/MERGE_NATIVE_RULES_UNVERIFIED/],
    [{rules:[{type:'pull_request',parameters:{required_approving_review_count:1,dismiss_stale_reviews_on_push:true,require_last_push_approval:false}}]},/MERGE_NATIVE_RULES_UNVERIFIED/],
    [{rules:[{type:'pull_request',parameters:{required_approving_review_count:0,dismiss_stale_reviews_on_push:true,require_last_push_approval:true}}]},/MERGE_NATIVE_RULES_UNVERIFIED/],
    [{rulesStatus:403},/MERGE_NATIVE_RULES_UNVERIFIED/]
  ]){
    const h=await harness({writesEnabled:true,...config});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.match(out.content[0].text,code,JSON.stringify(config));
      assert.equal(h.requests.some(r=>r.method==='PUT'),false,JSON.stringify(config));
    }finally{await h.close()}
  }
});
test('merge rejects a head that moves while review evidence is being verified',async()=>{
  const h=await harness({writesEnabled:true,mergeHeadRace:true});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/STALE_SHA/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge is refused after an owner release HOLD supersedes the COO release approval',async()=>{
  const h=await harness({writesEnabled:true,statuses:[
    {id:62415340248,context:'COO release approval',state:'success',created_at:'2026-12-23T18:06:00Z'},
    {id:62415340999,context:'COO release approval',state:'failure',created_at:'2026-12-23T18:35:08Z',description:'owner release hold'}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/MERGE_RELEASE_AUTHORIZATION_REVOKED/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge is refused when the COO release authorization cannot be read or is absent',async()=>{
  for(const [config,code] of [
    [{statusesStatus:403},/MERGE_RELEASE_AUTHORIZATION_UNVERIFIED/],
    [{statuses:[{id:1,context:'PR baseline',state:'success',created_at:'2026-12-23T18:06:00Z'}]},/MERGE_RELEASE_AUTHORIZATION_MISSING/],
    [{statuses:[{id:2,context:'COO release approval',state:'pending',created_at:'2026-12-23T18:06:00Z'}]},/MERGE_RELEASE_AUTHORIZATION_REVOKED/],
    [{statuses:[{id:3,context:'COO release approval',state:'success'}]},/MERGE_RELEASE_STATUS_INVALID/]
  ]){
    const h=await harness({writesEnabled:true,...config});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.match(out.content[0].text,code,JSON.stringify(config));
      assert.equal(h.requests.some(r=>r.method==='PUT'),false,JSON.stringify(config));
    }finally{await h.close()}
  }
});
test('merge is refused when main protection does not pin the COO release context to its App',async()=>{
  for(const required of [
    [{context:'PR baseline',integration_id:15368},{context:'Verify GitHub PR and main checkout',integration_id:15368}],
    [{context:'PR baseline',integration_id:15368},{context:'Verify GitHub PR and main checkout',integration_id:15368},
     {context:'COO release approval',integration_id:15368}]
  ]){
    const h=await harness({writesEnabled:true,rules:[
      {type:'pull_request',parameters:{required_approving_review_count:1,dismiss_stale_reviews_on_push:true,require_last_push_approval:true}},
      {type:'required_status_checks',parameters:{strict_required_status_checks_policy:true,required_status_checks:required}}]});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.match(out.content[0].text,/MERGE_NATIVE_RULES_UNVERIFIED/);
      assert.equal(h.requests.some(r=>r.method==='PUT'),false);
    }finally{await h.close()}
  }
});
test('merge is refused when an owner changes-requested hold predates a stale green COO status',async()=>{
  const h=await harness({writesEnabled:true,
    reviews:[
      {id:21,user:{login:'reviewer'},state:'APPROVED',commit_id:SHA,submitted_at:'2026-12-23T18:31:00Z'},
      {id:22,user:{login:'owner'},state:'CHANGES_REQUESTED',commit_id:SHA,submitted_at:'2026-12-23T18:35:08Z',body:'release hold'}],
    statuses:[{id:62415340248,context:'COO release approval',state:'success',created_at:'2026-12-23T18:36:09Z'}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/MERGE_REVIEW_CHANGES_REQUESTED/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge is refused for a draft candidate even with a green COO status',async()=>{
  const h=await harness({writesEnabled:true,prDraft:true});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/MERGE_PR_DRAFT/);
    assert.equal(h.requests.some(r=>r.method==='PUT'),false);
  }finally{await h.close()}
});
test('merge accepts a reviewer whose later approval supersedes their own changes request',async()=>{
  const h=await harness({writesEnabled:true,reviews:[
    {id:31,user:{login:'owner'},state:'CHANGES_REQUESTED',commit_id:SHA,submitted_at:'2026-12-23T18:20:00Z'},
    {id:32,user:{login:'owner'},state:'APPROVED',commit_id:SHA,submitted_at:'2026-12-23T18:40:00Z'}]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.approval.review_id,32);
    assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
  }finally{await h.close()}
});
test('merge records the current COO release status on the valid independent approved path',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.approval.coo_release_status.status_id,62415340248);
    assert.equal(out.structuredContent.approval.coo_release_status.state,'success');
    assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
  }finally{await h.close()}
});
test('draft hold projection converts an exact-head PR once and blocks a later merge despite a green status',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_convert_pr_to_draft',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.deepEqual(out.structuredContent,{repo:REPO,number:42,head_sha:SHA,draft:true,changed:true});
    const mutation=h.requests.filter(r=>r.method==='POST'&&r.route==='/graphql');
    assert.equal(mutation.length,1);
    assert.equal(mutation[0].auth,'Bearer separate-writer-grant');
    assert.equal(mutation[0].body.variables.input.pullRequestId,'PR_kwDO12345678');
    // The old COO status is still success in this fixture; the draft alone blocks.
    const merge=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.match(merge.content[0].text,/MERGE_PR_DRAFT/);
    assert.equal(h.requests.some(r=>r.method==='PUT'&&r.route.endsWith('/pulls/42/merge')),false);
    const again=await h.call('github_convert_pr_to_draft',{pr_number:42,expected_sha:SHA});
    assert.equal(again.structuredContent.changed,false);
    assert.equal(h.requests.filter(r=>r.method==='POST'&&r.route==='/graphql').length,1);
  }finally{await h.close()}
});
test('draft hold projection refuses a stale head before any provider mutation',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_convert_pr_to_draft',{pr_number:42,expected_sha:MERGE_SHA});
    assert.match(out.content[0].text,/STALE_SHA/);
    assert.equal(h.requests.some(r=>r.method==='POST'&&r.route==='/graphql'),false);
  }finally{await h.close()}
});
test('draft hold projection fails closed when the head moves before readback',async()=>{
  const h=await harness({writesEnabled:true,simulateDraftRace:true});
  try{
    const out=await h.call('github_convert_pr_to_draft',{pr_number:42,expected_sha:SHA});
    assert.match(out.content[0].text,/DRAFT_READBACK_MISMATCH/);
  }finally{await h.close()}
});
