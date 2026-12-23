// Fixed published read-only Plasmic path for independent Product QA.
//
// The path must use ONLY the project public API token against the published
// loader routes of the existing WAB host: no editor session cookie, no team
// token, no draft-revision call, no write and no caller-selected project/host.
import assert from "node:assert/strict";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, it } from "node:test";
import {
  PRODUCT_PLASMIC_PROJECT_ID,
  readPublishedProject,
  renderPublishedComponent,
} from "../services/plasmic-mcp/published-read-tools.ts";

const DESIGN_STACK_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const TOKEN = "fixture-public-token-not-a-real-secret";
const WRONG_TOKEN = "wrong-token-value";
const SITE = {
  site: {
    components: [
      { name: "Home", pageMeta: { path: "/" } },
      { name: "Panel użytkownika", pageMeta: { path: "/panel" } },
      { name: "AuthCard" },
    ],
  },
};

type RecordedRequest = { method: string; path: string; headers: Record<string, string> };

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function mockLoader() {
  const requests: RecordedRequest[] = [];
  const fetchImpl: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const headers = (init?.headers ?? {}) as Record<string, string>;
    requests.push({
      method: init?.method ?? "GET",
      path: url.pathname + url.search,
      headers,
    });
    const tokenHeader = headers["x-plasmic-api-project-tokens"];
    if (!tokenHeader) return json({ error: { message: "Missing API token" } }, 401);
    if (tokenHeader !== `${PRODUCT_PLASMIC_PROJECT_ID}:${TOKEN}`) {
      // Echo the credential on purpose: the adapter must redact it.
      return json({ error: { message: `Invalid token ${tokenHeader}` } }, 401);
    }
    const reprPublished = `/api/v1/loader/repr-v3/published/${PRODUCT_PLASMIC_PROJECT_ID}`;
    if (url.pathname === reprPublished) {
      return new Response(null, {
        status: 302,
        headers: {
          location: `/api/v1/loader/repr-v3/versioned/${PRODUCT_PLASMIC_PROJECT_ID}@1.2.3`,
        },
      });
    }
    if (
      url.pathname ===
      `/api/v1/loader/repr-v3/versioned/${PRODUCT_PLASMIC_PROJECT_ID}@1.2.3`
    ) {
      return json(SITE);
    }
    const html = url.pathname.match(
      new RegExp(`^/api/v1/loader/html/published/${PRODUCT_PLASMIC_PROJECT_ID}/([^/]+)$`),
    );
    if (html) {
      return new Response(null, {
        status: 302,
        headers: {
          location: `/api/v1/loader/html/versioned/${PRODUCT_PLASMIC_PROJECT_ID}@1.2.3/${html[1]}?embedHydrate=1&hydrate=1`,
        },
      });
    }
    if (
      url.pathname.startsWith(
        `/api/v1/loader/html/versioned/${PRODUCT_PLASMIC_PROJECT_ID}@1.2.3/`,
      )
    ) {
      return json({ html: '<div data-fixture="published">ok</div>' });
    }
    return json({ error: { message: `unmocked ${url.pathname}` } }, 404);
  };
  return { fetchImpl, requests };
}

const baseOpts = (fetchImpl: typeof fetch, projectToken: string | undefined = TOKEN) => ({
  baseUrl: "https://wab.example.test",
  projectToken,
  fetchImpl,
});

describe("fixed published Plasmic read path", () => {
  it("reads only the fixed project with the public token and reports version/inventory", async () => {
    const { fetchImpl, requests } = mockLoader();
    const out = await readPublishedProject(baseOpts(fetchImpl));
    assert.equal(out.projectId, PRODUCT_PLASMIC_PROJECT_ID);
    assert.equal(out.publishedVersion, "1.2.3");
    assert.equal(out.componentCount, 3);
    assert.equal(out.pageCount, 2);
    assert.equal(
      out.components.find((c) => c.name === "Panel użytkownika")?.path,
      "/panel",
    );
    assert.equal(out.siteDigest.length, 16);
    assert.ok(requests.length >= 2);
    for (const request of requests) {
      assert.equal(request.method, "GET", "the published path never writes");
      assert.match(request.path, new RegExp(PRODUCT_PLASMIC_PROJECT_ID));
      assert.equal(request.headers.cookie, undefined, "no editor session cookie");
      assert.equal(request.headers.authorization, undefined);
      assert.equal(request.headers["x-plasmic-team-token"], undefined);
    }
  });

  it("fails closed without the public token and performs no request", async () => {
    const { fetchImpl, requests } = mockLoader();
    await assert.rejects(
      readPublishedProject({
        baseUrl: "https://wab.example.test",
        projectToken: undefined,
        fetchImpl,
      }),
      /PUBLISHED_READ_TOKEN_MISSING/,
    );
    assert.equal(requests.length, 0);
  });

  it("never leaks the token from an upstream error", async () => {
    const { fetchImpl } = mockLoader();
    await assert.rejects(
      readPublishedProject(baseOpts(fetchImpl, WRONG_TOKEN)),
      (error: Error) => {
        assert.match(error.message, /PLASMIC_PUBLISHED_HTTP_401/);
        assert.doesNotMatch(error.message, new RegExp(WRONG_TOKEN));
        return true;
      },
    );
  });

  it("rejects a redirect outside the loader path on the fixed host", async () => {
    const requests: string[] = [];
    const fetchImpl: typeof fetch = async (input) => {
      requests.push(String(input));
      return new Response(null, {
        status: 302,
        headers: { location: "https://evil.example/collect" },
      });
    };
    await assert.rejects(
      readPublishedProject(baseOpts(fetchImpl)),
      /PLASMIC_PUBLISHED_UNEXPECTED_REDIRECT/,
    );
    assert.equal(requests.length, 1, "the foreign redirect is never followed");
  });

  it("renders one component of the fixed project's published revision", async () => {
    const { fetchImpl, requests } = mockLoader();
    const out = await renderPublishedComponent(baseOpts(fetchImpl), "Panel użytkownika");
    assert.equal(out.projectId, PRODUCT_PLASMIC_PROJECT_ID);
    assert.equal(out.publishedVersion, "1.2.3");
    assert.equal(out.component, "Panel użytkownika");
    assert.match(out.html, /data-fixture="published"/);
    assert.equal(out.htmlDigest.length, 16);
    assert.ok(
      requests.some((r) =>
        r.path.startsWith(
          `/api/v1/loader/html/published/${PRODUCT_PLASMIC_PROJECT_ID}/Panel%20u%C5%BCytkownika`,
        ),
      ),
    );
  });

  it("rejects a path-like component before any request", async () => {
    const { fetchImpl, requests } = mockLoader();
    await assert.rejects(
      renderPublishedComponent(baseOpts(fetchImpl), "../other-project"),
      /INVALID_COMPONENT/,
    );
    assert.equal(requests.length, 0);
  });
});

