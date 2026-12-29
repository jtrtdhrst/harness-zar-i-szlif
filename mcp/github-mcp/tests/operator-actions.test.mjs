import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeServer } from '../server.mjs';

const REPO='jtrtdhrst/harness-zar-i-szlif';
const SHA='a'.repeat(40),MERGE_SHA='b'.repeat(40),BLOB='c'.repeat(40);
const TREE='d'.repeat(40),NEW_BLOB='e'.repeat(40),NEW_TREE='f'.repeat(40),RACED='1'.repeat(40),ANCESTOR='9'.repeat(40);
const REVIEWER_LOGIN='multica-zar-i-szlif[bot]';
async function harness(config={}){
  const requests=[];
  let branchHead=SHA,prHead=config.prHead??SHA,prState=config.prState??'open',prMerged=false,prDraft=Boolean(config.prDraft);
  const prAuthor=config.prAuthor??'author';
  let prTitle='safe PR',prBody='original body';
  let rerunRequested=false;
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
    }else if(method==='GET'&&route.endsWith('/contents/src/multi.txt')){
      if(config.missingMultiFile){status=404;v={message:'Not Found'};}
      else v={type:'file',encoding:'base64',sha:config.multiBlob??BLOB,size:6,content:Buffer.from('hello\n').toString('base64')};
    }else if(method==='GET'&&route.endsWith('/contents/src/other.txt')){
      status=404;v={message:'Not Found'};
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
      v={number:42,title:prTitle,body:prBody,state:prState,draft:prDraft,node_id:'PR_kwDO12345678',user:{login:prAuthor},head:{ref:'feat/safe',sha:prHead,repo:{full_name:REPO}},
        base:{ref:'main',sha:SHA},merged:prMerged,merge_commit_sha:prMerged?(config.mergeReadbackMismatch?'f'.repeat(40):MERGE_SHA):null,html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    else if(method==='GET'&&route.endsWith('/pulls/42/files'))
      v=[{filename:'src/example.txt',patch:config.longPatch?'x'.repeat(6000):'@@ -1 +1 @@',status:'modified',additions:1,deletions:1}];
    else if(method==='GET'&&route.endsWith('/check-runs'))
      v={total_count:1,check_runs:[{name:'PR baseline',status:'completed',conclusion:'success',app:{id:15368,slug:'github-actions'}}]};
    else if(method==='GET'&&route.endsWith('/commits/'+SHA+'/statuses')){
      if(config.statusesStatus&&config.statusesStatus!==200){status=config.statusesStatus;v={message:'Forbidden'};}
      else v=statuses;
    }
    else if(method==='GET'&&route.endsWith('/actions/runs'))
      v={total_count:1,workflow_runs:[{id:73,head_sha:SHA,name:'CI',status:'completed',conclusion:'success'}]};
    else if(method==='GET'&&route.endsWith('/actions/runs/73'))
      v={id:73,head_sha:SHA,path:config.runPath??'.github/workflows/github-ops-mcp-ci.yml',status:rerunRequested?'in_progress':'completed',
        conclusion:rerunRequested?null:(config.runConclusion??'failure'),run_attempt:rerunRequested?2:1};
    else if(method==='GET'&&route.endsWith('/actions/runs/73/jobs'))
      v={total_count:config.multipleAttempts?2:1,jobs:(config.multipleAttempts?[1,2]:[1]).map(attempt=>({id:73+attempt,run_id:73,run_attempt:attempt,name:'test',status:'completed',conclusion:'failure',html_url:'https://github.com/job/'+(73+attempt),check_run_url:'https://api.github.com/checks/'+(73+attempt),steps:[{name:'npm test',number:1,status:'completed',conclusion:'failure'}]}))};
    else if(method==='GET'&&route.endsWith('/actions/jobs/74'))
      v={id:74,run_id:73,run_attempt:config.jobAttempt??1,name:'test',status:'completed',conclusion:'failure'};
    else if(method==='GET'&&route.endsWith('/actions/jobs/74/logs'))
      return new Response(null,{status:302,headers:{location:'https://logs.blob.core.windows.net/actions/run-73'}});
    else if(method==='GET'&&u.hostname==='logs.blob.core.windows.net')
      return new Response('failed step log\n',{status:200,headers:{'content-type':'text/plain'}});
    else if(method==='GET'&&route.endsWith('/deployments/900'))
      v={id:900,sha:SHA,environment:'production'};
    else if(method==='GET'&&route.endsWith('/deployments'))
      v=[{id:900,sha:SHA,environment:'production'}];
    else if(method==='GET'&&route.endsWith('/deployments/900/statuses'))
      v=[{id:901,state:'success',environment:'production',target_url:'https://example.invalid',created_at:'2026-12-29T12:00:00Z',performed_via_github_app:{id:15368,slug:'github-actions',name:'GitHub Actions'}}];
    else if(method==='GET'&&route.endsWith('/commits'))
      v=[{sha:SHA,commit:{author:{name:'Author',email:'a@example.invalid',date:'2026-12-29T12:00:00Z'},message:'test commit'},html_url:'https://github.com/commit'}];
    else if(method==='GET'&&route.includes('/compare/'))
      v={status:'ahead',ahead_by:1,behind_by:0,total_commits:1,commits:[{sha:SHA,commit:{author:{name:'Author',date:'2026-12-29T12:00:00Z'},message:'test commit'},html_url:'https://github.com/commit'}],files:[{filename:'src/example.txt',status:'modified',additions:1,deletions:1,changes:2,patch:'@@ compare @@'}]};
    else if(method==='GET'&&route.endsWith('/git/trees/'+TREE))
      v={sha:TREE,truncated:false,tree:[{path:'src/example.txt',mode:'100644',type:'blob',sha:BLOB,size:6}]};
    else if(method==='GET'&&route==='/search/code')
      v={total_count:1,incomplete_results:false,items:[{name:'example.txt',path:'src/example.txt',sha:BLOB,html_url:'https://github.com/file',repository:{full_name:REPO}}]};
    else if(method==='POST'&&route.endsWith('/git/refs')){status=201;v={ref:'refs/heads/feat/safe',object:{sha:SHA}};}
    else if(method==='POST'&&route.endsWith('/git/blobs')){status=201;v={sha:NEW_BLOB};}
    else if(method==='POST'&&route.endsWith('/git/trees')){status=201;v={sha:NEW_TREE};}
    else if(method==='POST'&&route.endsWith('/git/commits')){status=201;v={sha:MERGE_SHA};}
    else if(method==='POST'&&route==='/graphql'){
      const graphql=JSON.parse(opts.body),input=graphql.variables?.input;
      if(graphql.query?.includes('viewer { login }')){
        v={data:{viewer:{login:config.reviewerViewerLogin??REVIEWER_LOGIN}}};
      }else if(input?.pullRequestId){
        if(input.pullRequestId!=='PR_kwDO12345678')v={errors:[{message:'Unknown pull request'}]};
        else{
          if(config.simulateDraftRace||config.simulateReadyRace)prHead=RACED;
          if(opts.body.includes('markPullRequestReadyForReview')){
            prDraft=false;v={data:{markPullRequestReadyForReview:{pullRequest:{number:42,isDraft:false}}}};
          }else{
            prDraft=true;v={data:{convertPullRequestToDraft:{pullRequest:{number:42,isDraft:true}}}};
          }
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
      status=201;prHead=config.simulatePRRace?RACED:branchHead;prDraft=JSON.parse(opts.body).draft;prTitle=JSON.parse(opts.body).title;prBody=JSON.parse(opts.body).body;
      v={number:42,head:{sha:prHead,ref:'feat/safe'},base:{ref:'main'},draft:prDraft,html_url:'https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/42'};
    }
    else if(method==='PATCH'&&route.endsWith('/pulls/42')){
      const body=JSON.parse(opts.body);
      if(body.state)prState=body.state;
      if(body.title!==undefined)prTitle=body.title;
      if(body.body!==undefined)prBody=body.body;
      v={number:42,state:prState,title:prTitle,body:prBody};
    }
    else if(method==='POST'&&route.endsWith('/pulls/42/reviews')){
      const body=JSON.parse(opts.body),state={APPROVE:'APPROVED',REQUEST_CHANGES:'CHANGES_REQUESTED',COMMENT:'COMMENTED'}[body.event];
      v={id:987,user:{login:config.reviewResponseLogin??REVIEWER_LOGIN},state,commit_id:body.commit_id,body:body.body,submitted_at:'2026-12-29T12:00:00Z'};
    }
    else if(method==='POST'&&route.endsWith('/actions/runs/73/rerun-failed-jobs')){rerunRequested=true;status=201;v={};}
    else if(method==='PUT'&&route.endsWith('/pulls/42/merge')){
      if(config.mergeStatus&&config.mergeStatus!==200){status=config.mergeStatus;v={message:'Pull request is not mergeable'};}
      else if(config.mergeUnconfirmed){status=200;v={merged:false};}
      else{status=200;prMerged=true;v={merged:true,sha:MERGE_SHA};}
    }
    else throw Error('Unexpected provider route '+method+' '+route+u.search);
    const headers={'content-type':'application/json'};
    if(config.paginated&&method==='GET'&&u.searchParams.get('page')==='1'){
      const next=new URL(url);next.searchParams.set('page','2');
      headers.link=`<${next}>; rel="next"`;
    }
    return new Response(JSON.stringify(v),{status,headers});
  };
  const server=makeServer({callerToken:'test-auth',githubToken:'reader-grant',
    writerToken:'separate-writer-grant',reviewerToken:'separate-reviewer-grant',
    accessVerifier:async token=>token==='owner-access',mergeAllowlist:[REPO+':42@'+SHA],
    fetchImpl:fake,...config});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const uri='http://127.0.0.1:'+server.address().port+'/mcp';
  const call=async(name,params,auth='test-auth')=>{
    const headers={'content-type':'application/json'};
    if(auth==='owner-access')headers['cf-access-jwt-assertion']='owner-access';else headers.authorization=`Bearer ${auth}`;
    const r=await fetch(uri,{method:'POST',headers,
      body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:{repo:REPO,...params}}})});
    assert.equal(r.status,200);
    return (await r.json()).result;
  };
  const close=()=>new Promise(r=>server.close(r));
  return {call,requests,close,uri};
}
test('thirty-nine live MCP tools have unique per-tool schemas and no legacy workflow dispatch',async()=>{
  const h=await harness();
  try{
    const r=await fetch(h.uri,{method:'POST',headers:{authorization:'Bearer test-auth','content-type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list'})});
    const tools=(await r.json()).result.tools;
    assert.equal(tools.length,39);
    assert.equal(new Set(tools.map(t=>t.name)).size,tools.length,'tool names are unique');
    for(const name of ['github_close_pull_request','github_mark_pr_ready_for_review','github_delete_file','github_commit_files',
      'github_compare_refs','github_list_tree','github_update_pull_request','github_submit_pr_review','github_get_deployment_statuses',
      'github_get_workflow_jobs','github_get_job_logs','github_rerun_failed_jobs','github_list_commits','github_search_code'])
      assert.ok(tools.some(t=>t.name===name),name);
    assert.equal(tools.some(t=>t.name==='github_dispatch_workflow'),false);
    assert.equal(tools.some(t=>/auto_merge|enable_auto/i.test(t.name)),false);
    const f=tools.find(t=>t.name==='github_commit_file');
    assert.deepEqual(f.inputSchema.required,['repo','branch','path','content','commit_message','expected_sha']);
    assert.equal(f.inputSchema.properties.blob_sha.pattern,'^[a-f0-9]{40}$');
    const del=tools.find(t=>t.name==='github_delete_branch');
    assert.deepEqual(del.inputSchema.required,['repo','branch','expected_sha']);
    const branch=tools.find(t=>t.name==='github_get_branch');
    assert.deepEqual(Object.keys(branch.inputSchema.properties).sort(),['branch','repo']);
    const create=tools.find(t=>t.name==='github_create_pull_request');
    assert.equal(create.inputSchema.properties.draft.type,'boolean');
    assert.deepEqual(create.inputSchema.required,['repo','head','expected_sha','title']);
    const batch=tools.find(t=>t.name==='github_commit_files');
    assert.equal(batch.inputSchema.properties.files.items.properties.action.enum.includes('delete'),true);
    const merge=tools.find(t=>t.name==='github_merge_pull_request');
    assert.deepEqual(merge.inputSchema.properties.merge_method.enum,['squash','merge','rebase']);
    const bad=await h.call('github_repo_info',{unexpected:'ignored'});
    assert.match(bad.content[0].text,/ARGUMENT_UNKNOWN/);
    assert.equal(h.requests.length,0,'schema rejection causes no provider traffic');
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
test('new read tools expose deployment, compare, tree, commit, search and job evidence safely',async()=>{
  const h=await harness();
  try{
    const calls=[
      ['github_get_deployment_statuses',{deployment_id:900,expected_sha:SHA},x=>{
        assert.equal(x.statuses[0].state,'success');assert.equal(x.statuses[0].performed_via_github_app.id,15368);
      }],
      ['github_get_workflow_jobs',{run_id:73,expected_sha:SHA},x=>assert.equal(x.jobs[0].id,74)],
      ['github_get_job_logs',{job_id:74,expected_sha:SHA,max_bytes:10},x=>{
        assert.equal(x.truncated,true);assert.equal(x.bytes,10);assert.equal(x.log,'failed ste');
      }],
      ['github_get_job_logs',{job_id:74,expected_sha:SHA,max_bytes:16},x=>{
        assert.equal(x.truncated,false);assert.equal(x.bytes,16);assert.equal(x.log,'failed step log\n');
      }],
      ['github_list_commits',{sha:SHA,path:'src/example.txt'},x=>assert.equal(x.commits[0].sha,SHA)],
      ['github_compare_refs',{base:'main',head:SHA},x=>{
        assert.equal(x.ahead_by,1);assert.equal(x.files[0].path,'src/example.txt');
      }],
      ['github_list_tree',{tree_sha:TREE,recursive:true},x=>assert.equal(x.tree[0].path,'src/example.txt')],
      ['github_search_code',{query:'example'},x=>assert.equal(x.results[0].repository,REPO)],
      ['github_get_check_runs',{sha:SHA},x=>assert.equal(x.checks[0].app_id,15368)]
    ];
    for(const [name,args,verify] of calls){
      const out=await h.call(name,args);
      assert.equal(out.isError,undefined,name+': '+JSON.stringify(out));
      verify(out.structuredContent);
    }
    const fullFinalPage=await h.call('github_list_commits',{sha:SHA,per_page:1});
    assert.equal(fullFinalPage.structuredContent.truncated,false);
    assert.equal(fullFinalPage.structuredContent.next_page,null);
    assert.equal(fullFinalPage.structuredContent.full_page_without_next_link,true);
    const external=h.requests.find(r=>r.route==='/actions/run-73');
    assert.ok(external);assert.equal(external.auth,undefined,'signed log download never receives GitHub bearer');
    const denied=await h.call('github_search_code',{query:'secret repo:someone/else'});
    assert.match(denied.content[0].text,/SEARCH_SCOPE_DENIED/);
  }finally{await h.close()}
});
test('branch, PR and file pagination expose next-page and patch truncation clearly',async()=>{
  const h=await harness({paginated:true,longPatch:true});
  try{
    const branches=await h.call('github_list_branches',{page:1,per_page:1});
    assert.equal(branches.structuredContent.truncated,true);assert.equal(branches.structuredContent.next_page,2);
    const prs=await h.call('github_list_pull_requests',{state:'open',page:1,per_page:1});
    assert.equal(prs.structuredContent.truncated,true);assert.equal(prs.structuredContent.next_page,2);
    const files=await h.call('github_get_pr_files',{pr_number:42,page:1,per_page:1});
    assert.equal(files.structuredContent.truncated,true);assert.equal(files.structuredContent.next_page,2);
    assert.equal(files.structuredContent.files[0].patch_truncated,true);
    assert.equal(files.structuredContent.files[0].patch.length,5000);
  }finally{await h.close()}
});
test('workflow jobs and logs preserve per-attempt provenance',async()=>{
  const h=await harness({multipleAttempts:true,jobAttempt:1});
  try{
    const jobs=await h.call('github_get_workflow_jobs',{run_id:73,expected_sha:SHA,filter:'all'});
    assert.deepEqual(jobs.structuredContent.jobs.map(j=>j.run_attempt),[1,2]);
    const logs=await h.call('github_get_job_logs',{job_id:74,expected_sha:SHA,max_bytes:100});
    assert.equal(logs.structuredContent.job_run_attempt,1);
    assert.equal(logs.structuredContent.run_attempt,1);
  }finally{await h.close()}
});
test('all new write actions are unavailable before flag and writer credential checks',async()=>{
  const h=await harness({writesEnabled:false});
  try{
    for(const [name,args] of [
      ['github_create_branch',{branch:'feat/safe',expected_sha:SHA}],
      ['github_commit_file',{branch:'feat/safe',path:'src/example.txt',content:'ok',commit_message:'Update',expected_sha:SHA}],
      ['github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'PR'}],
      ['github_delete_file',{branch:'feat/safe',path:'src/example.txt',blob_sha:BLOB,commit_message:'Delete',expected_sha:SHA}],
      ['github_commit_files',{branch:'feat/safe',expected_sha:SHA,commit_message:'Batch',files:[{path:'src/other.txt',action:'create',content:'ok'}]}],
      ['github_close_pull_request',{pr_number:42,expected_sha:SHA}],
      ['github_update_pull_request',{pr_number:42,expected_sha:SHA,title:'Update'}],
      ['github_merge_pull_request',{pr_number:42,expected_sha:SHA}]
    ]){
      const result=await h.call(name,args);
      assert.match(result.content[0].text,/WRITE_DISABLED/,name);
    }
    const ready=await h.call('github_mark_pr_ready_for_review',{pr_number:42,expected_sha:SHA},'owner-access');
    assert.match(ready.content[0].text,/WRITE_DISABLED/);
    const review=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'COMMENT',body:'Review'},'owner-access');
    assert.match(review.content[0].text,/WRITE_DISABLED/);
    const rerun=await h.call('github_rerun_failed_jobs',{run_id:73,expected_sha:SHA});
    assert.match(rerun.content[0].text,/WRITE_DISABLED/);
    assert.equal(h.requests.length,0);
  }finally{await h.close()}
});
test('atomic multi-file commit applies updates, creates and deletes in one tree/commit/CAS',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_commit_files',{branch:'feat/safe',expected_sha:SHA,commit_message:'feat: atomic batch',files:[
      {path:'src/example.txt',action:'update',blob_sha:BLOB,content:'updated'},
      {path:'src/other.txt',action:'create',content:'created'},
      {path:'src/multi.txt',action:'delete',blob_sha:BLOB}
    ]});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.committed,true);
    const writes=h.requests.filter(r=>r.method==='POST');
    assert.equal(writes.filter(r=>r.route.endsWith('/git/blobs')).length,2);
    assert.equal(writes.filter(r=>r.route.endsWith('/git/trees')).length,1);
    assert.equal(writes.filter(r=>r.route.endsWith('/git/commits')).length,1);
    const cas=writes.find(r=>r.route==='/graphql');
    assert.equal(cas.body.variables.input.refUpdates[0].beforeOid,SHA);
    const tree=writes.find(r=>r.route.endsWith('/git/trees'));
    assert.equal(tree.body.tree.length,3);
    assert.deepEqual(tree.body.tree.find(e=>e.path==='src/multi.txt'),{path:'src/multi.txt',mode:'100644',type:'blob',sha:null});
    assert.equal(out.structuredContent.files.length,3);
  }finally{await h.close()}
});
test('file delete is a CAS tree deletion and multi-file batch rejects stale blobs without partial ref update',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const deleted=await h.call('github_delete_file',{branch:'feat/safe',path:'src/multi.txt',blob_sha:BLOB,expected_sha:SHA,commit_message:'chore: delete file'});
    assert.equal(deleted.structuredContent.deleted,true);
    const tree=h.requests.find(r=>r.method==='POST'&&r.route.endsWith('/git/trees'));
    assert.deepEqual(tree.body.tree,[{path:'src/multi.txt',mode:'100644',type:'blob',sha:null}]);
  }finally{await h.close()}
  const stale=await harness({writesEnabled:true,multiBlob:'e'.repeat(40)});
  try{
    const out=await stale.call('github_commit_files',{branch:'feat/safe',expected_sha:SHA,commit_message:'must be atomic',files:[
      {path:'src/other.txt',action:'create',content:'create'},
      {path:'src/multi.txt',action:'delete',blob_sha:BLOB}
    ]});
    assert.match(out.content[0].text,/BLOB_STALE/);
    assert.equal(stale.requests.some(r=>r.route==='/graphql'),false,'bad blob prevents any ref update');
  }finally{await stale.close()}
  const race=await harness({writesEnabled:true,simulateBranchRace:true});
  try{
    const out=await race.call('github_commit_files',{branch:'feat/safe',expected_sha:SHA,commit_message:'racing batch',files:[
      {path:'src/other.txt',action:'create',content:'create'}
    ]});
    assert.match(out.content[0].text,/STALE_SHA/);
    assert.equal(race.requests.find(r=>r.route==='/graphql').body.variables.input.refUpdates[0].beforeOid,SHA);
  }finally{await race.close()}
});
test('operator exact SHA, safe refs and grant checks reject writes before provider mutations',async()=>{
  const h=await harness({writesEnabled:true,mergeAllowlist:[]});
  try{
    const cases=[
      ['github_create_branch',{branch:'main',expected_sha:SHA},/BRANCH_DENIED/],
      ['github_create_branch',{branch:'feat/safe',expected_sha:MERGE_SHA},/STALE_SHA/],
      ['github_commit_file',{branch:'main',path:'src/example.txt',content:'ok',commit_message:'Update',expected_sha:SHA},/BRANCH_DENIED/],
      ['github_create_pull_request',{head:'feat/safe',base:'prod',expected_sha:SHA,title:'PR'},/BASE_DENIED/],
      ['github_merge_pull_request',{pr_number:42,expected_sha:SHA,merge_method:'octopus'},/ARGUMENT_INVALID/]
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
test('merge calls native GitHub API with exact SHA and accepts no extra MCP gates',async()=>{
  const h=await harness({writesEnabled:true,mergeAllowlist:[],statuses:[],reviews:[],rules:[]});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.equal(out.structuredContent.merged,true);
    assert.equal(out.structuredContent.head_sha,SHA);
    assert.equal(out.structuredContent.method,'squash');
    const puts=h.requests.filter(r=>r.method==='PUT');
    assert.equal(puts.length,1);
    assert.equal(puts[0].auth,'Bearer separate-writer-grant');
    assert.deepEqual(puts[0].body,{sha:SHA,merge_method:'squash'});
    assert.equal(h.requests.some(r=>r.route.endsWith('/rules/branches/main')||r.route.includes('/reviews')||r.route.includes('/statuses')),false,'no redundant approval/COO gate reads');
  }finally{await h.close()}
});
test('merge still respects the draft HOLD and stale exact-head checks',async()=>{
  for(const [opt,code] of [[{prDraft:true},/MERGE_PR_DRAFT/],[{prHead:'b'.repeat(40)},/STALE_SHA/],[{prState:'closed'},/STALE_SHA/]]){
    const h=await harness({writesEnabled:true,mergeAllowlist:[],...opt});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.match(out.content[0].text,code);
      assert.equal(h.requests.some(r=>r.method==='PUT'),false);
    }finally{await h.close()}
  }
});
test('merge verifies GitHub confirmation and exact merge readback',async()=>{
  for(const [opt,code] of [[{mergeUnconfirmed:true},/MERGE_UNCONFIRMED/],[{mergeReadbackMismatch:true},/MERGE_READBACK_MISMATCH/]]){
    const h=await harness({writesEnabled:true,mergeAllowlist:[],...opt});
    try{
      const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
      assert.equal(out.isError,true,JSON.stringify(opt));
      assert.match(out.content[0].text,code);
      assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
      assert.equal(h.requests.some(r=>r.route.endsWith('/rules/branches/main')||r.route.includes('/reviews')||r.route.includes('/statuses')),false);
    }finally{await h.close()}
  }
});
test('merge propagates native GitHub protection refusal without a local bypass',async()=>{
  const h=await harness({writesEnabled:true,mergeAllowlist:[],mergeStatus:405});
  try{
    const out=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,true);
    assert.match(out.content[0].text,/GITHUB_HTTP_405/);
    assert.equal(h.requests.filter(r=>r.method==='PUT').length,1);
    assert.equal(h.requests.some(r=>r.route.endsWith('/rules/branches/main')),false);
  }finally{await h.close()}
});
test('merge validates method and remains behind write gate',async()=>{
  const h=await harness({writesEnabled:true,mergeAllowlist:[]});
  try{
    const bad=await h.call('github_merge_pull_request',{pr_number:42,expected_sha:SHA,merge_method:'octopus'});
    assert.match(bad.content[0].text,/ARGUMENT_INVALID/);
    assert.equal(h.requests.length,0);
  }finally{await h.close()}
});
test('PR lifecycle keeps creation draft by default and gates ready transition behind owner Access',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const created=await h.call('github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'lifecycle'});
    assert.equal(created.structuredContent.draft,true);
    const readyDenied=await h.call('github_mark_pr_ready_for_review',{pr_number:42,expected_sha:SHA});
    assert.match(readyDenied.content[0].text,/OWNER_ACCESS_REQUIRED/);
    assert.equal(h.requests.some(r=>r.route==='/graphql'&&r.body?.query?.includes('markPullRequestReadyForReview')),false);
    const ready=await h.call('github_mark_pr_ready_for_review',{pr_number:42,expected_sha:SHA},'owner-access');
    assert.equal(ready.structuredContent.draft,false);
    assert.equal(h.requests.find(r=>r.route==='/graphql'&&r.body?.query?.includes('markPullRequestReadyForReview')).auth,'Bearer separate-writer-grant');
    const updated=await h.call('github_update_pull_request',{pr_number:42,expected_sha:SHA,title:'updated title',body:'updated body'});
    assert.equal(updated.structuredContent.title,'updated title');assert.equal(updated.structuredContent.body,'updated body');
    const closed=await h.call('github_close_pull_request',{pr_number:42,expected_sha:SHA});
    assert.deepEqual({closed:closed.structuredContent.closed,changed:closed.structuredContent.changed},{closed:true,changed:true});
    assert.equal(h.requests.filter(r=>r.method==='PATCH'&&r.route.endsWith('/pulls/42')).length,2);
  }finally{await h.close()}
});
test('ready transition restores draft HOLD if the exact head changes during mutation',async()=>{
  const h=await harness({writesEnabled:true,prDraft:true,simulateReadyRace:true});
  try{
    const out=await h.call('github_mark_pr_ready_for_review',{pr_number:42,expected_sha:SHA},'owner-access');
    assert.match(out.content[0].text,/READY_READBACK_MISMATCH/);
    const gql=h.requests.filter(r=>r.route==='/graphql');
    assert.equal(gql.length,2,'one ready attempt and one compensating draft transition');
    assert.equal(gql[0].body.query.includes('markPullRequestReadyForReview'),true);
    assert.equal(gql[1].body.query.includes('convertPullRequestToDraft'),true);
  }finally{await h.close()}
});
test('ready pull-request creation requires owner Access while draft creation is the safe default',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const denied=await h.call('github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'ready',draft:false});
    assert.match(denied.content[0].text,/OWNER_ACCESS_REQUIRED/);
    assert.equal(h.requests.length,0);
    const ready=await h.call('github_create_pull_request',{head:'feat/safe',expected_sha:SHA,title:'ready',draft:false},'owner-access');
    assert.equal(ready.structuredContent.draft,false);
    const post=h.requests.find(r=>r.method==='POST'&&r.route.endsWith('/pulls'));
    assert.equal(post.body.draft,false);
  }finally{await h.close()}
});
test('formal review verifies the separate App viewer before POST and rejects author self-approval',async()=>{
  const h=await harness({writesEnabled:true,prDraft:false});
  try{
    const denied=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'APPROVE',body:'Reviewed exact head'});
    assert.match(denied.content[0].text,/OWNER_ACCESS_REQUIRED/);
    const submitted=await h.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'APPROVE',body:'Reviewed exact head'},'owner-access');
    assert.equal(submitted.structuredContent.submitted,true);
    assert.equal(submitted.structuredContent.reviewer,REVIEWER_LOGIN);
    assert.equal(submitted.structuredContent.matches_head,true);
    const request=h.requests.find(r=>r.method==='POST'&&r.route.endsWith('/pulls/42/reviews'));
    assert.equal(request.auth,'Bearer separate-reviewer-grant');
    assert.deepEqual(request.body,{commit_id:SHA,event:'APPROVE',body:'Reviewed exact head'});
    const identity=h.requests.find(r=>r.route==='/graphql'&&r.body?.query?.includes('viewer { login }'));
    assert.equal(identity.auth,'Bearer separate-reviewer-grant');
    assert.ok(h.requests.indexOf(identity)<h.requests.indexOf(request),'identity is checked before a review is submitted');
  }finally{await h.close()}
  const self=await harness({writesEnabled:true,prDraft:false,prAuthor:REVIEWER_LOGIN});
  try{
    const out=await self.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'APPROVE'},'owner-access');
    assert.match(out.content[0].text,/REVIEW_SELF_APPROVAL/);
    assert.equal(self.requests.some(r=>r.method==='POST'&&r.route.endsWith('/pulls/42/reviews')),false);
  }finally{await self.close()}
  const wrongIdentity=await harness({writesEnabled:true,prDraft:false,reviewerViewerLogin:'coolify-zar-i-szlif[bot]'});
  try{
    const out=await wrongIdentity.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'APPROVE'},'owner-access');
    assert.match(out.content[0].text,/REVIEWER_IDENTITY_MISMATCH/);
    assert.equal(wrongIdentity.requests.some(r=>r.method==='POST'&&r.route.endsWith('/pulls/42/reviews')),false);
  }finally{await wrongIdentity.close()}
  const noReviewer=await harness({writesEnabled:true,prDraft:false,reviewerToken:''});
  try{
    const out=await noReviewer.call('github_submit_pr_review',{pr_number:42,expected_sha:SHA,event:'COMMENT',body:'Needs review'},'owner-access');
    assert.match(out.content[0].text,/REVIEWER_CREDENTIAL_MISSING/);
    assert.equal(noReviewer.requests.some(r=>r.method==='POST'&&r.route.endsWith('/pulls/42/reviews')),false);
  }finally{await noReviewer.close()}
});
test('rerun failed jobs is exact-SHA, failure-only and workflow-allowlisted',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_rerun_failed_jobs',{run_id:73,expected_sha:SHA});
    assert.equal(out.structuredContent.rerun_requested,true);
    assert.equal(out.structuredContent.run_attempt_after,2);
    const post=h.requests.find(r=>r.method==='POST'&&r.route.endsWith('/rerun-failed-jobs'));
    assert.equal(post.auth,'Bearer separate-writer-grant');
  }finally{await h.close()}
  for(const [config,expected] of [[{runPath:'.github/workflows/deploy.yml'},/WORKFLOW_DENIED/],[{runPath:'deploy/github-ops-mcp-ci.yml'},/WORKFLOW_DENIED/],[{runConclusion:'success'},/RUN_NOT_RERUNNABLE/]]){
    const h=await harness({writesEnabled:true,...config});
    try{
      const out=await h.call('github_rerun_failed_jobs',{run_id:73,expected_sha:SHA});
      assert.match(out.content[0].text,expected);
      assert.equal(h.requests.some(r=>r.method==='POST'&&r.route.endsWith('/rerun-failed-jobs')),false);
    }finally{await h.close()}
  }
  const product=await harness({writesEnabled:true});
  try{
    const out=await product.call('github_rerun_failed_jobs',{repo:'jtrtdhrst/zar-i-szlif',run_id:73,expected_sha:SHA});
    assert.match(out.content[0].text,/WORKFLOW_REPO_DENIED/);
    assert.equal(product.requests.some(r=>r.method==='POST'&&r.route.endsWith('/rerun-failed-jobs')),false);
  }finally{await product.close()}
});
test('draft hold projection converts an exact-head PR once and blocks a later merge',async()=>{
  const h=await harness({writesEnabled:true});
  try{
    const out=await h.call('github_convert_pr_to_draft',{pr_number:42,expected_sha:SHA});
    assert.equal(out.isError,undefined,JSON.stringify(out));
    assert.deepEqual(out.structuredContent,{repo:REPO,number:42,head_sha:SHA,draft:true,changed:true});
    const mutation=h.requests.filter(r=>r.method==='POST'&&r.route==='/graphql');
    assert.equal(mutation.length,1);
    assert.equal(mutation[0].auth,'Bearer separate-writer-grant');
    assert.equal(mutation[0].body.variables.input.pullRequestId,'PR_kwDO12345678');
    // The draft is the structured HOLD and alone blocks merge.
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
