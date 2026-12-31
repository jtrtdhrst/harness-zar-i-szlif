export const PAGE_META=Symbol('github-pagination');
const SHA=/^[a-f0-9]{40}$/i;
const error=(code,message)=>Object.assign(new Error(message),{code});

export function createToolCatalog(REPOS,SHA){
  const TOOL_REPOS=[...REPOS,'miloszspyrka-code/harness-zar-i-szlif','miloszspyrka-code/zar-i-szlif'];
  const field = (type, extra={}) => ({type,...extra});
  const tool = (name, description, properties={}, required=[]) => ({
    name, description,
    inputSchema:{type:'object',properties:{repo:field('string',{enum:TOOL_REPOS}),...properties},
      required:['repo',...required],additionalProperties:false}
  });
  const pageFields={
    page:field('integer',{minimum:1,maximum:1000}),
    per_page:field('integer',{minimum:1,maximum:100})
  };
  const prNumber={pr_number:field('integer',{minimum:1})};
  const exactHead={expected_sha:field('string',{pattern:SHA.source})};
  const refFields={branch:field('string',{minLength:1,maxLength:121})};
  const TOOLS = [
    tool('github_repo_info','Read current GitHub repository metadata'),
    tool('github_diagnose_access','Identify the GitHub token and probe effective read access without making writes'),
    tool('github_get_rulesets','Read rulesets; report GitHub plan/permission denials'),
    tool('github_get_effective_main_rules','Read effective GitHub rules for main; no policy changes'),
    tool('github_list_environments','Read deployment environment names and protection policies, never secrets'),
    tool('github_get_pr_reviews','Read formal review submissions for the exact PR head; not an approval decision',{...prNumber,...exactHead},['pr_number','expected_sha']),
    tool('github_get_actions_permissions','Read Actions permissions; report missing app permission'),
    tool('github_get_branch_protection','Read main branch protection; report missing administration permission'),
    tool('github_get_deployments','Read deployments for one exact source commit with bounded pagination',{sha:field('string',{pattern:SHA.source}),...pageFields},['sha']),
    tool('github_get_deployment_statuses','Read deployment status history bound to the deployment source SHA',{deployment_id:field('integer',{minimum:1}),...exactHead,...pageFields},['deployment_id','expected_sha']),
    tool('github_preview_branch_delete','Verify branch SHA, protection and merge status; no write',{...refFields,...exactHead},['branch','expected_sha']),
    tool('github_delete_merged_branch','Delete one merged-PR branch with a git protocol expected-SHA lease (CAS)',{...refFields,...exactHead},['branch','expected_sha']),
    tool('github_delete_branch','Delete one non-default unprotected branch with an expected-SHA git lease (CAS)',{...refFields,...exactHead},['branch','expected_sha']),
    tool('github_cancel_workflow_run','Cancel an allowlisted in-flight run at its verified SHA',{run_id:field('integer',{minimum:1}),...exactHead},['run_id','expected_sha']),
    tool('github_get_file','Read exact repo source file and its Git blob SHA',{path:field('string',{minLength:1,maxLength:240}),...refFields},['path']),
    tool('github_get_branch','Read branch SHA and protection state',refFields,['branch']),
    tool('github_list_branches','List branches with explicit page/per_page and truncation signal',pageFields),
    tool('github_list_pull_requests','List pull requests with explicit page/per_page and truncation signal',{state:field('string',{enum:['open','closed','all']}),...pageFields}),
    tool('github_get_pull_request','Read PR head/base SHAs and merge state',{...prNumber,expected_sha:field('string',{pattern:SHA.source})},['pr_number']),
    tool('github_get_pr_files','Read one page of PR changed files and bounded diff patches',{...prNumber,...pageFields},['pr_number']),
    tool('github_get_check_runs','Read exact-SHA CI checks, conclusions and GitHub App provenance',{sha:field('string',{pattern:SHA.source}),...pageFields},['sha']),
    tool('github_get_workflow_runs','Read exact-SHA GitHub Actions runs',{sha:field('string',{pattern:SHA.source}),...pageFields},['sha']),
    tool('github_get_workflow_jobs','Read jobs for one exact-SHA workflow run',{run_id:field('integer',{minimum:1}),...exactHead,filter:field('string',{enum:['latest','all']}),...pageFields},['run_id','expected_sha']),
    tool('github_get_job_logs','Read bounded text logs for a job bound to its workflow run SHA',{job_id:field('integer',{minimum:1}),...exactHead,max_bytes:field('integer',{minimum:1,maximum:262144})},['job_id','expected_sha']),
    tool('github_rerun_failed_jobs','Rerun failed jobs only for an allowlisted exact-SHA workflow run (write gate)',{run_id:field('integer',{minimum:1}),...exactHead},['run_id','expected_sha']),
    tool('github_list_commits','List commits for a verified ref with bounded pagination',{sha:field('string',{minLength:1,maxLength:121}),path:field('string',{minLength:1,maxLength:240}),author:field('string',{minLength:1,maxLength:100}),since:field('string',{minLength:1,maxLength:64}),until:field('string',{minLength:1,maxLength:64}),...pageFields}),
    tool('github_search_code','Search indexed code in this repository; returns GitHub search incompleteness and pagination',{query:field('string',{minLength:1,maxLength:200}),...pageFields},['query']),
    tool('github_compare_refs','Compare two repository refs using GitHub compare API',{base:field('string',{minLength:1,maxLength:121}),head:field('string',{minLength:1,maxLength:121}),...pageFields},['base','head']),
    tool('github_list_tree','Read an exact Git tree SHA; recursive response includes GitHub truncation metadata',{tree_sha:field('string',{pattern:SHA.source}),recursive:field('boolean')},['tree_sha']),
    tool('github_create_branch','Create feature branch from verified current main SHA (write gate)',{...refFields,...exactHead},['branch','expected_sha']),
    tool('github_commit_file','Commit one file to verified unprotected branch with blob CAS (write gate)',{...refFields,path:field('string',{minLength:1,maxLength:240}),content:field('string',{maxLength:131072}),commit_message:field('string',{minLength:1,maxLength:256}),...exactHead,blob_sha:field('string',{pattern:SHA.source})},['branch','path','content','commit_message','expected_sha']),
    tool('github_delete_file','Delete one exact-blob file using immutable Git objects and an atomic branch SHA lease (write gate)',{...refFields,path:field('string',{minLength:1,maxLength:240}),blob_sha:field('string',{pattern:SHA.source}),commit_message:field('string',{minLength:1,maxLength:256}),...exactHead},['branch','path','blob_sha','commit_message','expected_sha']),
    tool('github_commit_files','Atomically apply a bounded batch of file creations, updates and deletions in one CAS commit (write gate)',{
      ...refFields,...exactHead,commit_message:field('string',{minLength:1,maxLength:256}),
      files:field('array',{minItems:1,maxItems:100,items:{type:'object',properties:{
        path:field('string',{minLength:1,maxLength:240}),action:field('string',{enum:['create','update','delete']}),
        content:field('string',{maxLength:131072}),blob_sha:field('string',{pattern:SHA.source})
      },required:['path','action'],additionalProperties:false}})
    },['branch','expected_sha','commit_message','files']),
    tool('github_create_pull_request','Open a PR against main from a verified feature branch SHA; defaults to draft (write gate)',{
      head:field('string',{minLength:1,maxLength:121}),...exactHead,title:field('string',{minLength:1,maxLength:200}),
      body:field('string',{maxLength:30000}),base:field('string',{maxLength:121}),draft:field('boolean')
    },['head','expected_sha','title']),
    tool('github_merge_pull_request','Squash an exact-head PR after verifying native rules and checks; optional verified Harness PR-only bypass',{...prNumber,...exactHead,use_repository_bypass:field('boolean')},['pr_number','expected_sha']),
    tool('github_update_pull_request','Update only title/body on an exact-head open same-repository PR',{...prNumber,...exactHead,title:field('string',{minLength:1,maxLength:200}),body:field('string',{maxLength:30000})},['pr_number','expected_sha']),
    tool('github_close_pull_request','Close an exact-head open PR without merging; already-closed PR is idempotent (write gate)',{...prNumber,...exactHead},['pr_number','expected_sha']),
    tool('github_convert_pr_to_draft','Convert an exact-head open PR to draft; native HOLD (write gate)',{...prNumber,...exactHead},['pr_number','expected_sha'])
  ];


  return TOOLS;
}

