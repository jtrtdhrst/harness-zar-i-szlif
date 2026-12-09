import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import worker, {handle} from "./worker.mjs";
const origin="https://paperclip.zariszlif.pl";
const client="https://example.invalid/synthetic-chatgpt-client";
const env={OAUTH_CLIENT_ID_SHA256:createHash("sha256").update(client).digest("hex")};
const query=new URLSearchParams({client_id:client,redirect_uri:"https://chatgpt.com/connector_platform_oauth_redirect",resource:origin+"/mcp/paperclip",response_type:"code",scope:"paperclip:read paperclip:write paperclip:configure",state:'state<&"test',code_challenge:"A".repeat(43),code_challenge_method:"S256"});
const request=(q=query,path="/mcp/oauth/authorize",method="GET")=>new Request(origin+path+"?"+q,{method});
let forwards=0;
const upstream=async req=>{forwards++;return new Response(req.url,{status:202})};
test("consent is explicit; no upstream request before opt-in; state is escaped",async()=>{
 const before=forwards;const res=await handle(request(),env,upstream);const body=await res.text();
 assert.equal(res.status,200);assert.equal(forwards,before);
 assert.equal(res.headers.get("X-Paperclip-OAuth-Consent"),"explicit-opt-in");
 assert.match(res.headers.get("Cache-Control"),/no-store/);
 assert.equal(res.headers.get("Referrer-Policy"),"no-referrer");
 assert.match(body,/paperclip:configure offline_access/);assert.match(body,/state&lt;&amp;&quot;test/);
 assert.ok(!body.includes('state<&"test'));assert.match(body,/Zezwalam/);
 assert.match(body,/name="code_challenge" value="A{43}"/);
});
test("approved request with offline_access forwards unchanged",async()=>{
 const q=new URLSearchParams(query);q.set("scope",q.get("scope")+" offline_access");
 const req=request(q);const res=await handle(req,env,upstream);
 assert.equal(res.status,202);assert.equal(await res.text(),req.url);
});
for (const [field,value] of [["client_id","wrong"],["redirect_uri","https://evil.invalid"],["resource",origin+"/mcp/runner"],["response_type","token"],["code_challenge","wrong"],["code_challenge_method","plain"],["state",""],["scope","paperclip:read"],["scope","paperclip:read paperclip:write paperclip:configure extra"]]){
 test("no scope modification for "+field+"="+value,async()=>{
  const q=new URLSearchParams(query);q.set(field,value);
  const res=await handle(request(q),env,upstream);assert.equal(res.status,202);
 });
}
test("duplicates and non-authorization routes are not modified",async()=>{
 const q=new URLSearchParams(query);q.append("scope",q.get("scope"));
 assert.equal((await handle(request(q),env,upstream)).status,202);
 assert.equal((await handle(request(query,"/mcp/oauth/token","POST"),env,upstream)).status,202);
});
test("preview does not contact the real OAuth server",async()=>{
 const e={...env,PREVIEW_MODE:"1",PREVIEW_ORIGIN:"https://preview.example.invalid"};
 const before=forwards;const q=new URLSearchParams(query);q.set("scope",q.get("scope")+" offline_access");
 const r=await handle(new Request(e.PREVIEW_ORIGIN+"/mcp/oauth/authorize?"+q),e,upstream);
 assert.equal(r.status,204);assert.equal(forwards,before);
 assert.equal((await handle(request(),e,upstream)).status,404);
});
test("missing client binding fails closed for augmentation",async()=>{
 assert.equal((await handle(request(),{},upstream)).status,202);
});

test("deployed Worker entrypoint renders consent without contacting upstream", async () => {
 const result = await worker.fetch(request(), env);
 assert.equal(result.status, 200);
 assert.equal(result.headers.get("X-Paperclip-OAuth-Consent"), "explicit-opt-in");
 assert.match(await result.text(), /offline_access/);
});