type RpcResponse = {
  id: number;
  result?: {
    tools?: { name: string; annotations?: { readOnlyHint?: boolean } }[];
    isError?: boolean;
    content?: { text?: string }[];
  };
  error?: { code: number; message: string };
};

/** Minimal MCP stdio client (newline-delimited JSON-RPC). */
function startServer(env: Record<string, string>) {
  const proc = spawn(process.execPath, ["services/plasmic-mcp/server.ts"], {
    cwd: DESIGN_STACK_ROOT,
    env: { ...process.env, ...env },
    stdio: ["pipe", "pipe", "pipe"],
  }) as ChildProcessWithoutNullStreams;
  const pending = new Map<number, (res: RpcResponse) => void>();
  const stderr: string[] = [];
  let buffer = "";
  proc.stdout.setEncoding("utf8");
  proc.stdout.on("data", (chunk: string) => {
    buffer += chunk;
    let idx: number;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 1);
      if (!line) continue;
      try {
        const msg = JSON.parse(line) as RpcResponse;
        const resolver = pending.get(msg.id);
        if (resolver) {
          pending.delete(msg.id);
          resolver(msg);
        }
      } catch {
        /* stdout also carries logs, not only JSON-RPC */
      }
    }
  });
  proc.stderr.setEncoding("utf8");
  proc.stderr.on("data", (chunk: string) => stderr.push(chunk));

  let nextId = 1;
  const request = (method: string, params: unknown = {}) =>
    new Promise<RpcResponse>((resolve, reject) => {
      const id = nextId++;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`timeout ${method}; stderr: ${stderr.join(" ").slice(0, 500)}`));
      }, 15_000);
      pending.set(id, (res) => {
        clearTimeout(timer);
        resolve(res);
      });
      proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    });
  const notify = (method: string, params: unknown = {}) =>
    proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method, params })}\n`);
  return { proc, request, notify };
}

describe("published read-only deployment mode", () => {
  it("exposes only the two published read tools and no editor tool", async () => {
    const stateDir = await mkdtemp(join(tmpdir(), "plasmic-published-"));
    const client = startServer({
      PLASMIC_BASE_URL: "http://127.0.0.1:9", // unreachable: no network in this test
      PLASMIC_STATE_DIR: stateDir,
      MCP_HTTP_PORT: "",
      PLASMIC_PUBLISHED_READ_ONLY: "1",
      PLASMIC_PUBLIC_API_TOKEN: "fixture-public-token",
      PLASMIC_EMAIL: "",
      PLASMIC_PASSWORD: "",
      PLASMIC_TEAM_TOKEN: "",
      MCP_AUTH_TOKEN: "",
      MCP_AUTH_TOKENS: "",
    });
    try {
      const init = await client.request("initialize", {
        protocolVersion: "2024-11-05",
        capabilities: {},
        clientInfo: { name: "zari-735-published-check", version: "1.0.0" },
      });
      assert.ok(init.result, `initialize failed: ${JSON.stringify(init.error)}`);
      client.notify("notifications/initialized");
      const listed = await client.request("tools/list", {});
      assert.ok(listed.result, `tools/list failed: ${JSON.stringify(listed.error)}`);
      const tools = listed.result.tools ?? [];
      assert.deepEqual(
        tools.map((t) => t.name).sort(),
        ["plasmic_read_published_project", "plasmic_render_published_component"],
      );
      for (const tool of tools) assert.equal(tool.annotations?.readOnlyHint, true);
      const editor = await client.request("tools/call", {
        name: "plasmic_list_projects",
        arguments: {},
      });
      assert.equal(editor.result?.isError, true);
      const text = (editor.result?.content ?? [])
        .map((c) => c.text ?? "")
        .join(" ");
      assert.match(text, /not found/i);
    } finally {
      client.proc.kill();
    }
  });
});
