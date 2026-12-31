import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { NativeGitHubMcpClient } from '../native-mcp-client.mjs';

const dockerImage=process.env.GITHUB_MCP_E2E_DOCKER_IMAGE;
const spawnImpl=dockerImage
  ?(_command,args,options)=>spawn('docker',['run','--rm','-i','--entrypoint','/server/github-mcp-server',dockerImage,...args],options)
  :undefined;
const client=new NativeGitHubMcpClient({token:'',spawnImpl});
try{
  const tools=await client.listTools();
  assert.equal(tools.length,28,'pinned upstream tool catalog changed');
  assert.ok(tools.every(tool=>tool.annotations?.readOnlyHint===true),'upstream exposed a non-read-only tool');
  for(const name of ['get_file_contents','repository_ruleset_read','actions_list','pull_request_read'])
    assert.ok(tools.some(tool=>tool.name===name),`upstream tool missing: ${name}`);
  console.log('native GitHub MCP child E2E: initialize + tools/list; 28 read-only upstream tools');
}finally{
  await client.close();
}