export const EXTENSION_TOOL_NAMES=new Set(['github_get_deployment_statuses', 'github_get_workflow_jobs', 'github_get_job_logs', 'github_list_commits', 'github_compare_refs', 'github_list_tree', 'github_search_code', 'github_rerun_failed_jobs', 'github_delete_file', 'github_commit_files', 'github_create_pull_request', 'github_merge_pull_request', 'github_close_pull_request', 'github_update_pull_request'] );

export async function executeExtension(name,p,d){
  const {repo,root,api,writerApi,fetchImpl,readGithubToken,ensureWrite,
    ensureBranchWritable,assertSHA,assertPRNumber,assertFilePath,assertMessage,
    assertReadRef,writerGraphql,writerGraphqlRequest,
    writesEnabled,rerunWorkflows,listPulls}=d;
  const branchQ=branch=>branch.split('/').map(encodeURIComponent).join('/');
  const pagination=(page=1,perPage=100)=>{
    if(!Number.isSafeInteger(page)||page<1||page>1000)throw Object.assign(new Error('Page must be an integer from 1 to 1000'),{code:'PAGE_INVALID'});
    if(!Number.isSafeInteger(perPage)||perPage<1||perPage>100)throw Object.assign(new Error('per_page must be an integer from 1 to 100'),{code:'PER_PAGE_INVALID'});
    return {page,perPage};
  };
  const paginationInfo=(value,page,perPage,count)=>{
    const next=value?.[PAGE_META]?.nextPage??null;
    return {page,per_page:perPage,count,truncated:next!==null,next_page:next,
      full_page_without_next_link:count===perPage&&next===null};
  };
  const contentsUrl=(root,path,ref)=>`${root}/contents/${assertFilePath(path).split('/').map(encodeURIComponent).join('/')}${ref?`?ref=${encodeURIComponent(ref)}`:''}`;
  async function atomicFileCommit(repo,branch,expectedSha,commitMessage,changes){
    const current=await api('GET',`${rootPath(repo)}/branches/${branchQ(branch)}`);
    if(current.commit?.sha?.toLowerCase()!==expectedSha)throw error('STALE_SHA','Branch moved before atomic file commit');
    if(current.protected)throw error('PROTECTED','Protected branch is not writable');
    const root=rootPath(repo),base=await api('GET',`${root}/git/commits/${expectedSha}`);
    if(!SHA.test(base.tree?.sha||''))throw error('BASE_TREE_INVALID','Commit has no valid tree');
    const treeEntries=[],results=[];
    let contentBytes=0;
    for(const change of changes){
      const path=assertFilePath(change.path);
      let existing=null;
      try{existing=await api('GET',contentsUrl(root,path,expectedSha));}
      catch(e){if(e.code!=='GITHUB_HTTP_404')throw e;}
      if(existing&&(existing.type!=='file'||!SHA.test(existing.sha||'')))throw error('FILE_INVALID','Existing target is not a regular file');
      const action=change.action;
      if(action==='create'){
        if(existing)throw error('FILE_EXISTS',`Target already exists: ${path}`);
        if(change.blob_sha!==undefined)throw error('BLOB_SHA_INVALID','Create operations must not include blob_sha');
      }else if(action==='update'||action==='delete'){
        if(!existing)throw error('FILE_MISSING',`Target does not exist: ${path}`);
        if(typeof change.blob_sha!=='string'||!SHA.test(change.blob_sha)||change.blob_sha.toLowerCase()!==existing.sha.toLowerCase())
          throw error('BLOB_STALE',`Exact current blob SHA required for ${path}`);
      }else throw error('FILE_ACTION_INVALID','File action must be create, update or delete');
      if(action==='delete'){
        if(change.content!==undefined)throw error('FILE_ACTION_INVALID','Delete operation cannot include content');
        treeEntries.push({path,mode:'100644',type:'blob',sha:null});
        results.push({path,action,previous_blob_sha:existing.sha});
        continue;
      }
      if(typeof change.content!=='string')throw error('FILE_CONTENT_INVALID',`Content is required for ${action}: ${path}`);
      contentBytes+=Buffer.byteLength(change.content,'utf8');
      if(contentBytes>49152)throw error('FILE_BATCH_TOO_LARGE','Combined UTF-8 file content must not exceed 49152 bytes');
      const blob=await writerApi('POST',`${root}/git/blobs`,{content:change.content,encoding:'utf-8'});
      if(!SHA.test(blob.sha||''))throw error('BLOB_CREATE_INVALID','GitHub returned no blob SHA');
      treeEntries.push({path,mode:'100644',type:'blob',sha:blob.sha});
      results.push({path,action,blob_sha:blob.sha,previous_blob_sha:existing?.sha??null});
    }
    const tree=await writerApi('POST',`${root}/git/trees`,{base_tree:base.tree.sha,tree:treeEntries});
    if(!SHA.test(tree.sha||''))throw error('TREE_CREATE_INVALID','GitHub returned no tree SHA');
    const commit=await writerApi('POST',`${root}/git/commits`,{message:commitMessage,tree:tree.sha,parents:[expectedSha]});
    if(!SHA.test(commit.sha||''))throw error('COMMIT_CREATE_INVALID','GitHub returned no commit SHA');
    const identity=await api('GET',root);
    if(identity.full_name!==repo||typeof identity.node_id!=='string'||!/^[A-Za-z0-9_=-]{8,256}$/.test(identity.node_id))
      throw error('REPO_IDENTITY_INVALID','Cannot bind atomic ref update to verified repository');
    await writerGraphql({repositoryId:identity.node_id,clientMutationId:'bgh-'+commit.sha,
      refUpdates:[{name:'refs/heads/'+branch,beforeOid:expectedSha,afterOid:commit.sha,force:false}]});
    const readback=await api('GET',`${root}/branches/${branchQ(branch)}`);
    if(readback.commit?.sha?.toLowerCase()!==commit.sha.toLowerCase())
      throw error('BRANCH_MOVED_AFTER_COMMIT','Branch changed after the atomic commit; refresh before the next write');
    return {commit_sha:commit.sha,tree_sha:tree.sha,files:results};
  }
  function rootPath(repo){return `/repos/${repo}`;}
  async function fetchJobLogs(repo,jobId,expectedSha,maxBytes){
    const root=rootPath(repo),job=await api('GET',`${root}/actions/jobs/${jobId}`);
    if(!Number.isSafeInteger(job.run_id)||job.run_id<1)throw error('JOB_INVALID','GitHub job has no valid run id');
    const run=await api('GET',`${root}/actions/runs/${job.run_id}`);
    if(run.head_sha?.toLowerCase()!==expectedSha)throw error('STALE_SHA','Job workflow run does not match expected SHA');
    const token=await readGithubToken();
    if(!token)throw error('AUTH_NOT_CONFIGURED','A scoped GitHub App credential is required');
    const response=await fetchImpl(`https://api.github.com${root}/actions/jobs/${jobId}/logs`,{
      method:'GET',redirect:'manual',headers:{Accept:'application/vnd.github+json',Authorization:`Bearer ${token}`,
        'X-GitHub-Api-Version':'2026-03-10','User-Agent':'github-ops-mcp/1.0'}
    });
    let logResponse=response;
    if([301,302,303,307,308].includes(response.status)){
      const location=response.headers.get('location');
      let target;
      try{target=new URL(location);}catch{throw error('JOB_LOG_REDIRECT_INVALID','GitHub log redirect is invalid');}
      const host=target.hostname.toLowerCase();
      if(target.protocol!=='https:'||!(host.endsWith('.blob.core.windows.net')||host.endsWith('.githubusercontent.com')))
        throw error('JOB_LOG_REDIRECT_DENIED','GitHub log redirect host is not allowlisted');
      // Signed log URLs are untrusted and short-lived. Never forward GitHub
      // credentials and never return the signed URL to the MCP caller.
      logResponse=await fetchImpl(target,{method:'GET',redirect:'error',headers:{Accept:'text/plain'}});
    }
    if(!logResponse.ok)throw error(`JOB_LOG_HTTP_${logResponse.status}`,`GitHub job log download failed (${logResponse.status})`);
    if(!logResponse.body)throw error('JOB_LOG_EMPTY','GitHub returned no job log body');
    const reader=logResponse.body.getReader(),chunks=[];let bytes=0,truncated=false;
    while(true){
      const {done,value}=await reader.read();if(done)break;
      const remaining=maxBytes-bytes;
      if(value.byteLength>remaining){chunks.push(value.subarray(0,Math.max(0,remaining)));bytes=maxBytes;truncated=true;await reader.cancel();break;}
      chunks.push(value);bytes+=value.byteLength;
      if(bytes===maxBytes){
        // Reaching the cap exactly is complete only if the stream has also ended.
        while(true){
          const next=await reader.read();
          if(next.done)break;
          if(next.value.byteLength>0){truncated=true;await reader.cancel();break;}
        }
        break;
      }
    }
    return {job,run,log:Buffer.concat(chunks.map(x=>Buffer.from(x))).toString('utf8'),bytes,truncated};
  }
  if(name==='github_get_deployment_statuses'){
    const id=p.deployment_id,sha=assertSHA(p.expected_sha).toLowerCase();
    if(!Number.isSafeInteger(id)||id<1)throw error('DEPLOYMENT_INVALID','Positive deployment id required');
    const deployment=await api('GET',`${root}/deployments/${id}`);
    if(deployment.sha?.toLowerCase()!==sha)throw error('STALE_SHA','Deployment source SHA does not match expected SHA');
    const {page,perPage}=pagination(p.page??1,p.per_page??30);
    const list=await api('GET',`${root}/deployments/${id}/statuses?per_page=${perPage}&page=${page}`);
    if(!Array.isArray(list))throw error('DEPLOYMENT_STATUSES_INVALID','GitHub deployment status listing is invalid');
    return {repo,deployment_id:id,sha,...paginationInfo(list,page,perPage,list.length),
      statuses:list.map(s=>({id:s.id,state:s.state,environment:s.environment,environment_url:s.environment_url,
        target_url:s.target_url,description:s.description,created_at:s.created_at,updated_at:s.updated_at,
        performed_via_github_app:s.performed_via_github_app?{id:s.performed_via_github_app.id,
          slug:s.performed_via_github_app.slug,name:s.performed_via_github_app.name}:null}))};
  }

  if(name==='github_get_workflow_jobs'){
    const runId=p.run_id,sha=assertSHA(p.expected_sha).toLowerCase();
    if(!Number.isSafeInteger(runId)||runId<1)throw error('RUN_INVALID','Positive numeric run ID required');
    const run=await api('GET',`${root}/actions/runs/${runId}`);
    if(run.head_sha?.toLowerCase()!==sha)throw error('STALE_SHA','Workflow run does not match expected SHA');
    const {page,perPage}=pagination(p.page??1,p.per_page??30),filter=p.filter??'latest';
    if(!['latest','all'].includes(filter))throw error('FILTER_INVALID','Workflow job filter must be latest or all');
    const response=await api('GET',`${root}/actions/runs/${runId}/jobs?filter=${filter}&per_page=${perPage}&page=${page}`);
    if(!Array.isArray(response.jobs)||!Number.isSafeInteger(response.total_count))throw error('JOBS_INVALID','GitHub workflow job listing is invalid');
    return {repo,run_id:runId,run_attempt:run.run_attempt,sha,page,per_page:perPage,count:response.jobs.length,
      total_count:response.total_count,truncated:page*perPage<response.total_count,
      next_page:page*perPage<response.total_count?page+1:null,
      jobs:response.jobs.map(j=>({id:j.id,run_id:j.run_id,run_attempt:j.run_attempt??null,name:j.name,status:j.status,conclusion:j.conclusion,
        started_at:j.started_at,completed_at:j.completed_at,html_url:j.html_url,check_run_url:j.check_run_url,
        steps:Array.isArray(j.steps)?j.steps.map(s=>({name:s.name,status:s.status,conclusion:s.conclusion,number:s.number})):[]}))};
  }
  if(name==='github_get_job_logs'){
    const jobId=p.job_id,sha=assertSHA(p.expected_sha).toLowerCase();
    if(!Number.isSafeInteger(jobId)||jobId<1)throw error('JOB_INVALID','Positive job ID required');
    const maxBytes=p.max_bytes??131072;
    if(!Number.isSafeInteger(maxBytes)||maxBytes<1||maxBytes>262144)throw error('LOG_LIMIT_INVALID','max_bytes must be from 1 to 262144');
    const result=await fetchJobLogs(repo,jobId,sha,maxBytes);
    return {repo,job_id:jobId,run_id:result.job.run_id,run_attempt:result.run.run_attempt,sha,
      job_run_attempt:result.job.run_attempt??null,
      name:result.job.name,status:result.job.status,conclusion:result.job.conclusion,
      bytes:result.bytes,truncated:result.truncated,log:result.log};
  }
  if(name==='github_list_commits'){
    const ref=assertReadRef(p.sha),{page,perPage}=pagination(p.page??1,p.per_page??30);
    const query=new URLSearchParams({sha:ref,per_page:String(perPage),page:String(page)});
    if(p.path!==undefined)query.set('path',assertFilePath(p.path));
    if(p.author!==undefined)query.set('author',assertMessage(p.author,'author',100));
    for(const key of ['since','until'])if(p[key]!==undefined){
      const time=Date.parse(p[key]);if(!Number.isFinite(time))throw error('DATE_INVALID',`${key} must be a valid RFC3339 date`);
      query.set(key,new Date(time).toISOString());
    }
    if(p.since&&p.until&&Date.parse(p.since)>Date.parse(p.until))throw error('DATE_RANGE_INVALID','since must not be later than until');
    const rows=await api('GET',`${root}/commits?${query}`);
    if(!Array.isArray(rows))throw error('COMMITS_INVALID','GitHub commit listing is invalid');
    return {repo,ref,...paginationInfo(rows,page,perPage,rows.length),
      commits:rows.map(c=>({sha:c.sha,author:c.commit?.author?.name??null,author_email:c.commit?.author?.email??null,
        date:c.commit?.author?.date??null,message:c.commit?.message??'',html_url:c.html_url}))};
  }
  if(name==='github_compare_refs'){
    const validRef=value=>SHA.test(value)?value:assertReadRef(value);
    const base=validRef(p.base),head=validRef(p.head),{page,perPage}=pagination(p.page??1,p.per_page??100);
    const response=await api('GET',`${root}/compare/${encodeURIComponent(base+'...'+head)}?per_page=${perPage}&page=${page}`);
    if(!Array.isArray(response.commits)||!Number.isSafeInteger(response.total_commits)||!Array.isArray(response.files??[]))
      throw error('COMPARE_INVALID','GitHub compare response is invalid');
    return {repo,base,head,status:response.status,ahead_by:response.ahead_by,behind_by:response.behind_by,
      page,per_page:perPage,count:response.commits.length,total_commits:response.total_commits,
      commits_truncated:page*perPage<response.total_commits,next_page:page*perPage<response.total_commits?page+1:null,
      files_count:response.files.length,files_truncated:page===1&&response.files.length>=300,
      commits:response.commits.map(c=>({sha:c.sha,message:c.commit?.message??'',author:c.commit?.author?.name??null,
        date:c.commit?.author?.date??null,html_url:c.html_url})),
      files:page===1?response.files.map(f=>({path:f.filename,status:f.status,additions:f.additions,deletions:f.deletions,
        changes:f.changes,patch:typeof f.patch==='string'?f.patch.slice(0,5000):null,
        patch_available:typeof f.patch==='string',patch_truncated:typeof f.patch==='string'&&f.patch.length>5000})):[]};
  }
  if(name==='github_list_tree'){
    const treeSha=assertSHA(p.tree_sha).toLowerCase(),recursive=p.recursive??false;
    const response=await api('GET',`${root}/git/trees/${treeSha}${recursive?'?recursive=1':''}`);
    if(!Array.isArray(response.tree)||!SHA.test(response.sha||''))throw error('TREE_INVALID','GitHub tree response is invalid');
    return {repo,tree_sha:response.sha,recursive,truncated:Boolean(response.truncated),count:response.tree.length,
      tree:response.tree.map(e=>({path:e.path,mode:e.mode,type:e.type,sha:e.sha,size:e.size??null}))};
  }
  if(name==='github_search_code'){
    const query=assertMessage(p.query,'query',200);
    const normalized=query.replaceAll(String.fromCharCode(34),"").replaceAll(String.fromCharCode(39),"");
    if(/repo\s*:/i.test(query)||/repo\s*:/i.test(normalized)||/\b(?:AND|OR|NOT)\b|[()]/i.test(query)||/\b(?:AND|OR|NOT)\b|[()]/i.test(normalized))
      throw error("SEARCH_SCOPE_DENIED","Repository qualifiers and Boolean operators are server-controlled");
    const {page,perPage}=pagination(p.page??1,p.per_page??30);
    const response=await api('GET',`/search/code?q=${encodeURIComponent(`${query} repo:${repo}`)}&per_page=${perPage}&page=${page}`);
    if(!Array.isArray(response.items)||!Number.isSafeInteger(response.total_count))throw error('SEARCH_INVALID','GitHub code-search response is invalid');
    const allowedRepo=repo.toLowerCase(),items=[];
    for(const item of response.items){
      const fullName=item?.repository?.full_name;
      if(typeof fullName!=="string"||fullName.toLowerCase()!==allowedRepo)
        throw error("SEARCH_SCOPE_DENIED","GitHub code-search result repository is outside the allowlist");
      items.push(item);
    }
    return {repo,query,page,per_page:perPage,count:items.length,total_count:response.total_count,
      incomplete_results:Boolean(response.incomplete_results),truncated:page*perPage<Math.min(response.total_count,1000),
      next_page:page*perPage<Math.min(response.total_count,1000)?page+1:null,
      results:items.map(i=>({name:i.name,path:i.path,sha:i.sha,html_url:i.html_url,repository:i.repository.full_name}))};
  }
  if(name==='github_rerun_failed_jobs'){
    const runId=p.run_id,sha=assertSHA(p.expected_sha).toLowerCase();
    if(!Number.isSafeInteger(runId)||runId<1)throw error('RUN_INVALID','Positive numeric run ID required');
    ensureWrite();
    const run=await api('GET',`${root}/actions/runs/${runId}`);
    if(run.head_sha?.toLowerCase()!==sha)throw error('STALE_SHA','Workflow run does not match expected SHA');
    const workflow=(run.path??'').split('@')[0];
    if(repo!=='jtrtdhrst/harness-zar-i-szlif')throw error('WORKFLOW_REPO_DENIED','Failed-job reruns are restricted to the Harness repository');
    if(!rerunWorkflows.has(workflow))throw error('WORKFLOW_DENIED','Only explicitly allowlisted non-deployment workflows may be rerun');
    if(run.status!=='completed'||!['failure','timed_out','action_required'].includes(run.conclusion))
      throw error('RUN_NOT_RERUNNABLE','Only completed failed workflow runs can rerun failed jobs');
    const beforeAttempt=run.run_attempt;
    await writerApi('POST',`${root}/actions/runs/${runId}/rerun-failed-jobs`);
    const readback=await api('GET',`${root}/actions/runs/${runId}`);
    if(readback.head_sha?.toLowerCase()!==sha)throw error('RERUN_READBACK_MISMATCH','Workflow run SHA changed after rerun request');
    return {rerun_requested:true,repo,run_id:runId,head_sha:sha,workflow,
      run_attempt_before:beforeAttempt,run_attempt_after:readback.run_attempt??null,
      status_after:readback.status,conclusion_after:readback.conclusion};
  }
  if(name==='github_delete_file'){
    const branch=ensureBranchWritable(p.branch),path=assertFilePath(p.path),sha=assertSHA(p.expected_sha).toLowerCase();
    const blobSha=assertSHA(p.blob_sha).toLowerCase(),message=assertMessage(p.commit_message,'commit_message',256);
    ensureWrite();
    const result=await atomicFileCommit(repo,branch,sha,message,[{path,action:'delete',blob_sha:blobSha}]);
    return {deleted:true,repo,branch,path,expected_sha:sha,commit_sha:result.commit_sha,tree_sha:result.tree_sha,
      previous_blob_sha:result.files[0].previous_blob_sha};
  }
  if(name==='github_commit_files'){
    const branch=ensureBranchWritable(p.branch),sha=assertSHA(p.expected_sha).toLowerCase();
    const message=assertMessage(p.commit_message,'commit_message',256);
    ensureWrite();
    if(!Array.isArray(p.files)||p.files.length<1||p.files.length>100)throw error('FILE_BATCH_INVALID','files must contain 1 to 100 operations');
    const seen=new Set();
    for(const change of p.files){
      if(!change||typeof change!=='object'||Array.isArray(change))throw error('FILE_BATCH_INVALID','Every file operation must be an object');
      const path=assertFilePath(change.path);if(seen.has(path))throw error('FILE_PATH_DUPLICATE',`Duplicate path in batch: ${path}`);seen.add(path);
      if(!['create','update','delete'].includes(change.action))throw error('FILE_ACTION_INVALID','File action must be create, update or delete');
    }
    const result=await atomicFileCommit(repo,branch,sha,message,p.files);
    return {committed:true,repo,branch,expected_sha:sha,commit_sha:result.commit_sha,tree_sha:result.tree_sha,files:result.files};
  }
  if(name==='github_create_pull_request'){
    const head=ensureBranchWritable(p.head),sha=assertSHA(p.expected_sha).toLowerCase();
    if((p.base??'main')!=='main')throw error('BASE_DENIED','Only PRs into main supported');
    const title=assertMessage(p.title,'title',200);
    const body=p.body??'';
    if(typeof body!=='string'||body.length>30000)throw error('TEXT_INVALID','PR body too long');
    const draft=p.draft??true;
    ensureWrite();
    const b=await api('GET',`${root}/branches/${branchQ(head)}`);
    if(b.commit?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','PR head branch moved');
    if((await listPulls(root,'open')).some(pr=>pr.head?.ref===head&&pr.head?.repo?.full_name===repo&&pr.base?.ref==='main'))
      throw error('PR_EXISTS','Existing open PR for this branch; reuse it');
    if(!draft&&(await listPulls(root,'closed')).some(pr=>pr.head?.ref===head&&pr.head?.repo?.full_name===repo))
      throw error('PR_HISTORY_HOLD','A previous PR exists for this branch; do not recreate it as ready');
    // GitHub PR creation binds to a branch name, not an immutable SHA. Validate
    // the new PR by readback and compensate by closing it if a race is found.
    const created=await writerApi('POST',`${root}/pulls`,{title,head,base:'main',body,draft});
    if(!Number.isSafeInteger(created.number)||created.number<1)
      throw error('PR_CREATE_INVALID','GitHub did not return an identifiable PR');
    let observed=null;
    try{observed=await api('GET',`${root}/pulls/${created.number}`);}catch{}
    const matches=created.head?.sha?.toLowerCase()===sha&&
      observed?.head?.sha?.toLowerCase()===sha&&observed?.head?.ref===head&&
      observed?.head?.repo?.full_name===repo&&observed?.base?.ref==='main'&&observed?.state==='open'&&observed?.draft===draft;
    if(!matches){
      try{
        if(observed?.head?.repo?.full_name!==repo||observed?.head?.ref!==head||observed?.base?.ref!=='main'||observed?.merged===true)
          throw error('PR_ROLLBACK_IDENTITY_MISMATCH','Created PR identity changed; refusing an unsafe compensating close');
        await writerApi('PATCH',`${root}/pulls/${created.number}`,{state:'closed'});
      }
      catch{throw error('PR_ROLLBACK_FAILED',`PR ${created.number} could not be verified or closed; manual intervention required`);}
      throw error('STALE_SHA','PR head changed during creation or readback failed; created PR closed');
    }
    return {created:true,repo,number:created.number,head,head_sha:sha,base:'main',draft,url:created.html_url};
  }
  if(name==='github_merge_pull_request'){
    const number=assertPRNumber(p.pr_number),sha=assertSHA(p.expected_sha).toLowerCase();
    ensureWrite();
    const readPr=async()=>{
      const pr=await api('GET',root+'/pulls/'+number);
      if(pr.number!==number||pr.state!=='open'||pr.merged===true||pr.draft!==false||
         pr.head?.sha?.toLowerCase()!==sha||pr.head?.repo?.full_name!==repo||
         pr.base?.ref!=='main'||pr.base?.repo?.full_name!==repo||!SHA.test(pr.base?.sha||''))
        throw error('PR_NOT_ELIGIBLE','Only the exact open, non-draft same-repository PR into main may be merged');
      return pr;
    };
    const pr=await readPr();
    const rules=await api('GET',root+'/rules/branches/main');
    if(!Array.isArray(rules))throw error('RULES_UNVERIFIED','Cannot verify effective main rules');
    const reviewRules=rules.filter(r=>r.type==='pull_request').map(r=>r.parameters);
    const checkRules=rules.filter(r=>r.type==='required_status_checks').map(r=>r.parameters);
    if(!reviewRules.length||reviewRules.some(r=>!r||!Number.isSafeInteger(r.required_approving_review_count)||r.required_approving_review_count<0)||
       !checkRules.length||checkRules.some(r=>!Array.isArray(r?.required_status_checks)||!r.required_status_checks.length))
      throw error('RULES_UNVERIFIED','Main must have verifiable pull-request and required-check rules');
    const required=checkRules.flatMap(r=>r.required_status_checks);
    if(required.some(r=>typeof r.context!=='string'||!r.context||
      (r.integration_id!=null&&!Number.isSafeInteger(r.integration_id))))
      throw error('RULES_UNVERIFIED','Required check identity is invalid');
    const approvalCount=Math.max(...reviewRules.map(r=>Math.max(r.required_approving_review_count,
      r.require_last_push_approval||r.require_code_owner_review||r.required_reviewers?.length?1:0)));
    let bypass=false;
    if(p.use_repository_bypass===true){
      if(repo!=='jtrtdhrst/harness-zar-i-szlif')
        throw error('BYPASS_DENIED','Repository bypass is limited to Harness');
      // Bypass only the configured review requirement. Unknown rules or classic
      // protection must be handled through the ordinary protected merge path.
      const supported=new Set(['deletion','non_fast_forward','required_linear_history','pull_request','required_status_checks']);
      const ids=new Set(rules.map(r=>r.ruleset_id));
      if(ids.size!==1||rules.some(r=>!supported.has(r.type)||r.ruleset_source_type!=='Repository'||
         r.ruleset_source!==repo)||!Number.isSafeInteger(rules[0]?.ruleset_id)||
         reviewRules.some(r=>r.require_code_owner_review||r.required_reviewers?.length||
           r.require_extra_approval_for_unattributed_changes||
           (r.allowed_merge_methods?.length&&!r.allowed_merge_methods.includes('squash'))))
        throw error('BYPASS_UNVERIFIED','Only the known repository review rule may be bypassed');
      const ruleset=await api('GET',root+'/rulesets/'+rules[0].ruleset_id);
      if(ruleset.id!==rules[0].ruleset_id||ruleset.source_type!=='Repository'||ruleset.source!==repo||
         ruleset.enforcement!=='active'||ruleset.current_user_can_bypass!=='pull_requests_only')
        throw error('BYPASS_DENIED','GitHub has not granted this identity pull-request-only bypass');
      let classic=false;
      try{await api('GET',root+'/branches/main/protection');classic=true;}
      catch(e){if(e.code!=='GITHUB_HTTP_404')throw e;}
      if(classic)throw error('BYPASS_UNVERIFIED','Classic branch protection requires the ordinary merge path');
      if(checkRules.some(r=>r.strict_required_status_checks_policy)){
        const comparison=await api('GET',root+'/compare/'+pr.base.sha+'...'+sha);
        if(comparison.status!=='ahead'||comparison.merge_base_commit?.sha?.toLowerCase()!==pr.base.sha.toLowerCase())
          throw error('STALE_BASE','The PR must contain the current base before using bypass');
      }
      bypass=true;
    }
    if(approvalCount&&!bypass){
      const reviews=[];
      for(let page=1;page<=20;page++){
        const rows=await api('GET',root+'/pulls/'+number+'/reviews?per_page=100&page='+page);
        if(!Array.isArray(rows))throw error('REVIEWS_UNVERIFIED','Invalid review evidence');
        reviews.push(...rows);
        if(rows.length<100)break;
        if(page===20)throw error('REVIEWS_UNVERIFIED','Review history exceeds verification limit');
      }
      const latest=new Map();
      for(const r of reviews){
        if(!r.user?.login||!['APPROVED','CHANGES_REQUESTED','DISMISSED'].includes(r.state))continue;
        const login=r.user.login.toLowerCase(),prior=latest.get(login);
        if(!prior||Number(r.id)>Number(prior.id))latest.set(login,r);
      }
      const author=String(pr.user?.login||'').toLowerCase();
      if(!author)throw error('REVIEWS_UNVERIFIED','PR author is unknown');
      const approvals=[...latest.values()].filter(r=>r.state==='APPROVED'&&
        r.commit_id?.toLowerCase()===sha&&r.user.login.toLowerCase()!==author);
      if(approvals.length<approvalCount)throw error('REVIEW_REQUIRED','Independent approval of the current head is required');
    }
    const checks=[];
    let total=null;
    for(let page=1;page<=20;page++){
      const rows=await api('GET',root+'/commits/'+sha+'/check-runs?filter=latest&per_page=100&page='+page);
      if(!Array.isArray(rows?.check_runs)||!Number.isSafeInteger(rows.total_count))
        throw error('CHECKS_UNVERIFIED','Invalid check-run evidence');
      if(total===null)total=rows.total_count;
      if(rows.total_count!==total)throw error('CHECKS_UNVERIFIED','Check-run set changed during verification');
      checks.push(...rows.check_runs);
      if(checks.length>=total)break;
      if(rows.check_runs.length<100||page===20)throw error('CHECKS_UNVERIFIED','Incomplete check-run evidence');
    }
    const statuses=[];
    for(let page=1;page<=20;page++){
      const result=await api('GET',root+'/commits/'+sha+'/status?per_page=100&page='+page);
      if(!Array.isArray(result?.statuses)||!Number.isSafeInteger(result.total_count))
        throw error('CHECKS_UNVERIFIED','Invalid commit-status evidence');
      statuses.push(...result.statuses);
      if(statuses.length>=result.total_count)break;
      if(result.statuses.length<100||page===20)throw error('CHECKS_UNVERIFIED','Incomplete commit-status evidence');
    }
    const passing=new Set(['success','neutral','skipped']);
    for(const rule of required){
      const app=rule.integration_id;
      const matching=checks.filter(c=>c.name===rule.context&&(app==null||app===-1||c.app?.id===app));
      if(matching.some(c=>c.status!=='completed'||!passing.has(c.conclusion)))
        throw error('CHECKS_NOT_PASSING','A required check is not passing');
      const status=statuses.find(x=>x.context===rule.context);
      // GitHub requires both when a check run and a commit status share a name.
      if(status&&status.state!=='success')throw error('CHECKS_NOT_PASSING','A required status is not passing');
      if(!matching.length&&(app!=null&&app!==-1||!status))
        throw error('CHECKS_NOT_PASSING','A required check or status from the configured source is missing');
    }
    const [owner,namePart]=repo.split('/');
    const query='query BghMergeState($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){nameWithOwner pullRequest(number:$number){headRefOid baseRefOid isDraft state mergeable mergeStateStatus reviewDecision}}}';
    const state=await writerGraphqlRequest(query,{owner,name:namePart,number},
      {denied:'MERGE_STATE_DENIED',invalid:'MERGE_STATE_INVALID'});
    const current=state?.data?.repository?.pullRequest;
    const reviewBlocked=bypass&&current?.mergeStateStatus==='BLOCKED'&&current?.reviewDecision==='REVIEW_REQUIRED';
    if(state?.errors?.length||state?.data?.repository?.nameWithOwner!==repo||!current||
       current.headRefOid?.toLowerCase()!==sha||current.baseRefOid?.toLowerCase()!==pr.base.sha.toLowerCase()||
       current.isDraft!==false||current.state!=='OPEN'||current.mergeable!=='MERGEABLE'||
       (current.mergeStateStatus!=='CLEAN'&&!reviewBlocked)||current.reviewDecision==='CHANGES_REQUESTED'||
       (bypass&&approvalCount>0&&!['APPROVED','REVIEW_REQUIRED'].includes(current.reviewDecision))||
       (!bypass&&(['REVIEW_REQUIRED'].includes(current.reviewDecision)||
         (approvalCount>0&&current.reviewDecision!=='APPROVED'))))
      throw error('MERGE_BLOCKED','GitHub does not report an eligible merge for the exact head');
    if(bypass&&reviewRules.some(r=>r.required_review_thread_resolution)){
      let cursor=null;
      for(let page=1;page<=20;page++){
        const threadQuery='query BghMergeThreads($owner:String!,$name:String!,$number:Int!,$cursor:String){repository(owner:$owner,name:$name){nameWithOwner pullRequest(number:$number){headRefOid reviewThreads(first:100,after:$cursor){nodes{isResolved} pageInfo{hasNextPage endCursor}}}}}';
        const response=await writerGraphqlRequest(threadQuery,{owner,name:namePart,number,cursor},
          {denied:'MERGE_STATE_DENIED',invalid:'MERGE_STATE_INVALID'});
        const pull=response?.data?.repository?.pullRequest,threads=pull?.reviewThreads;
        if(response?.errors?.length||response?.data?.repository?.nameWithOwner!==repo||
           pull?.headRefOid?.toLowerCase()!==sha||!Array.isArray(threads?.nodes)||
           threads.nodes.some(t=>t?.isResolved!==true)||typeof threads.pageInfo?.hasNextPage!=='boolean')
          throw error('REVIEW_THREADS_BLOCKED','Review threads must be resolved at the exact head');
        if(!threads.pageInfo.hasNextPage)break;
        if(page===20||typeof threads.pageInfo.endCursor!=='string'||threads.pageInfo.endCursor===cursor)
          throw error('REVIEW_THREADS_BLOCKED','Cannot verify all review threads');
        cursor=threads.pageInfo.endCursor;
      }
    }
    const final=await readPr();
    if(final.base.sha.toLowerCase()!==pr.base.sha.toLowerCase())
      throw error('STALE_BASE','Base branch moved during merge verification');
    // GitHub checks the expected head atomically. No bypass or force option is sent.
    const result=await writerApi('PUT',root+'/pulls/'+number+'/merge',{sha,merge_method:'squash'});
    if(result?.merged!==true||!SHA.test(result.sha||''))throw error('MERGE_UNCONFIRMED','GitHub did not confirm the merge; inspect the PR before retrying');
    const readback=await api('GET',root+'/pulls/'+number);
    if(readback.merged!==true||readback.head?.sha?.toLowerCase()!==sha||
       readback.merge_commit_sha?.toLowerCase()!==result.sha.toLowerCase())
      throw error('MERGE_READBACK_MISMATCH','Merge readback differs; inspect GitHub before retrying');
    return {merged:true,repo,number,head_sha:sha,merge_sha:result.sha,merge_method:'squash',repository_bypass_used:bypass};
  }
  if(name==='github_close_pull_request'){
    const number=assertPRNumber(p.pr_number),sha=assertSHA(p.expected_sha).toLowerCase();ensureWrite();
    const pr=await api('GET',`${root}/pulls/${number}`);
    if(pr.head?.sha?.toLowerCase()!==sha||pr.head?.repo?.full_name!==repo||pr.base?.ref!=='main')
      throw error('STALE_SHA','PR identity, base or head changed');
    if(pr.merged===true||pr.merged_at)throw error('PR_ALREADY_MERGED','Merged PR cannot be closed as an abandoned PR');
    if(pr.state==='closed')return {closed:true,changed:false,repo,number,head_sha:sha,draft:Boolean(pr.draft)};
    if(pr.state!=='open')throw error('PR_STATE_INVALID','PR is not open');
    await writerApi('PATCH',`${root}/pulls/${number}`,{state:'closed'});
    const readback=await api('GET',`${root}/pulls/${number}`);
    if(readback.state!=='closed'||readback.merged===true||readback.head?.sha?.toLowerCase()!==sha||readback.head?.repo?.full_name!==repo)
      throw error('PR_CLOSE_READBACK_MISMATCH','Closed PR readback does not match the exact unmerged PR');
    return {closed:true,changed:true,repo,number,head_sha:sha};
  }
  if(name==='github_update_pull_request'){
    const number=assertPRNumber(p.pr_number),sha=assertSHA(p.expected_sha).toLowerCase();ensureWrite();
    if(p.title===undefined&&p.body===undefined)throw error('PR_UPDATE_EMPTY','At least one of title or body is required');
    const patch={};
    if(p.title!==undefined)patch.title=assertMessage(p.title,'title',200);
    if(p.body!==undefined){if(typeof p.body!=='string'||p.body.length>30000)throw error('TEXT_INVALID','PR body must be at most 30000 characters');patch.body=p.body;}
    const pr=await api('GET',`${root}/pulls/${number}`);
    if(pr.state!=='open'||pr.head?.sha?.toLowerCase()!==sha||pr.head?.repo?.full_name!==repo||pr.base?.ref!=='main')
      throw error('STALE_SHA','PR is not the expected open same-repository PR targeting main');
    await writerApi('PATCH',`${root}/pulls/${number}`,patch);
    const readback=await api('GET',`${root}/pulls/${number}`);
    if(readback.state!=='open'||readback.head?.sha?.toLowerCase()!==sha||readback.head?.repo?.full_name!==repo||
       (patch.title!==undefined&&readback.title!==patch.title)||(patch.body!==undefined&&(readback.body??'')!==patch.body))
      throw error('PR_UPDATE_READBACK_MISMATCH','PR metadata update readback failed exact-head verification');
    return {updated:true,repo,number,head_sha:sha,title:readback.title,body:readback.body??'',draft:Boolean(readback.draft)};
  }
  return undefined;
}
