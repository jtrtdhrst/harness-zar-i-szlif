import http from 'node:http';
import { timingSafeEqual, createPublicKey, verify as verifySignature } from 'node:crypto';
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PAGE_META, createToolCatalog, EXTENSION_TOOL_NAMES, executeExtension } from './extended-tools.mjs';
import { NativeGitHubMcpClient } from './native-mcp-client.mjs';

const REPOS = new Set(['jtrtdhrst/harness-zar-i-szlif', 'jtrtdhrst/zar-i-szlif']);
const SHA = /^[a-f0-9]{40}$/i;
const WORKFLOW = /^[a-zA-Z0-9][a-zA-Z0-9_.-]*\.ya?ml$/;
const TOOLS=createToolCatalog(REPOS,SHA);
// Branches a live Coolify application tracks. Deletion is refused for any of
// them even though the name passes assertBranch: the ref is a deployment pin,
// not a leftover. Keep in sync with ops/release-lanes.json.
const DEFAULT_PINNED_BRANCHES = ['feat/github-ops-mcp-20261120'];

// A branch delete that is atomic with respect to concurrent pushes. GitHub's
// REST DELETE /git/refs has no expected-SHA precondition, so a push landing
// between the read and the delete silently loses work. The git receive-pack
// protocol DOES take one: the delete command carries the old oid, and the
// server rejects it unless the ref still points there. `git push
// --force-with-lease=<ref>:<expect>` sends exactly that oid as the lease.
export function casDeleteArgs({ remote, branch, expectedSha }) {
  // Production pushes only to the literal GitHub origin; local file remotes
  // are permitted for isolated tests. Never rely on rewritten Git aliases.
  if (typeof remote !== 'string' || !(/^(https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\.git|file:\/\/\/.+)$/).test(remote))
    throw error('REMOTE_INVALID', 'Only canonical GitHub HTTPS or local test file remotes are accepted');
  return ['push', '--porcelain', `--force-with-lease=refs/heads/${branch}:${expectedSha}`, remote, `:refs/heads/${branch}`];
}

