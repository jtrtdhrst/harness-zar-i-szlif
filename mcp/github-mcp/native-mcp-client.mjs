import { spawn } from 'node:child_process';

const TOOLSETS='repos,issues,pull_requests,actions,governance';
const rpcError=(code,message)=>Object.assign(new Error(message),{code});

export class NativeGitHubMcpClient {
  constructor({token='',command='/usr/local/bin/github-mcp-server',
    spawnImpl=spawn,timeoutMs=120000}={}){
    this.token=token;
    this.command=command;
    this.spawnImpl=spawnImpl;
    this.timeoutMs=timeoutMs;
    this.child=null;
    this.starting=null;
    this.ready=false;
    this.closed=false;
    this.counter=0;
    this.buffer='';
    this.pending=new Map();
  }

  async #start(){
    if(this.closed)throw rpcError('NATIVE_MCP_CLOSED','Native GitHub MCP client is closed');
    if(this.ready)return;
    if(this.starting)return this.starting;
    this.starting=(async()=>{
      const env={PATH:process.env.PATH??'/usr/local/bin:/usr/bin:/bin',HOME:'/tmp',NO_COLOR:'1'};
      if(this.token)env.GITHUB_PERSONAL_ACCESS_TOKEN=this.token;
      let child;
      try{
        child=this.spawnImpl(this.command,['stdio','--read-only',`--toolsets=${TOOLSETS}`],
          {env,stdio:['pipe','pipe','pipe'],windowsHide:true});
      }catch{
        throw rpcError('NATIVE_MCP_START_FAILED','Native GitHub MCP process could not start');
      }
      this.child=child;
      child.stdout?.on('data',chunk=>{if(this.child===child)this.#onData(chunk);});
      // Child diagnostics are deliberately consumed and never returned.
      child.stderr?.on('data',()=>{});
      child.on('error',()=>{if(this.child===child)this.#fail(rpcError('NATIVE_MCP_PROCESS_FAILED','Native GitHub MCP process failed'),child);});
      child.on('close',()=>{
        if(!this.closed&&this.child===child)
          this.#fail(rpcError('NATIVE_MCP_PROCESS_CLOSED','Native GitHub MCP process closed'),child);
      });
      const initialized=await this.#writeRequest('initialize',{
        protocolVersion:'2025-03-26',capabilities:{},clientInfo:{name:'github-ops-mcp',version:'2.0.0'}
      });
      if(!initialized?.protocolVersion||!initialized?.capabilities)
        throw rpcError('NATIVE_MCP_INIT_INVALID','Native GitHub MCP initialization response is invalid');
      this.#writeNotification('notifications/initialized');
      this.ready=true;
    })();
    try{await this.starting;}
    catch(e){this.#fail(e);throw e;}
    finally{this.starting=null;}
  }

  #writeNotification(method,params={}){
    if(!this.child?.stdin?.writable)return;
    this.child.stdin.write(JSON.stringify({jsonrpc:'2.0',method,params})+'\n');
  }

  #writeRequest(method,params={}){
    if(!this.child?.stdin?.writable)return Promise.reject(rpcError('NATIVE_MCP_UNAVAILABLE','Native GitHub MCP input is unavailable'));
    const id=`github-ops-${++this.counter}`;
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{
        this.pending.delete(id);
        reject(rpcError('NATIVE_MCP_TIMEOUT','Native GitHub MCP request timed out'));
      },this.timeoutMs);
      this.pending.set(id,{resolve,reject,timer});
      try{this.child.stdin.write(JSON.stringify({jsonrpc:'2.0',id,method,params})+'\n');}
      catch{
        clearTimeout(timer);this.pending.delete(id);
        reject(rpcError('NATIVE_MCP_WRITE_FAILED','Native GitHub MCP request could not be sent'));
      }
    });
  }

  #onData(chunk){
    this.buffer+=Buffer.from(chunk).toString('utf8');
    if(this.buffer.length>2*1024*1024){
      this.buffer='';
      this.#fail(rpcError('NATIVE_MCP_RESPONSE_TOO_LARGE','Native GitHub MCP response exceeded the limit'));
      return;
    }
    while(true){
      const newline=this.buffer.indexOf('\n');
      if(newline<0)return;
      const line=this.buffer.slice(0,newline).trim();
      this.buffer=this.buffer.slice(newline+1);
      if(!line)continue;
      let message;
      try{message=JSON.parse(line);}catch{
        this.#fail(rpcError('NATIVE_MCP_RESPONSE_INVALID','Native GitHub MCP returned invalid JSON-RPC'));
        return;
      }
      if(message.id===undefined||message.id===null)continue;
      const pending=this.pending.get(String(message.id));
      if(!pending)continue;
      clearTimeout(pending.timer);this.pending.delete(String(message.id));
      if(message.error)pending.reject(rpcError('NATIVE_MCP_RPC_ERROR','Native GitHub MCP rejected the request'));
      else pending.resolve(message.result);
    }
  }

  #fail(reason,failedChild=this.child){
    if(failedChild&&this.child!==failedChild)return;
    const child=failedChild??this.child;
    this.ready=false;
    if(this.child===child)this.child=null;
    this.buffer='';
    for(const pending of this.pending.values()){
      clearTimeout(pending.timer);pending.reject(reason);
    }
    this.pending.clear();
    try{child?.kill?.();}catch{}
  }

  async #request(method,params={}){
    await this.#start();
    return this.#writeRequest(method,params);
  }

  async listTools(){
    const result=await this.#request('tools/list',{});
    if(!Array.isArray(result?.tools))throw rpcError('NATIVE_MCP_TOOLS_INVALID','Native GitHub MCP tool catalog is invalid');
    return result.tools;
  }

  async callTool(name,args={}){
    const result=await this.#request('tools/call',{name,arguments:args});
    if(!result||typeof result!=='object')throw rpcError('NATIVE_MCP_RESULT_INVALID','Native GitHub MCP tool result is invalid');
    return result;
  }

  async close(){
    this.closed=true;
    this.#fail(rpcError('NATIVE_MCP_CLOSED','Native GitHub MCP client is closed'));
  }
}

export { TOOLSETS as NATIVE_GITHUB_TOOLSETS };
