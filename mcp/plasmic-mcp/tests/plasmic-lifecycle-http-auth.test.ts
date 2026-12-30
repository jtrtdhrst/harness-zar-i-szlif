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
const productProjectId = "uSQPKY9PsZvrZSxJGSdBbi";
const extraProjectId = "3Y96T8FkNRiKW5TQmbSpnK";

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
      authorization: `Bearer ${token}`,
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const body = await response.text();
  const json = body.startsWith("{")
    ? body
    : body.split("\n").find((line) => line.startsWith("data: "))?.slice(6) ?? "{}";
  return { status: response.status, message: JSON.parse(json) as {
    result?: {
      tools?: Array<{ name: string }>;
      content?: Array<{ text?: string }>;
      isError?: boolean;
    };
  } };
}

test("HTTP lifecycle profile exposes guarded tools, honors exact allowlist, and stays isolated from draft_write", async () => {
  const port = await availablePort();
  const wabPort = await availablePort();
  const stateDir = await mkdtemp(join(tmpdir(), "plasmic-lifecycle-auth-"));
  const upstreamPaths: string[] = [];
  const wab = createHttpServer((req, res) => {
    upstreamPaths.push(req.url ?? "");
    res.setHeader("content-type", "application/json");
    if (req.url === "/healthcheck") {
      res.writeHead(200).end("{}");
    } else if (req.url === "/api/v1/projects") {
      res.writeHead(200).end(JSON.stringify({ projects: [] }));
    } else if (req.url === `/api/v1/projects/${extraProjectId}/branches`) {
      res.writeHead(200).end(JSON.stringify({
        branches: [{ id: "design-branch", name: "Design branch" }],
      }));
    } else {
      res.writeHead(404).end("{}");
    }
  });
  await new Promise<void>((resolve) => wab.listen(wabPort, "127.0.0.1", resolve));

  const lifecycleToken = "test-lifecycle-token-0000000000000001";
  const writerToken = "test-draft-writer-token-0000000000000002";
  const policies = {
    [lifecycleToken]: {
      profile: "lifecycle_write",
      projectId: productProjectId,
      allowedProjectIds: [extraProjectId],
    },
    [writerToken]: { profile: "draft_write", projectId: productProjectId },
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

    const lifecycle = await mcpRequest(port, lifecycleToken, "tools/list");
    const lifecycleNames = lifecycle.message.result?.tools?.map((tool) => tool.name) ?? [];
    assert.equal(lifecycle.status, 200);
    for (const name of [
      "plasmic_list_versions",
      "plasmic_delete_branch",
      "plasmic_merge_branch",
      "plasmic_restore_version",
    ]) assert.ok(lifecycleNames.includes(name), name);
    assert.equal(lifecycleNames.includes("plasmic_publish_project"), false);

    const writer = await mcpRequest(port, writerToken, "tools/list");
    const writerNames = writer.message.result?.tools?.map((tool) => tool.name) ?? [];
    assert.equal(writer.status, 200);
    assert.equal(writerNames.includes("plasmic_list_versions"), true);
    for (const name of [
      "plasmic_delete_branch",
      "plasmic_merge_branch",
      "plasmic_restore_version",
    ]) assert.equal(writerNames.includes(name), false, name);

    const allowedDryRun = await mcpRequest(port, lifecycleToken, "tools/call", {
      name: "plasmic_delete_branch",
      arguments: { projectId: extraProjectId, branchId: "design-branch", dryRun: true },
    });
    assert.equal(allowedDryRun.message.result?.isError, undefined);
    assert.match(allowedDryRun.message.result?.content?.[0]?.text ?? "", /"dryRun": true/);
    assert.ok(upstreamPaths.includes(`/api/v1/projects/${extraProjectId}/branches`));

    const beforeDenied = upstreamPaths.length;
    for (const malformedProjectId of ["*", "project/one", "too-short", "3Y96T8FkNRiKW5TQmbSpnK?"]) {
      const malformed = await mcpRequest(port, lifecycleToken, "tools/call", {
        name: "plasmic_delete_branch",
        arguments: { projectId: malformedProjectId, branchId: "design-branch", dryRun: true },
      });
      assert.equal(malformed.message.result?.isError, true, malformedProjectId);
      assert.equal(upstreamPaths.length, beforeDenied, malformedProjectId);
    }

    const beforeCrossProjectPreview = upstreamPaths.length;
    const crossProjectPreview = await mcpRequest(port, lifecycleToken, "tools/call", {
      name: "plasmic_preview_merge",
      arguments: { projectId: "7Y96T8FkNRiKW5TQmbSpnQ", fromBranchId: "design-branch", toBranchId: "main" },
    });
    assert.equal(crossProjectPreview.message.result?.isError, true);
    assert.equal(upstreamPaths.length, beforeCrossProjectPreview, "cross-project preview must not reach WAB");

    const draftWrite = await mcpRequest(port, writerToken, "tools/call", {
      name: "plasmic_delete_branch",
      arguments: { projectId: productProjectId, branchId: "design-branch", dryRun: true },
    });
    assert.equal(draftWrite.message.result?.isError, true);
    assert.equal(upstreamPaths.length, beforeDenied);
  } finally {
    if (proc.exitCode === null && proc.signalCode === null) {
      const exited = new Promise<void>((resolve) => proc.once("exit", () => resolve()));
      proc.kill();
      await exited;
    }
    await new Promise<void>((resolve) => wab.close(() => resolve()));
  }
});
