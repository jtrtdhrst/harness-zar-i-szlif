import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeServer } from '../server.mjs';

const REPO='jtrtdhrst/harness-zar-i-szlif';
const SHA='a'.repeat(40),MERGE_SHA='b'.repeat(40),BLOB='c'.repeat(40);
const TREE='d'.repeat(40),NEW_BLOB='e'.repeat(40),NEW_TREE='f'.repeat(40),RACED='1'.repeat(40),ANCESTOR='9'.repeat(40);
async function harness(config={}){
  const requests=[];
  let branchHead=SHA,prHead=config.prHead??SHA,prState=config.prState??'open';
  const reviewActor=config.reviewActor??'multica-zar-i-szlif[bot]';
  const reviews=config.reviews??[];
  const checkRuns=config.checkRuns??[{id:73,head_sha:SHA,name:'PR baseline',status:'completed',conclusion:'success',
    external_id:null,app:{id:15368,slug:'github-actions'},details_url:'https://github.com/example/checks/73'}];
  const fake=async(url,opts)=>{
    const u=new URL(url),method=opts.method,route=u.pathname;
    requests.push({method,route,search:u.search,auth:opts.headers.Authorization,body:opts.body?JSON.parse(opts.body):null});
    let status=200,v={};
    if(config.reviewGrantRevoked&&method==='POST'&&route.endsWith('/pulls/42/reviews')){
      status=config.reviewGrantStatus??401;v={message:'Reviewer grant rejected'};
    }
    else if(method==='GET'&&route==='/repos/'+REPO)
      v={full_name:REPO,node_id:'R_kgDO12345678'};
    else if(method==='GET'&&route==='/installation/repositories'){
      const repositories=config.reviewerRepositories??[REPO];
      v={total_count:repositories.length,repositories:repositories.map(full_name=>({full_name}))};
    }
    else if(method==='GET'&&route.endsWith('/contents/src/example.txt')){
      v={type:'file',encoding:'base64',sha:BLOB,size:6,content:Buffer.from('hello\n').toString('base64')};
    }else if(method==='GET'&&route.endsWith('/rules/branches/main'))
      v=config.rulesList??[{type:'required_status_checks',parameters:{required_status_checks:[
        {context:'PR baseline',integration_id:15368}]} }];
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
    else if(method==='GET'&&route.endsWith('/pulls/42/reviews'))v=reviews;
    else if(method==='POST'&&route.endsWith('/pulls/42/reviews')){
      if(config.reviewPostDelayMs)await new Promise(resolve=>setTimeout(resolve,config.reviewPostDelayMs));
      const body=JSON.parse(opts.body);
      v={id:901,user:{login:reviewActor},state:'APPROVED',commit_id:body.commit_id,submitted_at:new Date().toISOString()};
      reviews.push(v);
      if(config.reviewPostAmbiguous){status=502;}
    }
    else if(method==='GET'&&route.endsWith('/commits/'+SHA))v={sha:SHA,commit:{committer:{date:new Date(Date.now()-60000).toISOString()}}};
    else if(method==='GET'&&route.endsWith('/pulls/42'))
      v={number:42,title:'safe PR',state:prState,head:{ref:'feat/safe',sha:prHead,repo:{full_name:REPO}},
        base:{ref:'main',sha:SHA},user:{login:config.prAuthor??'contributor'},merged:false,merge_commit_sha:null,html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    else if(method==='GET'&&route.endsWith('/pulls/42/files'))
      v=[{filename:'src/example.txt',patch:'@@ -1 +1 @@',status:'modified',additions:1,deletions:1}];
    else if(method==='GET'&&route.endsWith('/check-runs')){
      const page=Number(u.searchParams.get('page')??1);
      const total=config.checkRunsTotal??checkRuns.length;
      v={total_count:total,check_runs:checkRuns.slice((page-1)*100,page*100)};
    }
    else if(method==='GET'&&route.endsWith('/actions/runs'))
      v={total_count:1,workflow_runs:[{id:73,head_sha:SHA,name:'CI',status:'completed',conclusion:'success'}]};
    else if(method==='POST'&&route.endsWith('/git/refs')){status=201;v={ref:'refs/heads/feat/safe',object:{sha:SHA}};}
    else if(method==='POST'&&route.endsWith('/git/blobs')){status=201;v={sha:NEW_BLOB};}
    else if(method==='POST'&&route.endsWith('/git/trees')){status=201;v={sha:NEW_TREE};}
    else if(method==='POST'&&route.endsWith('/git/commits')){status=201;v={sha:MERGE_SHA};}
    else if(method==='POST'&&route==='/graphql'){
      const input=JSON.parse(opts.body).variables?.input;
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
    else if(method==='POST'&&route.endsWith('/pulls')){
      status=201;prHead=config.simulatePRRace?RACED:branchHead;
      v={number:42,head:{sha:prHead,ref:'feat/safe'},base:{ref:'main'},html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    }
    else if(method==='PATCH'&&route.endsWith('/pulls/42')){prState='closed';v={number:42,state:prState};}
    else if(method==='PUT'&&route.endsWith('/pulls/42/merge')){status=200;v={merged:true,sha:MERGE_SHA};}
    else throw Error('Unexpected provider route '+method+' '+route+u.search);
    return new Response(JSON.stringify(v),{status,headers:{'content-type':'application/json'}});
  };
  const server=makeServer({callerToken:'test-auth',githubToken:'reader-grant',reviewerToken:config.reviewerToken??'',reviewerActor:reviewActor,
    reviewHold:config.reviewHold??false,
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
test('twenty-four live MCP tools have expected schemas and no legacy workflow dispatch',async()=>{
  const h=await harness();
  try{
    const r=await fetch(h.uri,{method:'POST',headers:{authorization:'Bearer test-auth','content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    const tools=(await r.json()).result.tools;
    assert.equal(tools.length,24);
    for(const name of ['github_get_effective_main_rules','github_list_environments','github_get_pr_reviews','github_submit_pr_review'])assert.ok(tools.some(t=>t.name===name),name);
    assert.match(tools.find(t=>t.name==='github_get_effective_main_rules').description,/integration IDs/i);
    assert.match(tools.find(t=>t.name==='github_get_check_runs').description,/check run IDs.*head SHAs.*App IDs/i);
    assert.equal(tools.some(t=>t.name==='github_dispatch_workflow'),false);
    const review=tools.find(t=>t.name==='github_submit_pr_review');
    assert.deepEqual(review.inputSchema.required,['repo','pr_number','expected_sha','body']);
    const f=tools.find(t=>t.name==='github_commit_file');
    assert.deepEqual(f.inputSchema.required,['repo','branch','path','content','commit_message','expected_sha']);
    assert.equal(f.inputSchema.properties.blob_sha.pattern,'^[a-f0-9]{40}$');
  }finally{await h.close()}
});
test('formal PR approval uses the separate reviewer grant and exact current head',async()=>{
  const h=await harness({reviewerToken:'reviewer-only-test-grant',reviewEnabled:true});
  try{
    const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Independent review passed.'});
    assert.equal(result.isError,undefined,JSON.stringify(result));
    assert.equal(result.structuredContent.review_id,901);
    assert.equal(result.structuredContent.reviewer,'multica-zar-i-szlif[bot]');
    assert.equal(result.structuredContent.commit_id,SHA);
    assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,1);
    assert.equal(h.requests.filter(x=>x.method==='POST').length,1);
    assert.equal(h.requests.find(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).auth,'Bearer reviewer-only-test-grant');
  }finally{await h.close()}
});
test('formal PR approval denies HOLD, disabled, missing, foreign, stale, self and duplicate requests before POST',async()=>{
  const cases=[
    [{reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,reviewHold:true},/HOLD_ACTIVE/],
    [{reviewerToken:'reviewer-only-test-grant'},/WRITE_DISABLED/],
    [{reviewEnabled:true},/REVIEW_CREDENTIAL_MISSING/],
    [{reviewerToken:'reviewer-only-test-grant',reviewEnabled:true},/REPO_DENIED/,'jtrtdhrst/zar-i-szlif'],
    [{reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,prHead:'b'.repeat(40)},/STALE_SHA/],
    [{reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,prAuthor:'multica-zar-i-szlif[bot]'},/SELF_REVIEW_DENIED/],
    [{reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,reviews:[{user:{login:'multica-zar-i-szlif[bot]'},state:'APPROVED',commit_id:SHA,submitted_at:new Date().toISOString()}]},/REVIEW_DUPLICATE/],
  ];
  for(const [config,expected,repo] of cases){
    const h=await harness(config);
    try{
      const result=await h.call('github_submit_pr_review',{repo:repo??REPO,pr_number:42,expected_sha:SHA,body:'Review'});
      assert.match(result.content[0].text,expected);
      assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,0);
      if(expected.test('HOLD_ACTIVE'))assert.equal(h.requests.length,0);
    }finally{await h.close()}
  }
});
test('formal PR approval serializes concurrent submissions for the same PR',async()=>{
  const h=await harness({reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,reviewPostDelayMs:50});
  try{
    const args={pr_number:42,expected_sha:SHA,body:'Review'};
    const [first,second]=await Promise.all([h.call('github_submit_pr_review',args),h.call('github_submit_pr_review',args)]);
    assert.equal([first,second].filter(x=>x.structuredContent?.submitted).length,1);
    assert.equal([first,second].filter(x=>/REVIEW_IN_PROGRESS/.test(x.content?.[0]?.text??'')).length,1);
    assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,1);
  }finally{await h.close()}
});
test('formal PR approval reconciles an ambiguous provider response without retrying the write',async()=>{
  const h=await harness({reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,reviewPostAmbiguous:true});
  try{
    const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Review'});
    assert.equal(result.structuredContent?.submitted,true,result.content?.[0]?.text);
    assert.equal(result.structuredContent.recovered_from_ambiguous_response,true);
    assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,1);
  }finally{await h.close()}
});
test('formal PR approval may refresh a same-SHA approval predating the commit creation time',async()=>{
  const h=await harness({reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,
    reviews:[{user:{login:'multica-zar-i-szlif[bot]'},state:'APPROVED',commit_id:SHA,
      submitted_at:new Date(Date.now()-120000).toISOString()}]});
  try{
    const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Fresh review'});
    assert.equal(result.structuredContent?.submitted,true,result.content?.[0]?.text);
    assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,1);
  }finally{await h.close()}
});
test('formal PR approval fails closed on a revoked or permission-denied reviewer grant without retry',async()=>{
  for(const reviewGrantStatus of [401,403]){
    const h=await harness({reviewerToken:'revoked-reviewer-only-grant',reviewEnabled:true,reviewGrantRevoked:true,reviewGrantStatus});
    try{
      const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Review'});
      assert.match(result.content[0].text,/REVIEW_CREDENTIAL_REJECTED/);
      assert.equal(h.requests.filter(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).length,1);
      assert.equal(h.requests.some(x=>x.method==='GET'&&x.route.endsWith('/pulls/42/reviews')),true);
    }finally{await h.close()}
  }
});
test('formal PR approval verifies the live reviewer installation repository ceiling before PR reads or writes',async()=>{
  const h=await harness({reviewerToken:'reviewer-only-test-grant',reviewEnabled:true,
    reviewerRepositories:[REPO,'jtrtdhrst/zar-i-szlif']});
  try{
    const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Review'});
    assert.match(result.content[0].text,/AUTH_SCOPE_INVALID/);
    assert.equal(h.requests.some(x=>x.method==='GET'&&x.route.endsWith('/pulls/42')),false);
    assert.equal(h.requests.some(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')),false);
  }finally{await h.close()}
});
test('formal review role file enforces independent App, exact repository and read-only adjacent scopes',async()=>{
  const {mkdtempSync,writeFileSync,chmodSync,rmSync}=await import('node:fs');
  const {tmpdir}=await import('node:os'),{join}=await import('node:path');
  const dir=mkdtempSync(join(tmpdir(),'github-ops-reviewer-')),file=join(dir,'reviewer.json');
  const grant={role:'github-ops-reviewer-harness',app_id:5774969,installation_id:182354529,
    actor:'multica-zar-i-szlif[bot]',token:'reviewer-file-test-grant'.padEnd(50,'x'),
    expires_at:new Date(Date.now()+10*60*1000).toISOString(),repositories:[REPO],
    permissions:{actions:'read',checks:'read',contents:'read',metadata:'read',pull_requests:'write',statuses:'read'}};
  const save=value=>{writeFileSync(file,JSON.stringify(value),{mode:0o600});chmodSync(file,0o600)};
  try{
    save(grant);
    const h=await harness({reviewerTokenFile:file,reviewEnabled:true});
    try{
      const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Review'});
      assert.equal(result.structuredContent?.submitted,true,result.content?.[0]?.text);
      assert.equal(h.requests.find(x=>x.method==='POST'&&x.route.endsWith('/pulls/42/reviews')).auth,'Bearer '+grant.token);
    }finally{await h.close()}
    for(const invalid of [
      {...grant,app_id:5398752},
      {...grant,repositories:[REPO,'jtrtdhrst/zar-i-szlif']},
      {...grant,permissions:{...grant.permissions,contents:'write'}},
      {...grant,actor:'unexpected[bot]'},
      {...grant,expires_at:new Date(Date.now()-60000).toISOString()},
    ]){
      save(invalid);
      const h=await harness({reviewerTokenFile:file,reviewEnabled:true});
      try{
        const result=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,body:'Review'});
        assert.match(result.content[0].text,/AUTH_(SCOPE_INVALID|FILE_EXPIRED)/);
        assert.equal(h.requests.length,0);
      }finally{await h.close()}
    }
  }finally{rmSync(dir,{recursive:true,force:true})}
});
test('formal review readback rejects a matching commit ID submitted before the commit existed',async()=>{
  const h=await harness({reviews:[{id:902,user:{login:'reviewer[bot]'},state:'APPROVED',commit_id:SHA,
    submitted_at:new Date(Date.now()-120000).toISOString()}]});
  try{
    const result=await h.call('github_get_pr_reviews',{pr_number:42,expected_sha:SHA});
    assert.equal(result.structuredContent.reviews[0].matches_sha,true);
    assert.equal(result.structuredContent.reviews[0].matches_head,false);
    assert.equal(result.structuredContent.reviews[0].fresh_after_head_commit,false);
  }finally{await h.close()}
});
test('formal review readback accepts a matching approval submitted after the commit existed',async()=>{
  const h=await harness({reviews:[{id:903,user:{login:'multica-zar-i-szlif[bot]'},state:'APPROVED',commit_id:SHA,
    submitted_at:new Date().toISOString()}]});
  try{
    const result=await h.call('github_get_pr_reviews',{pr_number:42,expected_sha:SHA});
    assert.equal(result.structuredContent.reviews[0].matches_sha,true);
    assert.equal(result.structuredContent.reviews[0].matches_head,true);
    assert.equal(result.structuredContent.reviews[0].fresh_after_head_commit,true);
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
      ['github_get_check_runs',{sha:SHA},x=>{
        assert.equal(x.checks[0].conclusion,'success');
        assert.equal(x.checks[0].id,73);
        assert.equal(x.checks[0].head_sha,SHA);
        assert.equal(x.checks[0].app_id,15368);
        assert.equal(x.checks[0].required_integration_id,15368);
      }],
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
test('check-run provenance is complete and paginated for both scoped repositories',async()=>{
  const runs=Array.from({length:101},(_,i)=>({id:i+1,head_sha:SHA,name:`check-${i+1}`,
    status:'completed',conclusion:'success',external_id:`grant-${i+1}`,
    app:{id:15368,slug:'github-actions'},details_url:`https://github.com/example/checks/${i+1}`}));
  for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
    const h=await harness({checkRuns:runs});
    try{
      const result=await h.call('github_get_check_runs',{repo,sha:SHA});
      assert.equal(result.isError,undefined);
      const data=result.structuredContent;
      assert.equal(data.repo,repo);
      assert.equal(data.count,101);
      assert.equal(data.truncated,false);
      assert.equal(data.checks.length,101);
      assert.deepEqual(data.checks[100],{id:101,head_sha:SHA,name:'check-101',status:'completed',
        conclusion:'success',external_id:'grant-101',app_id:15368,app:'github-actions',
        url:'https://github.com/example/checks/101'});
      const pages=h.requests.filter(r=>r.route.endsWith('/check-runs')).map(r=>r.search);
      assert.equal(pages.length,2);
      assert.match(pages[0],/per_page=100/);
      assert.match(pages[1],/page=2/);
    }finally{await h.close()}
  }
});
test('check-run provenance rejects missing IDs, untrusted app IDs and mismatched SHAs',async()=>{
  const base={id:1,head_sha:SHA,name:'PR baseline',status:'completed',conclusion:'success',
    app:{id:15368,slug:'github-actions'}};
  const cases=[
    [{...base,id:null},/CHECKS_INVALID/],
    [{...base,head_sha:'b'.repeat(40)},/CHECKS_SHA_MISMATCH/],
    [{...base,app:{slug:'github-actions'}},/CHECKS_INVALID/],
    [{...base,app:{id:'15368',slug:'github-actions'}},/CHECKS_INVALID/],
    [{...base,app:{id:999,slug:'untrusted-app'}},/CHECKS_APP_MISMATCH/]
  ];
  for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
    for(const [bad,expected] of cases){
      const h=await harness({checkRuns:[bad]});
      try{assert.match((await h.call('github_get_check_runs',{repo,sha:SHA})).content[0].text,expected);}
      finally{await h.close()}
    }
  }
});
test('check-run pagination fails closed when the provider returns an incomplete count',async()=>{
  const runs=Array.from({length:100},(_,i)=>({id:i+1,head_sha:SHA,name:`check-${i+1}`,
    status:'completed',conclusion:'success',app:{id:15368,slug:'github-actions'}}));
  for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
    const h=await harness({checkRuns:runs,checkRunsTotal:101});
    try{
      assert.match((await h.call('github_get_check_runs',{repo,sha:SHA})).content[0].text,/CHECKS_INCOMPLETE/);
      assert.equal(h.requests.filter(r=>r.route.endsWith('/check-runs')).length,2);
    }finally{await h.close()}
  }
});
test('check-run pagination rejects duplicate provider IDs',async()=>{
  const runs=Array.from({length:101},(_,i)=>({id:i+1,head_sha:SHA,name:`check-${i+1}`,
    status:'completed',conclusion:'success',app:{id:15368,slug:'github-actions'}}));
  runs[100].id=100;
  for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
    const h=await harness({checkRuns:runs});
    try{assert.match((await h.call('github_get_check_runs',{repo,sha:SHA})).content[0].text,/CHECKS_INVALID/);}
    finally{await h.close()}
  }
});
test('effective main rules preserve pinned integration IDs and reject missing provenance',async()=>{
  const pinned=[{type:'required_status_checks',parameters:{strict_required_status_checks_policy:true,
    required_status_checks:[{context:'PR baseline',integration_id:15368}]}}];
  for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
    const h=await harness({rulesList:pinned});
    try{
      const result=await h.call('github_get_effective_main_rules',{repo});
      assert.equal(result.isError,undefined);
      assert.equal(result.structuredContent.rules[0].parameters.required_status_checks[0].integration_id,15368);
    }finally{await h.close()}
  }
  for(const context of [
    {context:'PR baseline'},
    {context:'PR baseline',integration_id:'15368'},
    {context:'',integration_id:15368}
  ]){
    for(const repo of [REPO,'jtrtdhrst/zar-i-szlif']){
      const bad=await harness({rulesList:[{type:'required_status_checks',parameters:{required_status_checks:[context]}}]});
      try{assert.match((await bad.call('github_get_effective_main_rules',{repo})).content[0].text,/RULES_PROVENANCE_INVALID/);}
      finally{await bad.close()}
    }
  }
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