// The token never enters argv (visible in /proc): git gets it through an
// environment variable read by an inline credential helper.
function gitEnv(pushToken, isolatedHome, remote) {
  // All Git config inherited from the service account is untrusted: notably
  // url.*.insteadOf can silently rewrite github.com to a credential sink.
  const expectedPath=remote.startsWith('https://github.com/')
    ? new URL(remote).pathname.slice(1) : '';
  return {
    PATH: process.env.PATH ?? '/usr/local/bin:/usr/bin:/bin',
    HOME: isolatedHome,
    XDG_CONFIG_HOME: isolatedHome,
    GIT_CONFIG_NOSYSTEM: '1',
    GIT_CONFIG_GLOBAL: '/dev/null',
    GIT_TERMINAL_PROMPT: '0',
    GIT_CONFIG_COUNT: '3',
    GIT_CONFIG_KEY_0: 'credential.helper',
    GIT_CONFIG_VALUE_0: '',
    GIT_CONFIG_KEY_1: 'credential.useHttpPath',
    GIT_CONFIG_VALUE_1: 'true',
    GIT_CONFIG_KEY_2: 'credential.helper',
    // The helper is denied for any other host, protocol or repository path.
    GIT_CONFIG_VALUE_2: '!f() { protocol=; host=; path=; while IFS= read -r line; do case "$line" in protocol=*) protocol=${line#protocol=} ;; host=*) host=${line#host=} ;; path=*) path=${line#path=} ;; esac; done; [ "$protocol" = https ] && [ "$host" = github.com ] && [ "$path" = "$GITHUB_OPS_EXPECTED_PATH" ] || exit 1; printf "username=x-access-token\\npassword=%s\\n" "$GITHUB_OPS_PUSH_TOKEN"; }; f',
    GITHUB_OPS_EXPECTED_PATH: expectedPath,
    GITHUB_OPS_PUSH_TOKEN: pushToken,
  };
}
export async function deleteRefWithLease({ remote, branch, expectedSha, pushToken, gitBin = 'git', timeoutMs = 20000 }) {
  const args = casDeleteArgs({ remote, branch, expectedSha });
  const cwd = mkdtempSync(join(tmpdir(), 'ghops-'));
  const run = gitArgs => new Promise(resolve => {
    const child = spawn(gitBin, gitArgs, { cwd, env: gitEnv(pushToken, cwd, remote), stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '', settled = false;
    const finish = value => { if (!settled) { settled = true; clearTimeout(timer); resolve(value); } };
    const timer = setTimeout(() => { try { child.kill('SIGKILL'); } catch {} finish({ code: -1, out, err: 'timeout' }); }, timeoutMs);
    child.stdout.on('data', chunk => { if (out.length < 4096) out += chunk; });
    child.stderr.on('data', chunk => { if (err.length < 4096) err += chunk; });
    child.on('error', () => finish({ code: -2, out, err: 'spawn_failed' }));
    child.on('close', code => finish({ code, out, err }));
  });
  try {
    // git refuses to push from outside any repository, so the throwaway
    // directory is initialised as an empty bare repository first.
    const init = await run(['init', '--bare', '-q', cwd]);
    if (init.code !== 0) return { accepted: false, code: 'GIT_INIT_FAILED' };
    const result = await run(args);
    if (result.code === 0) return { accepted: true };
    // git reports a refused lease as [rejected] ... (stale info) and never
    // sends a delete command, so the ref is untouched. --porcelain writes the
    // status line to stdout, so both streams are inspected.
    const combined = result.out + result.err;
    if (/stale info|\[rejected\]/i.test(combined)) return { accepted: false, code: 'STALE_LEASE_REJECTED' };
    return { accepted: false, code: result.code === -1 ? 'DELETE_TIMEOUT' : 'DELETE_FAILED', exit: result.code };
  } finally {
    try { rmSync(cwd, { recursive: true, force: true }); } catch {}
  }
}
function secureEqual(a,b) {
  const aa=Buffer.from(a||''), bb=Buffer.from(b||'');
  return aa.length===bb.length && aa.length>0 && timingSafeEqual(aa,bb);
}
const error = (code,msg)=>Object.assign(new Error(msg),{code});
function validateSchemaValue(value,schema,label){
  if(schema.type==='string'){
    if(typeof value!=='string')throw error('ARGUMENT_INVALID',`${label} must be a string`);
    if(schema.minLength!==undefined&&value.length<schema.minLength)throw error('ARGUMENT_INVALID',`${label} is too short`);
    if(schema.maxLength!==undefined&&value.length>schema.maxLength)throw error('ARGUMENT_INVALID',`${label} is too long`);
    if(schema.pattern&&!new RegExp(schema.pattern,'i').test(value))throw error('ARGUMENT_INVALID',`${label} has invalid format`);
  }else if(schema.type==='integer'){
    if(!Number.isSafeInteger(value))throw error('ARGUMENT_INVALID',`${label} must be an integer`);
    if(schema.minimum!==undefined&&value<schema.minimum)throw error('ARGUMENT_INVALID',`${label} is below the minimum`);
    if(schema.maximum!==undefined&&value>schema.maximum)throw error('ARGUMENT_INVALID',`${label} exceeds the maximum`);
  }else if(schema.type==='boolean'){
    if(typeof value!=='boolean')throw error('ARGUMENT_INVALID',`${label} must be a boolean`);
  }else if(schema.type==='array'){
    if(!Array.isArray(value))throw error('ARGUMENT_INVALID',`${label} must be an array`);
    if(schema.minItems!==undefined&&value.length<schema.minItems)throw error('ARGUMENT_INVALID',`${label} has too few items`);
    if(schema.maxItems!==undefined&&value.length>schema.maxItems)throw error('ARGUMENT_INVALID',`${label} has too many items`);
    value.forEach((item,index)=>validateSchemaValue(item,schema.items,`${label}[${index}]`));
  }else if(schema.type==='object'){
    if(!value||typeof value!=='object'||Array.isArray(value))throw error('ARGUMENT_INVALID',`${label} must be an object`);
    for(const required of schema.required??[])if(!Object.hasOwn(value,required))throw error('ARGUMENT_REQUIRED',`${label}.${required} is required`);
    for(const key of Object.keys(value)){
      const property=schema.properties?.[key];
      if(!property&&schema.additionalProperties===false)throw error('ARGUMENT_UNKNOWN',`Unexpected argument: ${label}.${key}`);
      if(property)validateSchemaValue(value[key],property,`${label}.${key}`);
    }
  }
  if(schema.enum&&!schema.enum.includes(value))throw error('ARGUMENT_INVALID',`${label} is not an allowed value`);
}
function validateToolInput(spec,args){
  if(!args||typeof args!=='object'||Array.isArray(args))throw error('ARGUMENT_INVALID','Tool arguments must be an object');
  const schema=spec.inputSchema;
  for(const required of schema.required)if(!Object.hasOwn(args,required))throw error('ARGUMENT_REQUIRED',`${required} is required`);
  for(const key of Object.keys(args)){
    const property=schema.properties[key];
    if(!property)throw error('ARGUMENT_UNKNOWN',`Unexpected argument: ${key}`);
    validateSchemaValue(args[key],property,key);
  }
}

 // Cloudflare verifies user identity at the edge, but the origin MUST verify
 // Cf-Access-Jwt-Assertion too: Docker peers can bypass the edge.
 // The JWKS URL is configured and never derived from untrusted JWT claims.
 function cloudflareJwtVerifier({ issuer, audience, ownerEmail, fetchImpl=fetch }) {
   if (!issuer || !audience || !ownerEmail) return async()=>false;
   const fixedIssuer=issuer.replace(/\/$/, '');
   if (!/^https:\/\/[a-z0-9-]+\.cloudflareaccess\.com$/i.test(fixedIssuer))
     throw error('ACCESS_CONFIG_INVALID','Access issuer must be a Cloudflare Access HTTPS team domain');
   let cache={keys:[],until:0};
   const decode=(part)=>JSON.parse(Buffer.from(part,'base64url').toString('utf8'));
   return async(token)=>{
     if(typeof token!=='string' || token.length>8192) return false;
     const parts=token.split('.');
     if(parts.length!==3) return false;
     try {
       const hdr=decode(parts[0]), body=decode(parts[1]);
       if(hdr.alg!=='RS256' || typeof hdr.kid!=='string' || hdr.kid.length>256) return false;
       const now=Math.floor(Date.now()/1000);
       if(body.iss!==fixedIssuer || !([body.aud].flat().includes(audience)) ||
          typeof body.exp!=='number' || body.exp<=now ||
          (typeof body.nbf==='number' && body.nbf>now) ||
          (typeof body.iat==='number' && body.iat>now+60) ||
          typeof body.email!=='string' || body.email.toLowerCase()!==ownerEmail.toLowerCase()) return false;
       let key=cache.until>Date.now()?cache.keys.find(k=>k.kid===hdr.kid):undefined;
       if(!key){
         const r=await fetchImpl(fixedIssuer+'/cdn-cgi/access/certs',{
           headers:{accept:'application/json'},redirect:'error',signal:AbortSignal.timeout(3000)
         });
         if(!r.ok) return false;
         const data=await r.json();
         if(!Array.isArray(data.keys) || data.keys.length>16) return false;
         const keys=data.keys.filter(k=>k.kty==='RSA' && k.alg==='RS256' &&
           k.use==='sig' && typeof k.kid==='string' && typeof k.n==='string' && typeof k.e==='string');
         cache={keys,until:Date.now()+300000};
         key=keys.find(k=>k.kid===hdr.kid);
       }
       if(!key)return false;
       return verifySignature('RSA-SHA256',Buffer.from(parts[0]+'.'+parts[1]),
         createPublicKey({key,format:'jwk'}),Buffer.from(parts[2],'base64url'));
     } catch { return false; }
   };
 }
// Compatibility for MCP clients whose cached enum still contains the previous owner.
// Resolve aliases BEFORE constructing the API path; authorization still applies only
// to the two current repositories in REPOS and the current scoped GitHub App grant.
const LEGACY_REPO_ALIASES = new Map([
  ['miloszspyrka-code/harness-zar-i-szlif', 'jtrtdhrst/harness-zar-i-szlif'],
  ['miloszspyrka-code/zar-i-szlif', 'jtrtdhrst/zar-i-szlif'],
]);
function assertRepo(repo){
  const canonical = LEGACY_REPO_ALIASES.get(repo) ?? repo;
  if(!REPOS.has(canonical))throw error('REPO_DENIED','Repository is not explicitly allowlisted');
  return canonical;
}
export const NATIVE_QUERY_TOOLS=new Set(['search_code','search_commits','search_issues','search_pull_requests']);
export const NATIVE_UNSCOPED_TOOLS=new Set(['search_repositories','list_starred_repositories']);
export function scopeNativeTool(tool){
  if(!tool||typeof tool.name!=='string'||!tool.inputSchema||tool.annotations?.readOnlyHint!==true)return null;
  // Fail closed: expose only tools bound to an allowlisted repository or an
  // explicitly supported search-query shape. Unscoped and org-level readers
  // are filtered out.
  if(NATIVE_UNSCOPED_TOOLS.has(tool.name))return null;
  const schema=structuredClone(tool.inputSchema);
  if(schema.type!=='object'||!schema.properties)return null;
  const hasOwner=Object.hasOwn(schema.properties,'owner');
  const hasRepo=Object.hasOwn(schema.properties,'repo');
  if(NATIVE_QUERY_TOOLS.has(tool.name)){
    if(!Object.hasOwn(schema.properties,'query'))return null;
  }else if(!hasOwner||!hasRepo){
    return null;
  }
  if(schema.properties.owner?.type==='string')schema.properties.owner={...schema.properties.owner,enum:['jtrtdhrst']};
  if(schema.properties.repo?.type==='string')schema.properties.repo={...schema.properties.repo,enum:['harness-zar-i-szlif','zar-i-szlif']};
  schema.additionalProperties=false;
  return {...tool,inputSchema:schema};
}
function assertFilePath(path){
  if(typeof path!=='string' || !/^[A-Za-z0-9._-][A-Za-z0-9._\/-]{0,239}$/.test(path) ||
     path.includes('..') || path.includes('//') || path.endsWith('/') ||
     path.split('/').some(s=>s==='.' || s==='..')) throw error('PATH_DENIED','Unsafe repository file path');
  return path;
}
function assertPRNumber(n){
  if(!Number.isSafeInteger(n) || n<=0)throw error('PR_INVALID','Positive PR number required');
  return n;
}
function assertReadRef(ref){
  if(ref===undefined || ref===null || ref==='')return 'main';
  if(ref==='main')return ref;
  return assertBranch(ref);
}
function assertMessage(value,field,limit){
  if(typeof value!=='string' || !value.trim() || value.length>limit || [...value].some(c=>c.charCodeAt(0)<32 && ![9,10,13].includes(c.charCodeAt(0))))
    throw error('TEXT_INVALID',field+' must be nonempty bounded text');
  return value;
}
function assertSHA(sha){if(typeof sha!=='string'||!SHA.test(sha))throw error('SHA_INVALID','Exact 40-character SHA required');return sha;}
function assertBranch(branch){
  if(typeof branch!=='string'||!(/^[A-Za-z0-9][A-Za-z0-9._\/-]{0,120}$/).test(branch) || branch.includes('..') || branch.includes('//') || branch.endsWith('.lock') || branch==='ZARI-155' || /(^|\/)(main|master|ci-approved|release|production|prod|hold|archive|staging|hotfix|deploy|operator)(\/|$)/i.test(branch))throw error('BRANCH_DENIED','Unsafe or protected branch name');
  return branch;
}
function githubClient({token,getToken,fetchImpl=fetch}){
  return async(method,path,body)=>{
    const resolvedToken=getToken?await getToken():token;
    if(!resolvedToken)throw error('AUTH_NOT_CONFIGURED','A scoped GitHub App or fine-grained credential is required');
    const result=await fetchImpl(`https://api.github.com${path}`,{method,headers:{Accept:'application/vnd.github+json',Authorization:`Bearer ${resolvedToken}`,'X-GitHub-Api-Version':'2026-03-10','User-Agent':'github-ops-mcp/1.0',...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,redirect:'error'});
    if(!result.ok){
      let detail='';
      try{ detail=(await result.text()).slice(0,512); }catch{}
      const denied=error(`GITHUB_HTTP_${result.status}`,`GitHub API denied ${method} (${result.status})`);
      denied.status=result.status;
      denied.detail=detail;
      throw denied;
    }
    if(result.status===204)return {accepted:true};
    const text=await result.text();
    if(!text)return {accepted:true};
    try{
      const payload=JSON.parse(text),link=result.headers.get('link')??'';
      let nextPage=null;
      for(const part of link.split(',')){
        if(!/rel="next"/.test(part))continue;
        const match=part.match(/<([^>]+)>/);if(!match)continue;
        try{const next=new URL(match[1]);const value=Number(next.searchParams.get('page'));if(Number.isSafeInteger(value)&&value>0)nextPage=value;}catch{}
      }
      if(payload&&typeof payload==='object')Object.defineProperty(payload,PAGE_META,{value:{nextPage},enumerable:false});
      return payload;
    }catch{throw error('GITHUB_RESPONSE_INVALID',`GitHub returned invalid JSON for ${method}`);}
  };
}
export function makeServer(config={}) {
  const callerToken=config.callerToken??process.env.GITHUB_OPS_CALLER_TOKEN??'';
  const githubToken=config.githubToken??process.env.GITHUB_TOKEN??'';
  const writesEnabled=config.writesEnabled??(process.env.GITHUB_OPS_WRITES_ENABLED==='true');
  const nativeClient=Object.hasOwn(config,'nativeClient')?config.nativeClient:
    config.fetchImpl?null:new NativeGitHubMcpClient({token:githubToken});
  const pinnedBranches=new Set(config.pinnedBranches??(process.env.GITHUB_OPS_PINNED_BRANCHES??DEFAULT_PINNED_BRANCHES.join(',')).split(',').map(x=>x.trim()).filter(Boolean));
  const pushRemoteFor=config.pushRemoteFor??(repo=>`https://github.com/${repo}.git`);
  const gitBin=config.gitBin??'git';
  const workflows=new Set(config.workflows??(process.env.GITHUB_OPS_WORKFLOWS??'release-lanes-policy.yml').split(',').map(x=>x.trim()));
  const rerunWorkflows=new Set(config.rerunWorkflows??(process.env.GITHUB_OPS_RERUN_WORKFLOWS??'.github/workflows/github-ops-mcp-ci.yml').split(',').map(x=>x.trim()));
  const ensureWrite=()=>{
    if(!writesEnabled)throw error('WRITE_DISABLED','GitHub writes disabled by default');
    if(!githubToken)throw error('AUTH_NOT_CONFIGURED','GITHUB_TOKEN is required for GitHub writes');
  };
  const hasWriterCredential=()=>Boolean(githubToken);
  const ensureBranchWritable=branch=>{
    const b=assertBranch(branch);
    if(pinnedBranches.has(b))throw error('BRANCH_PINNED','Deployed branch is read-only');
    return b;
  };
  const fetchImpl=config.fetchImpl??fetch;
  const readGithubToken=async()=>githubToken;
  const api=githubClient({token:githubToken,fetchImpl});
  const writerApi=api;
  const readWriterToken=async()=>{
    if(!githubToken)throw error('AUTH_NOT_CONFIGURED','GITHUB_TOKEN is required for GitHub writes');
    return githubToken;
  };
  let nativeToolsPromise=null;
  const getNativeTools=async()=>{
    if(!nativeClient)return [];
    if(!nativeToolsPromise){
      nativeToolsPromise=nativeClient.listTools().then(rows=>{
        if(!Array.isArray(rows))throw error('NATIVE_MCP_TOOLS_INVALID','Native GitHub MCP tool catalog is invalid');
        const tools=rows.map(scopeNativeTool).filter(Boolean).filter(t=>!TOOLS.some(x=>x.name===t.name));
        return tools;
      }).catch(e=>{nativeToolsPromise=null;throw e;});
    }
    return nativeToolsPromise;
  };
  const scopeNativeArguments=(spec,args)=>{
    if(!args||typeof args!=='object'||Array.isArray(args))throw error('ARGUMENT_INVALID','Native tool arguments must be an object');
    for(const required of spec.inputSchema.required??[])
      if(!Object.hasOwn(args,required))throw error('ARGUMENT_REQUIRED',`${required} is required`);
    for(const key of Object.keys(args))
      if(!Object.hasOwn(spec.inputSchema.properties,key))throw error('ARGUMENT_UNKNOWN',`Unexpected argument: ${key}`);
    const scoped={...args},name=spec.name;
    const hasOwner=typeof scoped.owner==='string'&&scoped.owner.length>0;
    const hasRepo=typeof scoped.repo==='string'&&scoped.repo.length>0;
    if((scoped.owner!==undefined)!==hasOwner||(scoped.repo!==undefined)!==hasRepo)
      throw error('REPO_DENIED','Native GitHub repository scope is invalid');
    if(name==='custom_properties_read'&&(scoped.level!=='repository'||scoped.enterprise||scoped.org||!hasOwner||!hasRepo))
      throw error('REPO_DENIED','Only allowlisted repository custom properties may be read');
    if(name==='repository_ruleset_read'&&(scoped.level!=='repository'||scoped.enterprise||scoped.org||!hasOwner||!hasRepo))
      throw error('REPO_DENIED','Only allowlisted repository rulesets may be read');
    if(hasRepo){
      if(!hasOwner)throw error('REPO_DENIED','Native repository tool requires both owner and repo');
      const canonical=assertRepo(`${scoped.owner}/${scoped.repo}`);
      [scoped.owner,scoped.repo]=canonical.split('/');
    }else if(hasOwner||!NATIVE_QUERY_TOOLS.has(name)){
      throw error('REPO_DENIED','Native GitHub tool requires an allowlisted repository scope');
    }
    if(NATIVE_QUERY_TOOLS.has(name)){
      const query=String(scoped.query??'');
      const quote=String.fromCharCode(34),sentinel=String.fromCharCode(0);
      const normalized=query.replace(/([-\w.]+:)"([^"]*)"/g,function(all,prefix,value){return prefix+sentinel+value+sentinel;})
        .replaceAll(quote,"").replaceAll(sentinel,quote);
      if(normalized!==query&&(/\b(?:AND|OR|NOT)\b|[()]/i.test(normalized)||/repo\s*:/i.test(normalized)))
        throw error("REPO_DENIED","Native search query has ambiguous quote boundaries");
      // Search-query Boolean syntax and any ambiguous repo qualifier boundary
      // can weaken the repository filter added by the upstream search helper.
      if(/\b(?:AND|OR|NOT)\b|[()]/i.test(query))
        throw error('REPO_DENIED','Native search does not allow Boolean query operators');
      const qualifiers=[...query.matchAll(/repo\s*:/gi)];
      if(qualifiers.length){
        if(qualifiers.length!==1)throw error('REPO_DENIED','Native search must target exactly one repository');
        const qualifier=qualifiers[0],index=qualifier.index;
        const before=index===0?'':query[index-1];
        if((before&&!/\s/.test(before))||qualifier[0].toLowerCase()!=='repo:')
          throw error('REPO_DENIED','Native search repository filter has an ambiguous boundary');
        const valueStart=index+qualifier[0].length;
        const repoValue=query.slice(valueStart).split(/\s/,1)[0];
        if(!repoValue)throw error('REPO_DENIED','Native search repository filter is empty');
        const canonical=assertRepo(repoValue);
        if(hasRepo&&canonical!==`${scoped.owner}/${scoped.repo}`)
          throw error('REPO_DENIED','Native search query conflicts with the repository arguments');
        scoped.query=query.slice(0,index)+`repo:${canonical}`+query.slice(valueStart+repoValue.length);
      }else if(!hasRepo||name==='search_code'||name==='search_commits'){
        throw error('REPO_DENIED','Native search must target an allowlisted repository');
      }
    }
    const requiresRepo=(spec.inputSchema.required??[]).includes('repo');
    if(requiresRepo&&!hasRepo)throw error('REPO_DENIED','Native GitHub tool requires an allowlisted repository');
    return scoped;
  };
  const invokeNative=async(spec,args)=>{
    const scoped=scopeNativeArguments(spec,args);
    const result=await nativeClient.callTool(spec.name,scoped);
    if(result?.isError)throw error('NATIVE_GITHUB_ERROR','Native GitHub tool call failed');
    if(result?.structuredContent&&typeof result.structuredContent==='object'&&!Array.isArray(result.structuredContent))
      return result.structuredContent;
    return {content:Array.isArray(result?.content)?result.content:[]};
  };

  // REST PATCH checks fast-forward ancestry only. GraphQL updateRefs.beforeOid
  // binds the ref to its exact previous SHA, even after an ancestor rewind.
  const writerGraphqlRequest=async(query,variables,{denied='CAS_PROVIDER_DENIED',invalid='CAS_RESPONSE_INVALID'}={})=>{
    const token=await readWriterToken();
    const response=await (config.fetchImpl??fetch)('https://api.github.com/graphql',{
      method:'POST',redirect:'error',signal:AbortSignal.timeout(10000),
      headers:{Accept:'application/vnd.github+json',Authorization:'Bearer '+token,
        'Content-Type':'application/json','X-GitHub-Api-Version':'2026-03-10',
        'User-Agent':'github-ops-mcp/1.0'},
      body:JSON.stringify({query,variables})
    });
    if(!response.ok)throw error(denied,'Atomic GitHub GraphQL request was refused');
    try{return await response.json();}catch{throw error(invalid,'Invalid GitHub GraphQL response');}
  };
  const writerGraphql=async input=>{
    const operation='mutation BGHUpdateRefs($input: UpdateRefsInput!) { updateRefs(input: $input) { clientMutationId } }';
    const payload=await writerGraphqlRequest(operation,{input});
    if(!payload || !Array.isArray(payload.errors??[]) || payload.errors?.length)
      throw error('STALE_SHA','Exact ref SHA condition failed or atomic update was denied');
    if(payload.data?.updateRefs?.clientMutationId!==input.clientMutationId)
      throw error('CAS_UNCONFIRMED','GitHub did not confirm atomic expected-SHA update');
  };

  const accessIssuer=config.accessIssuer??process.env.CF_ACCESS_ISSUER??'';
  const accessAudience=config.accessAudience??process.env.CF_ACCESS_AUD??'';
  const accessOwnerEmail=config.accessOwnerEmail??process.env.CF_ACCESS_OWNER_EMAIL??'';
  const accessConfigured=Boolean(config.accessVerifier||(accessIssuer&&accessAudience&&accessOwnerEmail));
  const ingressConfigured=Boolean(callerToken||accessConfigured);
  const access=config.accessVerifier??cloudflareJwtVerifier({
    issuer:accessIssuer,audience:accessAudience,ownerEmail:accessOwnerEmail,
    fetchImpl:config.accessFetchImpl
  });
  const branchQ=branch=>branch.split('/').map(encodeURIComponent).join('/');
  const listPulls=async(root,state)=>{
    const items=[];
    for(let page=1;page<=20;page++){
      const batch=await api('GET',`${root}/pulls?state=${state}&per_page=100&page=${page}`);
      if(!Array.isArray(batch))throw error('PR_LIST_INVALID','GitHub pull request listing returned invalid data');
      items.push(...batch);
      if(batch.length<100)return items;
    }
    throw error('PR_PAGE_LIMIT','Cannot verify all GitHub pull requests');
  };
  const openHasRef=(items,branch,repo)=>items.some(pr=>pr.base?.ref===branch||(pr.head?.ref===branch&&pr.head?.repo?.full_name===repo));
  // Shared by preview and delete: exact SHA, unprotected, no open PR, and a
  // merged PR whose head SHA is exactly this branch head.
  async function branchDeleteEvidence(repo,root,branch,sha,{allowNoMerge=false}={}){
    const current=await api('GET',`${root}/branches/${branchQ(branch)}`);
    if(current.commit?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','Branch moved');
    if(current.protected)throw error('PROTECTED','GitHub reports branch protection');
    if(openHasRef(await listPulls(root,'open'),branch,repo))throw error('OPEN_PR','An open pull request uses this branch');
    // Match the immutable branch commit to its associated PR, rather than
    // relying solely on the repository-wide closed PR listing. A GitHub App
    // may see an incomplete closed feed; individual PR GET is authoritative.
    const associated=await api('GET',`${root}/commits/${sha}/pulls?per_page=100`);
    if(!Array.isArray(associated)||associated.length===100)
      throw error('PR_ASSOCIATIONS_UNVERIFIED','Commit-to-PR proof unavailable or truncated');
    const matchesIdentity=pr=>Number.isSafeInteger(pr?.number)&&pr.number>0&&
      Boolean(pr.merged_at)&&pr.base?.ref==='main'&&pr.head?.ref===branch&&
      pr.head?.sha?.toLowerCase()===sha&&pr.head?.repo?.full_name===repo;
    // GitHub can return merge_commit_sha=null for a merged PR's individual
    // GET while commit-associated PR evidence still carries its merge SHA.
    // Treat them as separate proofs, never as permission to skip ancestry.
    // Candidate identity is independent of merge SHA, which GitHub may omit.
    // Discovery is never deletion authorization; verify every candidate.
    const candidates=associated.filter(matchesIdentity);
    if(candidates.length===0){
      for(const pr of (await listPulls(root,'closed')).filter(matchesIdentity))candidates.push(pr);
    }
    let merged=null;
    for(const candidate of candidates){
      const verified=await api('GET',`${root}/pulls/${candidate.number}`);
      if(!matchesIdentity(verified)||verified.merged!==true||verified.state!=='closed')continue;
      const values=[candidate.merge_commit_sha,verified.merge_commit_sha];
      if(values.some(v=>v!=null&&!SHA.test(v)))continue;
      const known=values.filter(v=>v!=null).map(v=>v.toLowerCase());
      if(new Set(known).size>1)continue;
      let mergeSha=known[0]??null;
      if(!mergeSha){
        // The merged issue event carries GitHub's resulting commit ID even
        // if both PR projections omit it. Check its exact merge timestamp.
        const events=await api('GET',`${root}/issues/${candidate.number}/events?per_page=100`);
        if(!Array.isArray(events)||events.length===100)
          throw error('MERGE_EVENTS_UNVERIFIED','Merge event evidence missing or truncated');
        const proofs=events.filter(e=>e.event==='merged'&&
          e.created_at===verified.merged_at&&SHA.test(e.commit_id||''));
        if(proofs.length!==1)continue;
        const eventSha=proofs[0].commit_id.toLowerCase();
        if(mergeSha&&mergeSha!==eventSha)continue;
        mergeSha=eventSha;
      }
      if(!mergeSha)continue;
      merged={...verified,merge_commit_sha:mergeSha};
      break;
    }
        if(!merged){
      if(allowNoMerge&&candidates.length===0)return {current,merged:null};
      throw error('MERGE_NOT_VERIFIED','No individually verified merged PR for this exact branch SHA');
    }
    const cmp=await api('GET',`${root}/compare/${merged.merge_commit_sha}...main`);
    if(cmp.behind_by!==0)throw error('MERGE_NOT_REACHABLE','Merged PR commit not on current main');
    return {current,merged};
  }
  // GitHub reports 403 for the rules endpoint on app/plan limitations. A scope
  // denial or a 5xx means protection state is unknown, so deletion stops. The
  // one exception is GitHub saying outright that this repository cannot have
  // rulesets (private repository without GitHub Pro): then no rule of that kind
  // can exist, and classic protection is still enforced through the branch's
  // own `protected` flag, which is checked before this point.
  async function assertNoRules(repo,root,branch){
    let rules;
    try{ rules=await api('GET',`${root}/rules/branches/${branchQ(branch)}`); }
    catch(e){
      const planLimited=e.status===403&&/upgrade to github pro|make this repository public/i.test(e.detail||'');
      if(!planLimited)throw error('RULES_UNAVAILABLE',`Cannot verify repository rules (${e.code??'unknown'}); refusing to delete`);
      return {rules:'unavailable_on_plan',count:0};
    }
    if(!Array.isArray(rules))throw error('RULES_UNAVAILABLE','Repository rules reply is not a list');
    if(rules.length)throw error('RULES_PRESENT','Repository rules apply to this branch');
    return {rules:'none',count:rules.length};
  }
  async function branchDeleteSafety(repo,root,branch,sha){
    const current=await api('GET',`${root}/branches/${branchQ(branch)}`);
    if(current.commit?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','Branch moved');
    if(current.protected)throw error('PROTECTED','GitHub reports branch protection');
    if(openHasRef(await listPulls(root,'open'),branch,repo))throw error('OPEN_PR','An open pull request uses this branch');
    const repository=await api('GET',root);
    if(repository.default_branch===branch)throw error('PROTECTED','Default branch is protected');
    const rules=await assertNoRules(repo,root,branch);
    return {current,rules};
  }
  const pagination=(page=1,perPage=100)=>{
    if(!Number.isSafeInteger(page)||page<1||page>1000)throw error('PAGE_INVALID','Page must be an integer from 1 to 1000');
    if(!Number.isSafeInteger(perPage)||perPage<1||perPage>100)throw error('PER_PAGE_INVALID','per_page must be an integer from 1 to 100');
    return {page,perPage};
  };
  const paginationInfo=(value,page,perPage,count)=>{
    const next=value?.[PAGE_META]?.nextPage??null;
    return {page,per_page:perPage,count,truncated:next!==null,next_page:next,
      full_page_without_next_link:count===perPage&&next===null};
  };
  async function execute(name,p={}){
    const repo=assertRepo(p.repo);
    const root=`/repos/${repo}`;
    if(name==='github_diagnose_access'){
      const user=await api('GET','/user');
      if(typeof user?.login!=='string'||!Number.isSafeInteger(user?.id))
        throw error('GITHUB_IDENTITY_INVALID','GitHub /user returned an invalid identity');
      const probes={
        repository_metadata:`${root}`,
        branch_protection:`${root}/branches/main/protection`,
        rulesets:`${root}/rulesets?per_page=1`,
        actions_permissions:`${root}/actions/permissions`,
        workflow_artifacts:`${root}/actions/artifacts?per_page=1`,
        deployment_environments:`${root}/environments?per_page=1`,
        webhooks:`${root}/hooks?per_page=1`,
        releases:`${root}/releases?per_page=1`,
        tags:`${root}/tags?per_page=1`
      };
      const checks={};
      for(const [name,path] of Object.entries(probes)){
        try{await api('GET',path);checks[name]={status:'allowed',http_status:200};}
        catch(e){
          const status=e.status??null;
          checks[name]={status:status===401?'invalid_or_expired':status===403?'denied_or_plan_restricted':
            status===404&&name==='branch_protection'?'not_configured_or_hidden':status===404?'not_found_or_hidden':'error',
            http_status:status};
        }
      }
      return {identity:{login:user.login,id:user.id,type:user.type??null},repo,checks,
        token_source:'GITHUB_TOKEN',token_value_exposed:false,writes_verified:false,
        note:'HTTP reads verify only read access; write permissions are not claimed without a GitHub mutation.'};
    }
    if(EXTENSION_TOOL_NAMES.has(name))return executeExtension(name,p,{repo,root,api,writerApi,fetchImpl,readGithubToken,ensureWrite,ensureBranchWritable,assertSHA,assertPRNumber,assertFilePath,assertMessage,assertReadRef,writerGraphql,writerGraphqlRequest,writesEnabled,rerunWorkflows,listPulls});
    if(name==='github_repo_info'){
      const r=await api('GET',root);return {full_name:r.full_name,default_branch:r.default_branch,permissions:r.permissions,allow_auto_merge:r.allow_auto_merge,delete_branch_on_merge:Boolean(r.delete_branch_on_merge)};
    }
    if(name==='github_get_rulesets'){
      const list=await api('GET',`${root}/rulesets`);
      if(!Array.isArray(list))throw error('RULESETS_INVALID','GitHub ruleset listing returned invalid data');
      return {repo,rulesets:list,count:list.length};
    }
    if(name==='github_get_effective_main_rules'){
      const rules=await api('GET',`${root}/rules/branches/main`);
      if(!Array.isArray(rules))throw error('RULES_INVALID','GitHub effective rules response is invalid');
      return {repo,branch:'main',count:rules.length,rules};
    }
    if(name==='github_list_environments'){
      const result=await api('GET',`${root}/environments?per_page=100`);
      if(!Array.isArray(result?.environments)||!Number.isSafeInteger(result.total_count)||result.total_count<result.environments.length)
        throw error('ENVIRONMENTS_INVALID','GitHub deployment environment listing is invalid');
      return {repo,count:result.total_count,truncated:result.total_count>result.environments.length,
        environments:result.environments.map(e=>({name:e.name,
          protection_rules:Array.isArray(e.protection_rules)?e.protection_rules.map(r=>({
            type:r.type,prevent_self_review:r.prevent_self_review,wait_timer:r.wait_timer,
            reviewers:Array.isArray(r.reviewers)?r.reviewers.map(x=>({type:x.type,id:x.reviewer?.id,login:x.reviewer?.login,slug:x.reviewer?.slug})):undefined
          })):null,deployment_branch_policy:e.deployment_branch_policy??null}))};
    }
    if(name==='github_get_pr_reviews'){
      const number=assertPRNumber(p.pr_number),sha=assertSHA(p.expected_sha).toLowerCase();
      const pr=await api('GET',`${root}/pulls/${number}`);
      if(pr.head?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','PR head changed');
      const reviews=await api('GET',`${root}/pulls/${number}/reviews?per_page=100`);
      if(!Array.isArray(reviews))throw error('REVIEWS_INVALID','GitHub PR review list invalid');
      const current=await api('GET',`${root}/pulls/${number}`);
      if(current.head?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','PR head changed during review read');
      return {repo,number,head_sha:sha,author:pr.user?.login??null,count:reviews.length,truncated:reviews.length===100,
        reviews:reviews.map(r=>({id:r.id,reviewer:r.user?.login??null,state:r.state,commit_id:r.commit_id,submitted_at:r.submitted_at,
          matches_head:typeof r.commit_id==='string'&&r.commit_id.toLowerCase()===sha})),
        note:'Review evidence only; GitHub rules and authorized merge remain authoritative.'};
    }
    if(name==='github_get_actions_permissions')return api('GET',`${root}/actions/permissions`);
    if(name==='github_get_branch_protection'){
      try{return await api('GET',`${root}/branches/main/protection`);}
      catch(e){
        // 404 means no CLASSIC branch protection; an active repository ruleset
        // can still protect main. Never represent this as an unprotected branch.
        if(e.code==='GITHUB_HTTP_404')return {repo,classic_protection:false,
          ruleset_protection:'not_checked',
          note:'No classic branch protection endpoint; check github_get_rulesets before changing refs'};
        throw e;
      }
    }
    if(name==='github_get_deployments'){
      const sha=assertSHA(p.sha).toLowerCase();
      const {page,perPage}=pagination(p.page??1,p.per_page??30);
      const list=await api('GET',`${root}/deployments?sha=${sha}&per_page=${perPage}&page=${page}`);
      if(!Array.isArray(list))throw error('DEPLOYMENTS_INVALID','GitHub deployment listing returned invalid data');
      return {repo,sha,...paginationInfo(list,page,perPage,list.length),deployments:list};
    }
    if(name==='github_get_file'){
      const path=assertFilePath(p.path);
      const branch=assertReadRef(p.branch);
      const item=await api('GET',`${root}/contents/${path.split('/').map(encodeURIComponent).join('/')}?ref=${encodeURIComponent(branch)}`);
      if(item.type!=='file' || typeof item.content!=='string' || item.encoding!=='base64' || !SHA.test(item.sha||''))
        throw error('FILE_INVALID','GitHub returned no supported text file');
      if(item.size>131072)throw error('FILE_TOO_LARGE','Only text files <=128 KiB are supported');
      const raw=Buffer.from(item.content.replace(/\\s/g,''),'base64');
      if(raw.includes(0) || raw.toString('utf8').includes('\uFFFD'))throw error('FILE_BINARY','Binary files are not returned as text');
      return {repo,path,branch,sha:item.sha,size:item.size,content:raw.toString('utf8')};
    }
    if(name==='github_get_branch'){
      const branch=assertReadRef(p.branch);
      const b=await api('GET',`${root}/branches/${branchQ(branch)}`);
      return {repo,branch,sha:b.commit?.sha,protected:Boolean(b.protected)};
    }
    if(name==='github_list_branches'){
      const {page,perPage}=pagination(p.page??1,p.per_page??100);
      const rows=await api('GET',`${root}/branches?per_page=${perPage}&page=${page}`);
      if(!Array.isArray(rows))throw error('BRANCHES_INVALID','GitHub branch list invalid');
      return {repo,...paginationInfo(rows,page,perPage,rows.length),
        branches:rows.map(b=>({name:b.name,sha:b.commit?.sha,protected:Boolean(b.protected)}))};
    }
    if(name==='github_list_pull_requests'){
      const state=p.state??'open';
      if(!['open','closed','all'].includes(state))throw error('STATE_INVALID','PR state invalid');
      const {page,perPage}=pagination(p.page??1,p.per_page??50);
      const rows=await api('GET',`${root}/pulls?state=${state}&per_page=${perPage}&page=${page}`);
      if(!Array.isArray(rows))throw error('PR_LIST_INVALID','GitHub PR list invalid');
      return {repo,state,...paginationInfo(rows,page,perPage,rows.length),
        pull_requests:rows.map(pr=>({number:pr.number,title:pr.title,state:pr.state,draft:Boolean(pr.draft),
          head:pr.head?.ref,head_sha:pr.head?.sha,base:pr.base?.ref,merged:Boolean(pr.merged_at),url:pr.html_url}))};
    }
    if(name==='github_get_pull_request'){
      const number=assertPRNumber(p.pr_number);
      const pr=await api('GET',`${root}/pulls/${number}`);
      if(p.expected_sha && pr.head?.sha?.toLowerCase()!==assertSHA(p.expected_sha).toLowerCase())
        throw error('STALE_SHA','PR head changed');
      return {repo,number,title:pr.title,body:pr.body??'',state:pr.state,draft:Boolean(pr.draft),
        head:pr.head?.ref,head_sha:pr.head?.sha,base:pr.base?.ref,base_sha:pr.base?.sha,
        mergeable:pr.mergeable,mergeable_state:pr.mergeable_state,merged:Boolean(pr.merged),
        merge_commit_sha:pr.merge_commit_sha,url:pr.html_url};
    }
    if(name==='github_get_pr_files'){
      const number=assertPRNumber(p.pr_number);
      const {page,perPage}=pagination(p.page??1,p.per_page??100);
      const list=await api('GET',`${root}/pulls/${number}/files?per_page=${perPage}&page=${page}`);
      if(!Array.isArray(list))throw error('PR_FILES_INVALID','GitHub PR files invalid');
      const files=list.map(f=>({path:f.filename,status:f.status,additions:f.additions,deletions:f.deletions,
        blob_sha:f.sha,patch:typeof f.patch==='string'?f.patch.slice(0,5000):null,
        patch_available:typeof f.patch==='string',patch_truncated:typeof f.patch==='string'&&f.patch.length>5000}));
      return {repo,number,...paginationInfo(list,page,perPage,list.length),files_truncated:list.length===perPage,
        files};
    }
    if(name==='github_get_check_runs'){
      const sha=assertSHA(p.sha).toLowerCase();
      const {page,perPage}=pagination(p.page??1,p.per_page??100);
      const response=await api('GET',`${root}/commits/${sha}/check-runs?per_page=${perPage}&page=${page}`);
      if(!Array.isArray(response.check_runs))throw error('CHECKS_INVALID','GitHub checks invalid');
      return {repo,sha,page,per_page:perPage,count:response.check_runs.length,total_count:response.total_count,
        truncated:page*perPage<response.total_count,next_page:page*perPage<response.total_count?page+1:null,
        checks:response.check_runs.map(x=>({name:x.name,status:x.status,conclusion:x.conclusion,
          app:x.app?.slug,app_id:x.app?.id??null,url:x.details_url}))};
    }
    if(name==='github_get_workflow_runs'){
      const sha=assertSHA(p.sha).toLowerCase();
      const {page,perPage}=pagination(p.page??1,p.per_page??30);
      const response=await api('GET',`${root}/actions/runs?head_sha=${sha}&per_page=${perPage}&page=${page}`);
      if(!Array.isArray(response.workflow_runs))throw error('RUNS_INVALID','GitHub runs invalid');
      return {repo,sha,page,per_page:perPage,count:response.workflow_runs.length,total_count:response.total_count,
        truncated:page*perPage<response.total_count,next_page:page*perPage<response.total_count?page+1:null,
        runs:response.workflow_runs.map(x=>({id:x.id,name:x.name,head_sha:x.head_sha,status:x.status,
          conclusion:x.conclusion,url:x.html_url,run_attempt:x.run_attempt}))};
    }
    if(name==='github_create_branch'){
      const branch=ensureBranchWritable(p.branch),sha=assertSHA(p.expected_sha).toLowerCase();
      ensureWrite();
      const main=await api('GET',`${root}/branches/main`);
      if(main.commit?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','Main moved before branch creation');
      await writerApi('POST',`${root}/git/refs`,{ref:`refs/heads/${branch}`,sha});
      const current=await api('GET',`${root}/branches/${branchQ(branch)}`);
      if(current.commit?.sha?.toLowerCase()!==sha)throw error('READBACK_MISMATCH','Created ref does not match exact SHA');
      return {created:true,repo,branch,sha};
    }
    if(name==='github_commit_file'){
      const branch=ensureBranchWritable(p.branch),path=assertFilePath(p.path);
      const sha=assertSHA(p.expected_sha).toLowerCase();
      const content=assertMessage(p.content,'content',131072);
      const message=assertMessage(p.commit_message,'commit_message',256);
      ensureWrite();
      const prior=await api('GET',`${root}/branches/${branchQ(branch)}`);
      if(prior.commit?.sha?.toLowerCase()!==sha)throw error('STALE_SHA','Branch moved before file commit');
      if(prior.protected)throw error('PROTECTED','Protected branch is not writable');
      // Resolve file and base tree at an immutable commit, never at a moving branch.
      const base=await api('GET',`${root}/git/commits/${sha}`);
      if(!SHA.test(base.tree?.sha||''))throw error('BASE_TREE_INVALID','Commit has no valid tree');
      let existing=null;
      try{existing=await api('GET',`${root}/contents/${path.split('/').map(encodeURIComponent).join('/')}?ref=${sha}`);}
      catch(e){if(e.code!=='GITHUB_HTTP_404')throw e;}
      if(existing && (existing.type!=='file'||!SHA.test(existing.sha||'')))throw error('FILE_INVALID','Existing target is not a regular file');
      if(existing && (!p.blob_sha||assertSHA(p.blob_sha).toLowerCase()!==existing.sha.toLowerCase()))
        throw error('BLOB_SHA_REQUIRED','Exact current blob SHA required to update an existing file');
      if(!existing && p.blob_sha)throw error('FILE_CHANGED','Expected blob is missing');
      // Git object creation does not move any ref; only the final non-force
      // fast-forward succeeds if the branch still equals our exact parent.
      const blob=await writerApi('POST',`${root}/git/blobs`,{content,encoding:'utf-8'});
      if(!SHA.test(blob.sha||''))throw error('BLOB_CREATE_INVALID','GitHub returned no blob SHA');
      const tree=await writerApi('POST',`${root}/git/trees`,{
        base_tree:base.tree.sha,tree:[{path,mode:'100644',type:'blob',sha:blob.sha}]
      });
      if(!SHA.test(tree.sha||''))throw error('TREE_CREATE_INVALID','GitHub returned no tree SHA');
      const commit=await writerApi('POST',`${root}/git/commits`,{message,tree:tree.sha,parents:[sha]});
      if(!SHA.test(commit.sha||''))throw error('COMMIT_CREATE_INVALID','GitHub returned no commit SHA');

      const repoIdentity=await api('GET',root);
      if(repoIdentity.full_name!==repo || typeof repoIdentity.node_id!=='string' ||
         !/^[A-Za-z0-9_=-]{8,256}$/.test(repoIdentity.node_id))
        throw error('REPO_IDENTITY_INVALID','Cannot bind atomic ref update to verified repository');
      await writerGraphql({
        repositoryId:repoIdentity.node_id,
        clientMutationId:'bgh-'+commit.sha,
        refUpdates:[{name:'refs/heads/'+branch,beforeOid:sha,afterOid:commit.sha,force:false}]
      });
      const readback=await api('GET',`${root}/branches/${branchQ(branch)}`);
      if(readback.commit?.sha?.toLowerCase()!==commit.sha.toLowerCase())
        throw error('BRANCH_MOVED_AFTER_COMMIT','Branch advanced after this commit; refresh before next write');
      return {committed:true,repo,branch,path,commit_sha:commit.sha,blob_sha:blob.sha,created:!existing};
    }
    if(name==='github_convert_pr_to_draft'){
      // One-way HOLD projection only: there is deliberately no operation
      // that marks a PR ready or merges it, so a HOLD cannot be undone by
      // the same credential that records it.
      const number=assertPRNumber(p.pr_number),sha=assertSHA(p.expected_sha).toLowerCase();
      ensureWrite();
      const pr=await api('GET',`${root}/pulls/${number}`);
      if(pr.state!=='open'||pr.base?.ref!=='main'||pr.head?.sha?.toLowerCase()!==sha||
         pr.head?.repo?.full_name!==repo)
        throw error('STALE_SHA','PR missing or current head/base/repository has moved');
      if(pr.draft===true)return {repo,number,head_sha:sha,draft:true,changed:false};
      if(typeof pr.node_id!=='string'||!/^[A-Za-z0-9_=-]{8,256}$/.test(pr.node_id))
        throw error('PR_IDENTITY_INVALID','Cannot bind the draft transition to a verified pull request');
      const payload=await writerGraphqlRequest(
        'mutation($input: ConvertPullRequestToDraftInput!) { convertPullRequestToDraft(input: $input) { pullRequest { number isDraft } } }',
        {input:{pullRequestId:pr.node_id}},
        {denied:'DRAFT_PROVIDER_DENIED',invalid:'DRAFT_RESPONSE_INVALID'});
      if(!payload || (Array.isArray(payload.errors)&&payload.errors.length))
        throw error('DRAFT_PROVIDER_DENIED','GitHub refused the draft transition');
      const converted=payload.data?.convertPullRequestToDraft?.pullRequest;
      if(converted?.number!==number||converted?.isDraft!==true)
        throw error('DRAFT_UNCONFIRMED','GitHub did not confirm the draft transition');
      const readback=await api('GET',`${root}/pulls/${number}`);
      if(readback.draft!==true||readback.head?.sha?.toLowerCase()!==sha)
        throw error('DRAFT_READBACK_MISMATCH','Draft readback does not match the exact head');
      return {repo,number,head_sha:sha,draft:true,changed:true};
    }
    if(name==='github_preview_branch_delete'){
      // Preview abandoned, cancelled and merged refs with the same exact-SHA,
      // protection, no-open-PR and rules checks as github_delete_branch.
      const branch=ensureBranchWritable(p.branch),sha=assertSHA(p.expected_sha).toLowerCase();
      const {rules}=await branchDeleteSafety(repo,root,branch,sha);
      let closedPr=null,history='abandoned';
      let candidates=[];
      try{
        candidates=(await listPulls(root,'closed')).filter(pr=>pr.head?.ref===branch&&pr.head?.sha?.toLowerCase()===sha&&
          pr.head?.repo?.full_name===repo&&pr.base?.ref==='main');
      }catch{history='history_unavailable';}
      const associated=candidates.sort((a,b)=>Number(Boolean(b.merged_at))-Number(Boolean(a.merged_at)))[0];
      const evidence=await branchDeleteEvidence(repo,root,branch,sha,{allowNoMerge:true});
      if(evidence.merged){closedPr=evidence.merged.number;history='merged';}
      else if(associated){closedPr=associated.number;history='closed_unmerged';}
      // A configured but absent/expired writer file is not an available
      // deletion capability. A preview is read-only and must not disclose it.
      let writerReady=false;
      if(writesEnabled&&hasWriterCredential()){
        writerReady=await readWriterToken().then(()=>true,()=>false);
      }
      return {eligible:true,repo,branch,sha,history,closed_pr:closedPr,merged_pr:history==='merged'?closedPr:null,rules:rules.rules,
        deletion_supported:writerReady,
        note:'Preview covers abandoned, closed-unmerged/cancelled and merged branches. Delete only with github_delete_branch or github_delete_merged_branch using exact-SHA git --force-with-lease CAS; open PRs, protected/default/pinned branches and applicable rules are refused.'};
    }
    if(name==='github_delete_merged_branch'){
      const branch=ensureBranchWritable(p.branch),sha=assertSHA(p.expected_sha).toLowerCase();
      // Fail closed before any provider or git traffic.
      if(!writesEnabled)throw error('WRITE_DISABLED','GitHub writes disabled by default');
      if(!hasWriterCredential())throw error('GITHUB_TOKEN_MISSING','GITHUB_TOKEN is required for GitHub writes');
      const pushToken=await readWriterToken();
      const {merged}=await branchDeleteEvidence(repo,root,branch,sha);
      const rules=await assertNoRules(repo,root,branch);
      const lease=await deleteRefWithLease({remote:pushRemoteFor(repo),branch,expectedSha:sha,pushToken,gitBin});
      if(!lease.accepted)throw error(lease.code,`CAS delete refused (${lease.code}); the ref was not removed`);
      let stillThere=true;
      try{ await api('GET',`${root}/branches/${branchQ(branch)}`); }
      catch(e){ if(e.code==='GITHUB_HTTP_404')stillThere=false; else throw error('READBACK_UNAVAILABLE',`Deletion readback failed (${e.code??'unknown'})`); }
      if(stillThere)throw error('DELETE_NOT_CONFIRMED','Branch is still readable after a CAS delete');
      return {deleted:true,repo,branch,sha,merged_pr:merged.number,lease:'force-with-lease',rules:rules.rules,readback:'404'};
    }
    if(name==='github_delete_branch'){
      const branch=ensureBranchWritable(p.branch),sha=assertSHA(p.expected_sha).toLowerCase();
      if(!writesEnabled)throw error('WRITE_DISABLED','GitHub writes disabled by default');
      if(!hasWriterCredential())throw error('GITHUB_TOKEN_MISSING','GITHUB_TOKEN is required for GitHub writes');
      const pushToken=await readWriterToken();
      const {rules}=await branchDeleteSafety(repo,root,branch,sha);
      const lease=await deleteRefWithLease({remote:pushRemoteFor(repo),branch,expectedSha:sha,pushToken,gitBin});
      if(!lease.accepted)throw error(lease.code,`CAS delete refused (${lease.code}); the ref was not removed`);
      let stillThere=true;
      try{ await api('GET',`${root}/branches/${branchQ(branch)}`); }
      catch(e){ if(e.code==='GITHUB_HTTP_404')stillThere=false; else throw error('READBACK_UNAVAILABLE',`Deletion readback failed (${e.code??'unknown'})`); }
      if(stillThere)throw error('DELETE_NOT_CONFIRMED','Branch is still readable after a CAS delete');
      return {deleted:true,repo,branch,sha,lease:'force-with-lease',rules:rules.rules,readback:'404'};
    }
    // Disabled: workflow_dispatch with ref:main cannot atomically bind the requested SHA.
    if(name==='github_cancel_workflow_run'){
      const sha=assertSHA(p.expected_sha),runid=p.run_id;
      if(!Number.isSafeInteger(runid)||runid<1)throw error('RUN_INVALID','Positive numeric run ID required');
      ensureWrite();
      const run=await api('GET',`${root}/actions/runs/${runid}`);
      if(run.head_sha!==sha)throw error('STALE_SHA','Run SHA moved');
      const workflowName=run.path?.split('/').pop();
      if(!workflows.has(workflowName))throw error('WORKFLOW_DENIED','Run workflow is not allowlisted');
      if(!['queued','in_progress','waiting','requested','pending'].includes(run.status))throw error('RUN_TERMINAL','Cannot cancel a terminal run');
      await writerApi('POST',`${root}/actions/runs/${runid}/cancel`);
      return {cancel_requested:true,run_id:runid,head_sha:sha};
    }
    throw error('TOOL_UNKNOWN','Unknown tool');
  }
  const resourceUrl=config.resourceUrl??process.env.GITHUB_OPS_RESOURCE_URL??'https://github-ops-mcp.zariszlif.pl/mcp';
  const resourceMetadata=resourceUrl.replace(/\/mcp$/,'')+'/.well-known/oauth-protected-resource/mcp';
  const authChallenge='Bearer resource_metadata="'+resourceMetadata+'", error="invalid_token", error_description="Authenticate with Cloudflare Access OAuth"';
  const server=http.createServer(async(req,res)=>{
    const json=(status,obj)=>{res.writeHead(status,{'content-type':'application/json','cache-control':'no-store'});res.end(JSON.stringify(obj));};
    // Normalize path: clients may add a query string, trailing slash, or send DELETE on reconnect; strict req.url equality caused 404 session flapping.
    const urlPath=(()=>{try{return new URL(req.url,'http://internal').pathname.replace(/\/+$/,'')||'/';}catch{return req.url;}})();
    if(req.method==='GET'&&urlPath==='/health'){
      const configured=Boolean(githubToken);
      const writesConfigured=Boolean(writesEnabled&&configured);
      const ready=Boolean(ingressConfigured&&configured);
      return json(ready?200:503,{alive:true,ready,github_configured:configured,
        ingress_configured:ingressConfigured,writes_enabled:Boolean(writesEnabled),
        write_configured:writesConfigured,write_ready:false,
        write_gate:!writesEnabled?'WRITE_DISABLED':!configured?'GITHUB_TOKEN_MISSING':'PERMISSIONS_NOT_PROBED',
        permission_probe:'github_diagnose_access'});
    }
    if(urlPath==='/mcp'&&req.method==='GET'){res.writeHead(405,{'allow':'POST','cache-control':'no-store'});return res.end();}
    if(urlPath==='/mcp'&&req.method==='DELETE'){res.writeHead(204,{'cache-control':'no-store'});return res.end();}
    if(urlPath!=='/mcp'||req.method!=='POST')return json(404,{error:'not_found'});
    const bearer=req.headers.authorization?.match(/^Bearer (.+)$/)?.[1]??'';
    const bearerAuthorized=Boolean(callerToken&&secureEqual(bearer,callerToken));
    const accessAuthorized=bearerAuthorized?false:await access(req.headers['cf-access-jwt-assertion']);
    if(!bearerAuthorized&&!accessAuthorized){
      res.writeHead(401,{'content-type':'application/json','cache-control':'no-store','www-authenticate':authChallenge});
      return res.end(JSON.stringify({error:'invalid_token',error_description:'OAuth authentication required'}));
    }
    let messageId=null;
    try{
      let raw='';for await(const part of req){raw+=part;if(raw.length>65536)throw error('INPUT_LIMIT','Request exceeds size limit');}
      const v=JSON.parse(raw),id=v.id;messageId=id??null;
      if(v.jsonrpc!=='2.0'||typeof v.method!=='string')throw error('INVALID_REQUEST','Invalid JSON-RPC');
      if(v.method==='notifications/initialized')return json(202,{});
      if(v.method==='initialize')return json(200,{jsonrpc:'2.0',id,result:{protocolVersion:'2025-03-26',capabilities:{tools:{listChanged:false}},serverInfo:{name:'github-ops-mcp',version:'1.2.0'}}});
      if(v.method==='tools/list'){
        const all=[...TOOLS,...await getNativeTools()];
        return json(200,{jsonrpc:'2.0',id,result:{tools:all.map(({name,description,inputSchema})=>({name,description,
          securitySchemes:[{type:'oauth2',scopes:[]}],_meta:{securitySchemes:[{type:'oauth2',scopes:[]}]},inputSchema}))}});
      }
      if(v.method==='tools/call'){
        const name=v.params?.name;
        const nativeSpec=(await getNativeTools()).find(x=>x.name===name);
        const spec=nativeSpec??TOOLS.find(x=>x.name===name);
        if(!spec)
          throw error('TOOL_UNKNOWN','Tool not registered; removed tools stay disabled. Re-initialize the client tool list to reconcile a stale tool cache');
        const args=v.params?.arguments??{};
        const answer=nativeSpec?await invokeNative(nativeSpec,args):await (async()=>{
          validateToolInput(spec,args);
          return execute(name,args);
        })();
        // MCP requires structuredContent to be an object. A bare array is invalid.
        const structured=answer&&typeof answer==='object'&&!Array.isArray(answer)?answer:{result:answer??null};
        return json(200,{jsonrpc:'2.0',id,result:{content:[{type:'text',text:JSON.stringify(structured)}],structuredContent:structured}});
      }
      return json(200,{jsonrpc:'2.0',id,error:{code:-32601,message:'Method not found'}});
    }catch(e){return json(200,{jsonrpc:'2.0',id:messageId,result:{isError:true,content:[{type:'text',text:JSON.stringify({code:e.code??'BAD_REQUEST',message:e.message??'Request failed'})}]}});}
  });
  server.on('close',()=>{void nativeClient?.close?.();});
  return server;
}
if(process.argv[1]&&import.meta.url.endsWith(process.argv[1])){
  const port=Number(process.env.PORT??3000);
  makeServer().listen(port,'0.0.0.0',()=>console.log(`github-ops-mcp listening on port ${port}; credential values never logged`));
}

