// plasmic-mcp: cienki semantyczny adapter nad WAB REST (Etap 1).
// Transport: stdio (OpenCode) i/lub Streamable HTTP na 127.0.0.1 (v0) — Etap 2.
// Chrome/CDP nie jest używane: WAB REST w zupełności wystarcza.
import { PlasmicClient } from "@design-stack/plasmic-client";
import { serve } from "@design-stack/mcp-server";
import { probeStateDir } from "@design-stack/contracts/state";
import { plasmicTools, type PlasmicCtx } from "./tools.ts";
import { publishedReadTools } from "./published-read-tools.ts";

const env = (k: string, d?: string) => process.env[k] ?? d;
const req = (k: string) => {
  const v = process.env[k];
  if (!v) throw new Error(`missing env ${k}`);
  return v;
};

const PLASMIC_BASE_URL = (
  process.env.PLASMIC_BASE_URL ??
  `http://${process.env.PLASMIC_HOST ?? "plasmic-wab"}:${process.env.PLASMIC_PORT ?? "3004"}`
).replace(/\/$/, "");

// Fixed published read-only deployment for independent Product QA. It exposes
// only the two published read tools and never the WAB editor surface.
const publishedReadOnly = env("PLASMIC_PUBLISHED_READ_ONLY", "") === "1";

const client = new PlasmicClient({
  baseUrl: PLASMIC_BASE_URL,
  email: env("PLASMIC_EMAIL"),
  password: env("PLASMIC_PASSWORD"),
  teamToken: env("PLASMIC_TEAM_TOKEN"),
});

const ctx: PlasmicCtx = {
  client,
  stateDir: env("PLASMIC_STATE_DIR", "./var/plasmic-mcp") as string,
  auditFile:
    env("PLASMIC_AUDIT_FILE") ??
    `${env("PLASMIC_STATE_DIR", "./var/plasmic-mcp")}/audit.jsonl`,
  agent: env("PAPERCLIP_AGENT_ID"),
  run: env("PAPERCLIP_RUN_ID"),
  // Read-only capability probes (data-query support, build/version) use this
  // public base URL and never send a token or session cookie to it.
  wabBaseUrl: PLASMIC_BASE_URL,
  publishedRead: { projectToken: env("PLASMIC_PUBLIC_API_TOKEN") },
};

// /state jest wolumenem montowanym do obrazu działającego jako uid 10001.
// Wolumen utworzony wcześniej przez obraz root-owned daje EACCES przy pierwszym
// zapisie znacznika "seen". Nie blokujemy startu (narzędzia read-only nadal
// działają), ale nazywamy problem od razu w logu i w /ready.
// The published read-only deployment never writes state.
if (!publishedReadOnly) {
  const probe = await probeStateDir(ctx.stateDir);
  if (!probe.ok) {
    console.error(`[plasmic] STATE_DIR not writable: ${probe.detail}`);
  }
}

const httpPort = env("MCP_HTTP_PORT") ? Number(env("MCP_HTTP_PORT")) : undefined;
const authTokens: string[] = [
  env("MCP_AUTH_TOKEN", ""),
  ...(env("MCP_AUTH_TOKENS", "")?.split(",") ?? []),
].filter((t): t is string => !!t);

await serve({
  name: "plasmic",
  version: "0.1.0",
  tools: publishedReadOnly ? publishedReadTools(ctx) : plasmicTools(ctx),
  httpPort,
  authTokens,
  readyChecks: publishedReadOnly
    ? {
        wab: async () => {
          try {
            const res = await fetch(`${PLASMIC_BASE_URL}/healthcheck`);
            return { ok: res.ok };
          } catch (e) {
            return { ok: false, detail: String(e).slice(0, 150) };
          }
        },
        // Presence only; the value itself is never reported.
        publishedReadToken: async () => ({
          ok: !!env("PLASMIC_PUBLIC_API_TOKEN"),
          detail: env("PLASMIC_PUBLIC_API_TOKEN")
            ? undefined
            : "PLASMIC_PUBLIC_API_TOKEN is not configured",
        }),
      }
    : {
        wab: async () => {
          try {
            const res = await fetch(`${PLASMIC_BASE_URL}/healthcheck`);
            return { ok: res.ok };
          } catch (e) {
            return { ok: false, detail: String(e).slice(0, 150) };
          }
        },
        plasmicSession: async () => {
          try {
            await client.listProjects();
            return { ok: true };
          } catch (e) {
            return { ok: false, detail: String(e).slice(0, 150) };
          }
        },
        // Zapis znacznika "seen"/audytu/locków wymaga zapisywalnego /state.
        stateDir: () => probeStateDir(ctx.stateDir),
      },
});
