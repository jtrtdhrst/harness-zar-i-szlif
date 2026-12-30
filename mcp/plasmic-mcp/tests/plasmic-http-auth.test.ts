import assert from "node:assert/strict";
import test from "node:test";
import { spawn } from "node:child_process";
import { mkdtemp } from "node:fs/promises";
import { createServer as createNetServer } from "node:net";
import { createServer as createHttpServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

async function availablePort(): Promise<number> {
  const server = createNetServer();
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("NO_TEST_PORT");
  await new Promise<void>((resolve, reject) =>
    server.close((error) => error ? reject(error) : resolve()),
  );
  return address.port;
}

async function mcpRequest(port: number, token: string, method: string, params = {}) {
  const response = await fetch(`http://127.0.0.1:${port}/mcp`, {
    method: "POST",
    headers: {
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const body = await response.text();
  const json = body.startsWith("{")
    ? body
    : body.split("\n").find((line) => line.startsWith("data: "))?.slice(6) ?? "{}";
  return { status: response.status, message: JSON.parse(json) as RpcResponse };
}

type RpcResponse = {
  result?: {
    tools?: Array<{ name: string }>;
    content?: Array<{ text?: string }>;
    isError?: boolean;
  };
};

test("Plasmic MCP rejects an invalid Bearer token with HTTP 401 without echoing it", async () => {
  const port = await availablePort();
  const stateDir = await mkdtemp(join(tmpdir(), "plasmic-http-auth-"));
  const proc = spawn(process.execPath, ["services/plasmic-mcp/server.ts"], {
    cwd: root,
    env: {
      ...process.env,
      PLASMIC_BASE_URL: "http://127.0.0.1:9",
      PLASMIC_STATE_DIR: stateDir,
      PLASMIC_AUDIT_FILE: join(stateDir, "audit.jsonl"),
      PLASMIC_EMAIL: "",
      PLASMIC_PASSWORD: "",
      PLASMIC_TEAM_TOKEN: "",
      MCP_HTTP_PORT: String(port),
      MCP_AUTH_TOKEN: "configured-test-canary",
      MCP_AUTH_TOKENS: "",
    },
    stdio: "ignore",
  });
  const invalidToken = "invalid-test-canary";
  try {
    let ready = false;
    for (let attempt = 0; attempt < 50 && !ready; attempt += 1) {
      try {
        ready = (await fetch(`http://127.0.0.1:${port}/health`)).ok;
      } catch {
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
    }
    assert.equal(ready, true, "HTTP MCP server did not start");
    const readiness = await fetch(`http://127.0.0.1:${port}/ready`);
    assert.equal(readiness.status, 503);
    assert.match(await readiness.text(), /"authPolicies":\{"ok":false/);
    const response = await fetch(`http://127.0.0.1:${port}/mcp`, {
      method: "POST",
      headers: { authorization: `Bearer ${invalidToken}`, "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }),
    });
    assert.equal(response.status, 401);
    assert.equal((await response.text()).includes(invalidToken), false);
    assert.equal((await mcpRequest(port, "", "tools/list")).status, 401);
  } finally {
    if (proc.exitCode === null && proc.signalCode === null) {
      const exited = new Promise<void>((resolve) => proc.once("exit", () => resolve()));
      proc.kill();
      await exited;
    }
  }
});

test("HTTP policy filters list and calls, scopes projects, and blocks upstream effects", async () => {
  const port = await availablePort();
  const wabPort = await availablePort();
  const stateDir = await mkdtemp(join(tmpdir(), "plasmic-http-policy-"));
  let upstreamRequests = 0;
  const upstreamPaths: string[] = [];
  const wab = createHttpServer((req, res) => {
    upstreamRequests += 1;
    upstreamPaths.push(req.url ?? "");
    if (req.url === "/healthcheck") {
      res.writeHead(200, { "content-type": "application/json" }).end("{}");
      return;
    }
    if (req.url === "/api/v1/loader/repr-v3/published/uSQPKY9PsZvrZSxJGSdBbi") {
      res.writeHead(200, { "content-type": "application/json" })
        .end(JSON.stringify({ site: { components: [{ name: "Home", pageMeta: { path: "/" } }] } }));
      return;
    }
    res.writeHead(401).end("not authorized");
  });
  await new Promise<void>((resolve) => wab.listen(wabPort, "127.0.0.1", resolve));

  const tokens = {
    reader: "test-draft-reader-token-0000000000000001",
    writer: "test-draft-writer-token-0000000000000002",
    published: "test-published-reader-token-0000000000000004",
    unknown: "test-unknown-token-0000000000000003",
  };
  const policies = {
    [tokens.reader]: { profile: "draft_read", projectId: "uSQPKY9PsZvrZSxJGSdBbi" },
    [tokens.writer]: { profile: "draft_write", projectId: "uSQPKY9PsZvrZSxJGSdBbi" },
    [tokens.published]: { profile: "published_read", projectId: "uSQPKY9PsZvrZSxJGSdBbi" },
  };
  const proc = spawn(process.execPath, ["services/plasmic-mcp/server.ts"], {
    cwd: root,
    env: {
      ...process.env,
      PLASMIC_BASE_URL: `http://127.0.0.1:${wabPort}`,
      PLASMIC_STATE_DIR: stateDir,
      PLASMIC_AUDIT_FILE: join(stateDir, "audit.jsonl"),
      PLASMIC_EMAIL: "",
      PLASMIC_PASSWORD: "",
      PLASMIC_TEAM_TOKEN: "",
      PLASMIC_PUBLIC_API_TOKEN: "test-public-api-token",
      MCP_HTTP_PORT: String(port),
      MCP_AUTH_TOKEN: "legacy-global-token-must-not-work",
      MCP_AUTH_TOKENS: "",
      MCP_AUTH_POLICIES: JSON.stringify(policies),
    },
    stdio: "ignore",
  });
  try {
    let ready = false;
    for (let attempt = 0; attempt < 50 && !ready; attempt += 1) {
      try {
        ready = (await fetch(`http://127.0.0.1:${port}/health`)).ok;
      } catch {
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
    }
    assert.equal(ready, true, "HTTP MCP server did not start");

    const reader = await mcpRequest(port, tokens.reader, "tools/list");
    const readerNames = reader.message.result?.tools?.map((tool) => tool.name) ?? [];
    assert.equal(reader.status, 200);
    assert.ok(readerNames.includes("plasmic_get_project"));
    assert.equal(readerNames.includes("plasmic_create_branch"), false);
    assert.equal(readerNames.includes("plasmic_publish_project"), false);
    assert.equal(readerNames.includes("plasmic_delete"), false);
    assert.equal(readerNames.includes("plasmic_list_projects"), false);

    const allowedRead = await mcpRequest(port, tokens.reader, "tools/call", {
      name: "plasmic_get_capabilities",
      arguments: { projectId: "uSQPKY9PsZvrZSxJGSdBbi" },
    });
    assert.equal(allowedRead.message.result?.isError, undefined);

    const beforeDeniedWrite = upstreamRequests;
    const deniedWrite = await mcpRequest(port, tokens.reader, "tools/call", {
      name: "plasmic_create_branch",
      arguments: { projectId: "uSQPKY9PsZvrZSxJGSdBbi", name: "no-write", dryRun: true },
    });
    assert.equal(deniedWrite.message.result?.isError, true);
    assert.equal(upstreamRequests, beforeDeniedWrite);
    const afterAllowedRead = upstreamRequests;

    const writer = await mcpRequest(port, tokens.writer, "tools/list");
    const writerNames = writer.message.result?.tools?.map((tool) => tool.name) ?? [];
    assert.ok(writerNames.includes("plasmic_create_branch"));
    assert.equal(writerNames.includes("plasmic_publish_project"), false);
    assert.equal(writerNames.includes("plasmic_delete"), false);

    const published = await mcpRequest(port, tokens.published, "tools/list");
    assert.deepEqual(
      published.message.result?.tools?.map((tool) => tool.name).sort(),
      ["plasmic_read_published_project", "plasmic_render_published_component"],
    );

    const dryRun = await mcpRequest(port, tokens.writer, "tools/call", {
      name: "plasmic_create_branch",
      arguments: {
        projectId: "uSQPKY9PsZvrZSxJGSdBbi",
        name: "dry-run-only",
        dryRun: true,
      },
    });
    assert.equal(dryRun.message.result?.isError, undefined);
    assert.match(dryRun.message.result?.content?.[0]?.text ?? "", /"dryRun": true/);

    const beforeCrossProject = upstreamRequests;
    const crossProject = await mcpRequest(port, tokens.writer, "tools/call", {
      name: "plasmic_get_project",
      arguments: { projectId: "another-project" },
    });
    assert.equal(crossProject.message.result?.isError, true);
    assert.equal(upstreamRequests, beforeCrossProject);
    const publishedRead = await mcpRequest(port, tokens.published, "tools/call", {
      name: "plasmic_read_published_project",
      arguments: {},
    });
    assert.equal(publishedRead.message.result?.isError, undefined);
    assert.match(
      publishedRead.message.result?.content?.[0]?.text ?? "",
      /uSQPKY9PsZvrZSxJGSdBbi/,
    );
    assert.ok(upstreamPaths.includes("/api/v1/loader/repr-v3/published/uSQPKY9PsZvrZSxJGSdBbi"));
    assert.equal((await mcpRequest(port, tokens.unknown, "tools/list")).status, 401);
    assert.equal((await mcpRequest(port, "", "tools/list")).status, 401);
    assert.ok(upstreamRequests > afterAllowedRead);
  } finally {
    if (proc.exitCode === null && proc.signalCode === null) {
      const exited = new Promise<void>((resolve) => proc.once("exit", () => resolve()));
      proc.kill();
      await exited;
    }
    await new Promise<void>((resolve) => wab.close(() => resolve()));
  }
});
