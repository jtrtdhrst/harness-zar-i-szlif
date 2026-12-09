const ORIGIN = "https://paperclip.zariszlif.pl";
const PATH = "/mcp/oauth/authorize";
const CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect";
const SCOPES = ["paperclip:read", "paperclip:write", "paperclip:configure"];
const escapeHtml = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function digest(s) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(s))), b=>b.toString(16).padStart(2,"0")).join("");
}
export async function handle(request, env, upstream = fetch) {
  const url = new URL(request.url);
  const preview = env.PREVIEW_MODE === "1";
  if (url.origin !== (preview ? env.PREVIEW_ORIGIN : ORIGIN)) {
    return new Response("Not found", {status:404});
  }
  const pass = () => preview
    ? new Response(null,{status:204,headers:{"X-Preview-Result":"would-forward","Cache-Control":"no-store"}})
    : upstream(request);
  if (request.method !== "GET" || url.pathname !== PATH) return pass();
  const p = url.searchParams;
  if (url.search.length > 12000 || new Set(p.keys()).size !== [...p.keys()].length) return pass();
  const scope = (p.get("scope") || "").trim().split(/\s+/);
  if (scope.length !== SCOPES.length || new Set(scope).size !== SCOPES.length ||
      !SCOPES.every(s=>scope.includes(s))) return pass();
  const client = p.get("client_id") || "";
  const state = p.get("state") || "";
  if (!client || client.length > 2048 || !state || state.length > 2048 ||
      !/^[a-f0-9]{64}$/.test(env.OAUTH_CLIENT_ID_SHA256 || "") ||
      (await digest(client)) !== env.OAUTH_CLIENT_ID_SHA256 ||
      p.get("redirect_uri") !== CALLBACK || p.get("resource") !== ORIGIN + "/mcp/paperclip" ||
      p.get("response_type") !== "code" || p.get("code_challenge_method") !== "S256" ||
      !/^[A-Za-z0-9_-]{43}$/.test(p.get("code_challenge") || "")) return pass();
  // Never create a grant or handle credentials here. Explicit user opt-in precedes the
  // original Paperclip login/organization/permission consent and PKCE exchange.
  const fields = [...p.entries()].map(([key,value]) =>
    '<input type="hidden" name="' + escapeHtml(key) + '" value="' +
    escapeHtml(key === "scope" ? scope.join(" ") + " offline_access" : value) + '">').join("");
  const html = '<!doctype html><html lang="pl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Paperclip — odnawianie dostępu</title><body><main><h1>Odnawialny dostęp ChatGPT do Paperclip</h1><p>Obecny klient prosi o dostęp na 15 minut. Możesz dodatkowo zezwolić na odnawianie sesji przez token odświeżający (ważny do 30 dni, rotowany przy odnowieniu). Dostęp można odwołać w Paperclip. Uprawnienia organizacji i operacji zatwierdzisz na kolejnym, oryginalnym ekranie Paperclip.</p><form method="get" action="' + PATH + '">' + fields + '<button type="submit">Zezwalam na odnawianie dostępu i przechodzę do Paperclip</button></form><p>Aby odmówić, zamknij to okno. Samo otwarcie tej strony nie nadaje dostępu.</p></main></body></html>';
  return new Response(html,{status:200,headers:{
    "Content-Type":"text/html; charset=utf-8",
    "Cache-Control":"no-store, private",
    "Referrer-Policy":"no-referrer",
    "Content-Security-Policy":"default-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options":"nosniff",
    "X-Frame-Options":"DENY",
    "X-Paperclip-OAuth-Consent":"explicit-opt-in"
  }});
}
export default { fetch(request, env) { return handle(request, env); } };
