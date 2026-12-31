import { makeServer } from '../server.mjs';
export const REPO='jtrtdhrst/harness-zar-i-szlif', SHA='a'.repeat(40);
export async function fixture({writesEnabled=false,allowDeletion=false, githubToken='x',callerToken='my-private-token',
  nativeClient,accessVerifier,
  branchSHA=SHA,ahead=0,protectedBranch=false,approved=true,merged=true,openPR=false,mergeReachable=true,defaultBranch='main',dispatchRunSHA=SHA,dispatchRunId=true,run404Count=0,
  deployments=[],rulesets=[],deploymentsInvalid=false,rulesetsInvalid=false,classicProtectionMissing=false,
  rulesStatus=200,rulesList=[],rulesMessage='Forbidden',pinnedBranches,pushRemoteFor,gitBin,liveRef=null,liveBranch='fix/old',commitFeedMissing=false,closedFeedMissing=false,closedUnmerged=false,individualMerged=true,individualRepoChanged=false,individualMergeShaNull=false,associatedMergeShaNull=false,mergeEventMissing=false,mergeEventMismatch=false}={}){
  const calls=[];
  const authorizations=[];
  let branchDeleted=false;
  let runReadsToMiss=run404Count;
  const mergeSHA='c'.repeat(40);
  const {execFileSync}=await import('node:child_process');
  const liveSHA=()=>{
    if(!liveRef)return null;
    try{return execFileSync('git',['--git-dir',liveRef,'rev-parse','--verify',`refs/heads/${liveBranch}`],{encoding:'utf8',stdio:['ignore','pipe','ignore']}).trim();}
    catch{return null;}
  };
  const fake=async(url,opts)=>{
    const u=new URL(url);calls.push([opts.method,u.pathname+u.search]);authorizations.push(opts.headers.Authorization);
    if(classicProtectionMissing && u.pathname.endsWith('/branches/main/protection')) return new Response(JSON.stringify({message:'Branch not protected'}),{status:404});
    let v={};
    if(opts.method==='DELETE'&&u.pathname.includes('/git/refs/heads/')){
      branchDeleted=true;
      return new Response(null,{status:204});
    }
    if(u.pathname.includes('/rules/branches/')){
      if(rulesStatus!==200)return new Response(JSON.stringify({message:rulesMessage}),{status:rulesStatus,headers:{'content-type':'application/json'}});
      v=rulesList;
    }
    else if(u.pathname.endsWith('/branches/main'))v={commit:{sha:SHA}};
    else if(u.pathname.includes('/branches/')){
      if(liveRef){
        const sha=liveSHA();
        if(!sha)return new Response(null,{status:404});
        v={commit:{sha},protected:protectedBranch};
      }else if(branchDeleted)return new Response(null,{status:404});
      else v={commit:{sha:branchSHA},protected:protectedBranch};
    }
    else if(/\/commits\/[a-f0-9]{40}\/pulls$/.test(u.pathname)){
      v=merged&&!commitFeedMissing?[{number:987,merged_at:'2026-11-20T12:00:00Z',
        head:{ref:'fix/old',sha:branchSHA,repo:{full_name:REPO}},base:{ref:'main'},merge_commit_sha:associatedMergeShaNull?null:mergeSHA}]:[];
    }
    else if(u.pathname.endsWith('/issues/987/events')){
      v=mergeEventMissing?[]:[{event:'merged',created_at:'2026-11-20T12:00:00Z',
        commit_id:mergeEventMismatch?'d'.repeat(40):mergeSHA}];
    }
    else if(u.pathname.endsWith('/pulls/987')){
      v={number:987,state:individualMerged?'closed':'open',merged:individualMerged,
        merged_at:individualMerged?'2026-11-20T12:00:00Z':null,
        head:{ref:'fix/old',sha:branchSHA,repo:{full_name:individualRepoChanged?'other/fork':REPO}},
        base:{ref:'main'},merge_commit_sha:individualMergeShaNull?null:mergeSHA};
    }
    else if(u.pathname.endsWith('/pulls')){
      if(u.searchParams.get('state')==='open')
        v=openPR?[{base:{ref:'fix/old'},head:{ref:'fix/old',repo:{full_name:REPO}}}]:[];
       else if(closedUnmerged)v=[{number:987,merged_at:null,head:{ref:'fix/old',sha:branchSHA,repo:{full_name:REPO}},base:{ref:'main'},merge_commit_sha:null}];
       else
        v=merged&&!closedFeedMissing?[{number:987,merged_at:'2026-11-20T12:00:00Z',
          head:{ref:'fix/old',sha:branchSHA,repo:{full_name:REPO}},base:{ref:'main'},merge_commit_sha:associatedMergeShaNull?null:mergeSHA}]:[];
    }
    else if(u.pathname.includes('/compare/'))v={ahead_by:ahead,behind_by:mergeReachable&&u.pathname.includes('/compare/'+mergeSHA+'...main')?0:1};
    else if(u.pathname.endsWith('/actions/runs/321')){
      if(runReadsToMiss-- >0)return new Response(null,{status:404});
      v={id:321,head_sha:dispatchRunSHA,event:'workflow_dispatch',path:'.github/workflows/release-lanes-policy.yml',html_url:'https://github.com/example/actions/runs/321'};
    }
    else if(u.pathname.endsWith('/actions/runs/123'))v={head_sha:SHA,status:'in_progress',path:'.github/workflows/release-lanes-policy.yml'};
    else if(u.pathname.endsWith(`/repos/${REPO}`))v={full_name:REPO,default_branch:defaultBranch,permissions:{push:true}};
    if(opts.method==='POST'&&u.pathname.endsWith('/dispatches'))
      return new Response(dispatchRunId?JSON.stringify({workflow_run_id:321}):null,
        {status:dispatchRunId?200:204,headers:{'content-type':'application/json'}});
    if(u.pathname.endsWith('/deployments'))v=deploymentsInvalid?{}:deployments;
    else if(u.pathname.endsWith('/rulesets'))v=rulesetsInvalid?{}:rulesets;
    else if(u.pathname.endsWith('/actions/permissions'))v={enabled:true,allowed_actions:'all'};
    else if(u.pathname.endsWith('/environments'))v={total_count:1,environments:[{name:'production',protection_rules:[{type:'required_reviewers',prevent_self_review:true}],deployment_branch_policy:{protected_branches:true,custom_branch_policies:false}}]};
    else if(u.pathname.endsWith('/pulls/987/reviews'))v=[{id:10,user:{login:'reviewer'},state:'APPROVED',commit_id:branchSHA,submitted_at:'2026-11-27T10:00:00Z'}];
    return new Response(opts.method==='POST'?null:JSON.stringify(v),{status:opts.method==='POST'?204:200,headers:{'content-type':'application/json'}});
  };
  const s=makeServer({fetchImpl:fake,githubToken,callerToken,writesEnabled,allowDeletion,nativeClient:nativeClient??null,accessVerifier,
    pushToken:githubToken,pinnedBranches,pushRemoteFor,gitBin,
    deletionAllowlist:approved?[`${REPO}:fix/old@${SHA}`,`${REPO}:fix/old@${branchSHA}`]:[],workflows:['release-lanes-policy.yml'],dispatchPollDelayMs:1});
  await new Promise(resolve=>s.listen(0,'127.0.0.1',resolve));
  const root=`http://127.0.0.1:${s.address().port}`;
  const request=async(name,args={},auth=true)=>{
    const x=await fetch(root+'/mcp',{method:'POST',headers:{'content-type':'application/json',...(auth?{authorization:`Bearer ${callerToken}`}:{})},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}})});
    return {http:x.status,body:await x.json()};
  };
  return {s,root,calls,authorizations,request,close:()=>new Promise(r=>s.close(r))};
}
