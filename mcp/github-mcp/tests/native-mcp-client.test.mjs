import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { NativeGitHubMcpClient } from '../native-mcp-client.mjs';

function childProcessHarness({invalidInitialize=false,protocolOutput=null}={}){
  const requests=[];
  let child,kills=0;
  const spawnImpl=(command,args,options)=>{
    child=new EventEmitter();
    child.stdout=new EventEmitter();
    child.stderr=new EventEmitter();
    child.stdin={writable:true,write(line){
      const message=JSON.parse(line);requests.push(message);
      if(message.method==='notifications/initialized')return true;
      if(protocolOutput){queueMicrotask(()=>child.stdout.emit('data',Buffer.from(protocolOutput)));return true;}
      const result=message.method==='initialize'
        ?invalidInitialize?{protocolVersion:'2025-03-26'}:{protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'fake-github',version:'test'}}
        :message.method==='tools/list'
          ?{tools:[{name:'get_file_contents',description:'read',inputSchema:{type:'object',properties:{owner:{type:'string'}},required:['owner']}}]}
          :{content:[{type:'text',text:'ok'}],structuredContent:{ok:true}};
      queueMicrotask(()=>child.stdout.emit('data',Buffer.from(JSON.stringify({jsonrpc:'2.0',id:message.id,result})+'\n')));
      return true;
    }};
    child.kill=()=>{kills++;child.emit('close',0);return true;};
    child.spawnCall={command,args,options};
    return child;
  };
  return {spawnImpl,requests,get child(){return child;},get kills(){return kills;}};
}

test('native GitHub MCP child uses one PAT and serves tools/list plus tools/call over stdio',async()=>{
  const harness=childProcessHarness();
  const client=new NativeGitHubMcpClient({token:'pat-test-value',spawnImpl:harness.spawnImpl,command:'/server/github-mcp-server'});
  try{
    const tools=await client.listTools();
    assert.equal(tools[0].name,'get_file_contents');
    const result=await client.callTool('get_file_contents',{owner:'jtrtdhrst'});
    assert.deepEqual(result.structuredContent,{ok:true});
    assert.equal(harness.child.spawnCall.command,'/server/github-mcp-server');
    assert.deepEqual(harness.child.spawnCall.args,['stdio','--read-only','--toolsets=repos,issues,pull_requests,actions,governance']);
    assert.equal(harness.child.spawnCall.options.env.GITHUB_PERSONAL_ACCESS_TOKEN,'pat-test-value');
    assert.equal(harness.requests[0].method,'initialize');
    assert.equal(harness.requests[1].method,'notifications/initialized');
    assert.equal(harness.requests[2].method,'tools/list');
    assert.equal(harness.requests[3].method,'tools/call');
  }finally{await client.close();}
});

test('runtime native GitHub binary path cannot be replaced by an environment variable',async()=>{
  const prior=process.env.GITHUB_MCP_SERVER_BIN;
  process.env.GITHUB_MCP_SERVER_BIN='/tmp/untrusted-github-mcp-server';
  const harness=childProcessHarness();
  const client=new NativeGitHubMcpClient({token:'pat-test-value',spawnImpl:harness.spawnImpl});
  try{
    await client.listTools();
    assert.equal(harness.child.spawnCall.command,'/usr/local/bin/github-mcp-server');
  }finally{
    await client.close();
    if(prior===undefined)delete process.env.GITHUB_MCP_SERVER_BIN;else process.env.GITHUB_MCP_SERVER_BIN=prior;
  }
});

test('native GitHub MCP child is killed after malformed or oversized protocol output',async()=>{
  for(const [protocolOutput,code] of [
    ['not-json\n','NATIVE_MCP_RESPONSE_INVALID'],
    ['x'.repeat(2*1024*1024+1),'NATIVE_MCP_RESPONSE_TOO_LARGE']
  ]){
    const harness=childProcessHarness({protocolOutput});
    const client=new NativeGitHubMcpClient({token:'pat-test-value',spawnImpl:harness.spawnImpl});
    try{
      await assert.rejects(client.listTools(),{code});
      assert.equal(harness.kills,1,'fatal protocol response must terminate the credential-bearing child');
    }finally{await client.close();}
  }
});

test('native GitHub MCP startup failure kills the child process',async()=>{
  const harness=childProcessHarness({invalidInitialize:true});
  let killed=false;
  const spawnImpl=(...args)=>{
    const child=harness.spawnImpl(...args);
    const kill=child.kill;
    child.kill=(...killArgs)=>{killed=true;return kill(...killArgs);};
    return child;
  };
  const client=new NativeGitHubMcpClient({token:'pat-test-value',spawnImpl});
  try{
    await assert.rejects(client.listTools(),{code:'NATIVE_MCP_INIT_INVALID'});
    assert.equal(killed,true);
  }finally{await client.close();}
});
