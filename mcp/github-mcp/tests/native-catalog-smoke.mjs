import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { NativeGitHubMcpClient } from '../native-mcp-client.mjs';
import { NATIVE_QUERY_TOOLS, NATIVE_UNSCOPED_TOOLS, scopeNativeTool } from '../server.mjs';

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
  const exposed=tools.map(scopeNativeTool).filter(Boolean);
  assert.ok(exposed.length>=26,'scoped native catalog unexpectedly small');
  for(const name of NATIVE_UNSCOPED_TOOLS){
    const tool=tools.find(candidate=>candidate.name===name);
    if(tool)assert.equal(scopeNativeTool(tool),null,`unscoped tool exposed: ${name}`);
  }
  for(const tool of exposed){
    const props=tool.inputSchema.properties??{};
    const repoBound=Boolean(props.owner&&props.repo);
    const queryBound=NATIVE_QUERY_TOOLS.has(tool.name)&&Boolean(props.query);
    assert.ok(repoBound||queryBound,`unscoped upstream tool exposed: ${tool.name}`);
  }
  for(const name of ['list_issue_fields','list_issue_types']){
    const tool=exposed.find(candidate=>candidate.name===name);
    assert.ok(tool&&tool.inputSchema.properties?.owner&&tool.inputSchema.properties?.repo,`${name} must be repository-bound`);
  }
  console.log(`native GitHub MCP child E2E: initialize + tools/list; 28 read-only upstream tools, ${exposed.length} repository-scoped exposed`);
}finally{
  await client.close();
}