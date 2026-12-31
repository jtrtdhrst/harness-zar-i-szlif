import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { createBroker } from "../broker.mjs";
import {
  loadConfig,
  OPENPOST_INSTRUCTIONS,
  OPENSHORTS_INSTRUCTIONS,
  ROUTES,
} from "../config.mjs";

const GITHUB_TOKEN = `ghs_${"g".repeat(60)}`;
const GITHUB_AV_TOKEN = `ghs_${"v".repeat(60)}`;
const OPENPOST_TOKEN = "openpost-test-token";
const HERMES_PEER = "127.0.0.2";
const OTHER_PEER = "127.0.0.3";
const UNKNOWN_PEER = "127.0.0.4";

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(server.address().port));
  });
}

function closeServer(server) {
  return new Promise((resolve) => {
    if (!server.listening) {
      resolve();
      return;
    }
    server.close(() => resolve());
  });
}

function json(res, payload, status = 200, headers = {}) {
  res.writeHead(status, { "content-type": "application/json", ...headers });
  res.end(JSON.stringify(payload));
}

function mockServer(handler) {
  const calls = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      const body = Buffer.concat(chunks).toString("utf8");
      let message = null;
      try {
        message = body ? JSON.parse(body) : null;
      } catch {
        message = null;
      }
      const call = {
        method: req.method,
        url: req.url,
        headers: req.headers,
        body,
        message,
      };
      calls.push(call);
      handler({ req, res, call });
    });
  });
  return { server, calls };
}

function defaultRpcHandler({ res, call }) {
  const message = call.message;
  if (message?.method === "initialize") {
    json(res, {
      jsonrpc: "2.0",
      id: message.id,
      result: {
        protocolVersion: "2025-06-18",
        capabilities: {},
        serverInfo: { name: "mock", version: "1" },
        instructions: "upstream instructions",
      },
    });
    return;
  }
  if (message?.method === "tools/list") {
    json(res, {
      jsonrpc: "2.0",
      id: message.id,
      result: {
        tools: [
          { name: "get_job_status" },
          { name: "list_clips" },
          { name: "get_quota" },
          { name: "delete_clip" },
          { name: "search_operations" },
          { name: "query_operation" },
          { name: "create_operation" },
        ],
      },
    });
    return;
  }
  json(res, {
    jsonrpc: "2.0",
    id: message?.id ?? null,
    result: { content: [{ type: "text", text: "mock result" }] },
  });
}

async function fixture(overrides = {}) {
  const github = mockServer(
    overrides.github ??
      (({ res, call }) => {
        json(
          res,
          { ok: true, method: call.method, authorization: call.headers.authorization ?? null },
          200,
          { "mcp-session-id": "mock-session" },
        );
      }),
  );
  const openshorts = mockServer(overrides.openshorts ?? defaultRpcHandler);
  const openpost = mockServer(overrides.openpost ?? defaultRpcHandler);

  const [githubPort, openshortsPort, openpostPort] = await Promise.all([
    listen(github.server),
    listen(openshorts.server),
    listen(openpost.server),
  ]);

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "hermes-broker-"));
  const githubFile = path.join(dir, "github.json");
  const githubAvFile = path.join(dir, "github-av.json");
  fs.writeFileSync(githubFile, JSON.stringify({ token: GITHUB_TOKEN }));
  fs.writeFileSync(githubAvFile, JSON.stringify({ token: GITHUB_AV_TOKEN }));

  const config = loadConfig({
    PORT: "0",
    OPENPOST_MCP_TOKEN: OPENPOST_TOKEN,
    BROKER_GITHUB_UPSTREAM_URL: `http://127.0.0.1:${githubPort}/mcp`,
    BROKER_GITHUB_TOKEN_FILE: githubFile,
    BROKER_GITHUB_AV_TOKEN_FILE: githubAvFile,
    BROKER_GITHUB_PEERS: OTHER_PEER,
    BROKER_GITHUB_AV_PEERS: HERMES_PEER,
    BROKER_OPENSHORTS_UPSTREAM_URL: `http://127.0.0.1:${openshortsPort}/mcp`,
    BROKER_OPENSHORTS_PEERS: `${HERMES_PEER},${OTHER_PEER}`,
    BROKER_OPENPOST_UPSTREAM_URL: `http://127.0.0.1:${openpostPort}/mcp/code`,
    BROKER_OPENPOST_PEERS: `${HERMES_PEER},${OTHER_PEER}`,
    ...(overrides.env ?? {}),
  });

  const broker = createBroker(config);
  const port = await listen(broker);

  return {
    broker,
    port,
    config,
    github,
    openshorts,
    openpost,
    githubFile,
    githubAvFile,
    cleanup: async () => {
      await Promise.all(
        [broker, github.server, openshorts.server, openpost.server].map(closeServer),
      );
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

function request(
  port,
  {
    method = "POST",
    path: requestPath = "/",
    headers = {},
    body,
    localAddress = "127.0.0.1",
  } = {},
) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: "127.0.0.1", port, method, path: requestPath, headers, localAddress },
      (res) => {
        const chunks = [];
        res.on("data", (chunk) => chunks.push(chunk));
        res.on("end", () =>
          resolve({
            status: res.statusCode,
            headers: res.headers,
            text: Buffer.concat(chunks).toString("utf8"),
          }),
        );
      },
    );
    req.on("error", reject);
    if (body !== undefined) req.write(body);
    req.end();
  });
}

function rpc(port, localAddress, requestPath, message) {
  return request(port, {
    localAddress,
    path: requestPath,
    headers: { "content-type": "application/json", accept: "application/json" },
    body: JSON.stringify(message),
  });
}

function parse(response) {
  return JSON.parse(response.text);
}

test("authorized Hermes peer can initialize, list and call OpenShorts reads", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const init = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "1" } },
  });
  assert.equal(init.status, 200);
  assert.equal(parse(init).result.instructions, OPENSHORTS_INSTRUCTIONS);

  const list = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 2,
    method: "tools/list",
  });
  assert.equal(list.status, 200);
  assert.deepEqual(parse(list).result.tools.map((tool) => tool.name), [
    "get_job_status",
    "list_clips",
    "get_quota",
  ]);

  const before = f.openshorts.calls.length;
  const call = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 3,
    method: "tools/call",
    params: { name: "get_job_status", arguments: {} },
  });
  assert.equal(call.status, 200);
  assert.equal(f.openshorts.calls.length, before + 1);
  assert.equal(f.openshorts.calls.at(-1).message.params.name, "get_job_status");

  const mutation = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 4,
    method: "tools/call",
    params: { name: "delete_clip", arguments: {} },
  });
  assert.equal(mutation.status, 200);
  assert.equal(parse(mutation).error.code, -32601);
  assert.equal(f.openshorts.calls.length, before + 1);
});

test("authorized Hermes peer can initialize, list and call OpenPost reads with the existing token", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const init = await rpc(f.port, HERMES_PEER, ROUTES.OPENPOST, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "1" } },
  });
  assert.equal(init.status, 200);
  assert.equal(parse(init).result.instructions, OPENPOST_INSTRUCTIONS);
  assert.equal(f.openpost.calls.at(-1).headers.authorization, `Bearer ${OPENPOST_TOKEN}`);
  assert.ok(!init.text.includes(OPENPOST_TOKEN));

  const list = await rpc(f.port, HERMES_PEER, ROUTES.OPENPOST, {
    jsonrpc: "2.0",
    id: 2,
    method: "tools/list",
  });
  assert.deepEqual(parse(list).result.tools.map((tool) => tool.name), [
    "search_operations",
    "query_operation",
  ]);

  const before = f.openpost.calls.length;
  const call = await rpc(f.port, HERMES_PEER, ROUTES.OPENPOST, {
    jsonrpc: "2.0",
    id: 3,
    method: "tools/call",
    params: { name: "query_operation", arguments: { operation: "read" } },
  });
  assert.equal(call.status, 200);
  assert.equal(f.openpost.calls.length, before + 1);
  assert.equal(f.openpost.calls.at(-1).headers.authorization, `Bearer ${OPENPOST_TOKEN}`);

  const mutation = await rpc(f.port, HERMES_PEER, ROUTES.OPENPOST, {
    jsonrpc: "2.0",
    id: 4,
    method: "tools/call",
    params: { name: "create_operation", arguments: {} },
  });
  assert.equal(parse(mutation).error.code, -32601);
  assert.equal(f.openpost.calls.length, before + 1);
});

test("Hermes peer keeps GitHub AV access and cannot use the regular GitHub route", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const av = await request(f.port, {
    localAddress: HERMES_PEER,
    path: ROUTES.GITHUB_AV,
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize" }),
  });
  assert.equal(av.status, 200);
  assert.equal(f.github.calls.at(-1).headers.authorization, `Bearer ${GITHUB_AV_TOKEN}`);

  const denied = await request(f.port, {
    localAddress: HERMES_PEER,
    path: ROUTES.GITHUB,
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 2, method: "initialize" }),
  });
  assert.equal(denied.status, 403);
  assert.equal(f.github.calls.length, 1);
});

test("other peer keeps regular GitHub access and is denied the AV route", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const github = await request(f.port, {
    localAddress: OTHER_PEER,
    path: ROUTES.GITHUB,
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize" }),
  });
  assert.equal(github.status, 200);
  assert.equal(f.github.calls.at(-1).headers.authorization, `Bearer ${GITHUB_TOKEN}`);

  const denied = await request(f.port, {
    localAddress: OTHER_PEER,
    path: ROUTES.GITHUB_AV,
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 2, method: "initialize" }),
  });
  assert.equal(denied.status, 403);
  assert.equal(f.github.calls.length, 1);
});

test("other peer keeps its existing OpenShorts and OpenPost access", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  for (const route of [ROUTES.OPENSHORTS, ROUTES.OPENPOST]) {
    const response = await rpc(f.port, OTHER_PEER, route, {
      jsonrpc: "2.0",
      id: 1,
      method: "initialize",
      params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "1" } },
    });
    assert.equal(response.status, 200, route);
  }
});

test("per-route allowlists stay independent", async (t) => {
  const f = await fixture({ env: { BROKER_OPENPOST_PEERS: HERMES_PEER } });
  t.after(() => f.cleanup());

  const openshorts = await rpc(f.port, OTHER_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
  });
  assert.equal(openshorts.status, 200);

  const openpost = await rpc(f.port, OTHER_PEER, ROUTES.OPENPOST, {
    jsonrpc: "2.0",
    id: 2,
    method: "initialize",
  });
  assert.equal(openpost.status, 403);
});

test("unknown peer is denied on every route before any upstream call", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  for (const route of Object.values(ROUTES)) {
    const response = await request(f.port, {
      localAddress: UNKNOWN_PEER,
      path: route,
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize" }),
    });
    assert.equal(response.status, 403, route);
  }
  const unknownPath = await request(f.port, { localAddress: UNKNOWN_PEER, path: "/not-a-route" });
  assert.equal(unknownPath.status, 403);
  assert.equal(f.github.calls.length, 0);
  assert.equal(f.openshorts.calls.length, 0);
  assert.equal(f.openpost.calls.length, 0);
});

test("GitHub routes fail closed when the token file is missing or invalid", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  fs.writeFileSync(f.githubFile, JSON.stringify({ token: "short" }));
  const invalid = await request(f.port, { localAddress: OTHER_PEER, path: ROUTES.GITHUB });
  assert.equal(invalid.status, 503);
  assert.deepEqual(parse(invalid), { error: "github token unavailable" });

  fs.rmSync(f.githubAvFile);
  const missing = await request(f.port, { localAddress: HERMES_PEER, path: ROUTES.GITHUB_AV });
  assert.equal(missing.status, 503);
  assert.deepEqual(parse(missing), { error: "github token unavailable" });
  assert.equal(f.github.calls.length, 0);
});

test("malformed requests keep the existing JSON-RPC error contract", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const badJson = await request(f.port, {
    localAddress: HERMES_PEER,
    path: ROUTES.OPENSHORTS,
    headers: { "content-type": "application/json" },
    body: "{",
  });
  assert.equal(badJson.status, 400);
  assert.equal(parse(badJson).error.code, -32700);

  for (const body of [
    "[]",
    "{}",
    JSON.stringify({ jsonrpc: "2.0", id: 1 }),
    JSON.stringify({ jsonrpc: "1.0", id: 1, method: "ping" }),
  ]) {
    const response = await request(f.port, {
      localAddress: HERMES_PEER,
      path: ROUTES.OPENSHORTS,
      headers: { "content-type": "application/json" },
      body,
    });
    assert.equal(response.status, 400, body);
    assert.equal(parse(response).error.code, -32600, body);
  }

  const unknownMethod = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 7,
    method: "resources/list",
  });
  assert.equal(unknownMethod.status, 200);
  assert.equal(parse(unknownMethod).error.code, -32601);

  const wrongMethod = await request(f.port, {
    method: "GET",
    localAddress: HERMES_PEER,
    path: ROUTES.OPENSHORTS,
  });
  assert.equal(wrongMethod.status, 405);
  assert.equal(wrongMethod.headers.allow, "POST");

  const notification = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    method: "notifications/initialized",
  });
  assert.equal(notification.status, 202);

  const ping = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 8,
    method: "ping",
  });
  assert.equal(ping.status, 200);
  assert.deepEqual(parse(ping), { jsonrpc: "2.0", id: 8, result: {} });
});

test("oversized request bodies are rejected", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const response = await request(f.port, {
    localAddress: HERMES_PEER,
    path: ROUTES.OPENSHORTS,
    headers: { "content-type": "application/json" },
    body: "x".repeat(1024 * 1024 + 1),
  });
  assert.equal(response.status, 413);
});

test("unknown paths are rejected without reaching an upstream", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const knownPeer = await request(f.port, { localAddress: HERMES_PEER, path: "/not-a-route" });
  assert.equal(knownPeer.status, 404);
  assert.equal(f.github.calls.length + f.openshorts.calls.length + f.openpost.calls.length, 0);
});

test("health stays loopback-only", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const local = await request(f.port, { method: "GET", localAddress: "127.0.0.1", path: "/health" });
  assert.equal(local.status, 200);
  assert.equal(local.text, "ok");

  const peer = await request(f.port, { method: "GET", localAddress: HERMES_PEER, path: "/health" });
  assert.notEqual(peer.status, 200);
});

test("query strings do not change the authorized route identity", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const response = await rpc(
    f.port,
    HERMES_PEER,
    `${ROUTES.OPENSHORTS}?probe=1`,
    { jsonrpc: "2.0", id: 1, method: "initialize" },
  );
  assert.equal(response.status, 200);
});

test("upstream failures return 502 and never echo credentials", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  await closeServer(f.openshorts.server);
  const openshorts = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
  });
  assert.equal(openshorts.status, 502);
  assert.equal(parse(openshorts).error.code, -32000);
  assert.ok(!openshorts.text.includes(OPENPOST_TOKEN));

  await closeServer(f.github.server);
  const github = await request(f.port, { localAddress: OTHER_PEER, path: ROUTES.GITHUB });
  assert.equal(github.status, 502);
  assert.deepEqual(parse(github), { error: "github upstream unavailable" });
  assert.ok(!github.text.includes(GITHUB_TOKEN));
});

test("an upstream HTTP error is forwarded with its status and body", async (t) => {
  const f = await fixture({
    openshorts: ({ res }) => {
      res.writeHead(429, { "content-type": "application/json" });
      res.end('{"error":"rate limited"}');
    },
  });
  t.after(() => f.cleanup());

  const response = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
  });
  assert.equal(response.status, 429);
  assert.equal(response.text, '{"error":"rate limited"}');
});

test("invalid upstream JSON is a 502", async (t) => {
  const f = await fixture({
    openshorts: ({ res }) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end("not json");
    },
  });
  t.after(() => f.cleanup());

  const response = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
  });
  assert.equal(response.status, 502);
  assert.equal(parse(response).error.code, -32000);
});

test("a malformed tools/list reply fails closed instead of leaking the catalogue", async (t) => {
  const f = await fixture({
    openshorts: ({ res, call }) => {
      json(res, { jsonrpc: "2.0", id: call.message.id, result: { tools: "not-an-array" } });
    },
  });
  t.after(() => f.cleanup());

  const response = await rpc(f.port, HERMES_PEER, ROUTES.OPENSHORTS, {
    jsonrpc: "2.0",
    id: 1,
    method: "tools/list",
  });
  assert.equal(response.status, 502);
  assert.equal(parse(response).error.code, -32000);
});

test("GitHub proxy forwards method, body, protocol and session headers", async (t) => {
  const f = await fixture({
    github: ({ res }) => {
      res.writeHead(201, {
        "content-type": "text/event-stream",
        "mcp-session-id": "upstream-session",
      });
      res.end("event: message\ndata: {}\n\n");
    },
  });
  t.after(() => f.cleanup());

  const body = '{"jsonrpc":"2.0","id":1,"method":"initialize"}';
  const response = await request(f.port, {
    localAddress: OTHER_PEER,
    path: ROUTES.GITHUB,
    headers: {
      "content-type": "application/json",
      accept: "text/event-stream",
      "mcp-protocol-version": "2025-06-18",
      "mcp-session-id": "client-session",
    },
    body,
  });
  assert.equal(response.status, 201);
  assert.equal(response.headers["mcp-session-id"], "upstream-session");
  assert.equal(response.headers["content-type"], "text/event-stream");

  const call = f.github.calls.at(-1);
  assert.equal(call.method, "POST");
  assert.equal(call.body, body);
  assert.equal(call.headers.authorization, `Bearer ${GITHUB_TOKEN}`);
  assert.equal(call.headers["mcp-protocol-version"], "2025-06-18");
  assert.equal(call.headers["mcp-session-id"], "client-session");
});

test("GitHub GET is forwarded without a request body", async (t) => {
  const f = await fixture();
  t.after(() => f.cleanup());

  const response = await request(f.port, {
    method: "GET",
    localAddress: OTHER_PEER,
    path: ROUTES.GITHUB,
    headers: { accept: "text/event-stream" },
  });
  assert.equal(response.status, 200);
  const call = f.github.calls.at(-1);
  assert.equal(call.method, "GET");
  assert.equal(call.body, "");
});


function githubSurfaceHandler({ res, call }) {
  const message = call.message;
  if (message?.method === 'tools/list') {
    json(res, {
      jsonrpc: '2.0',
      id: message.id,
      result: {
        tools: [
          {
            name: 'github_merge_pull_request',
            description: 'Squash an exact-head PR after verifying native rules and checks; optional verified Harness PR-only bypass',
            inputSchema: {
              type: 'object',
              properties: {
                repo: { type: 'string' },
                pr_number: { type: 'integer' },
                expected_sha: { type: 'string' },
                use_repository_bypass: { type: 'boolean' },
              },
              required: ['repo', 'pr_number', 'expected_sha'],
              additionalProperties: false,
            },
          },
          { name: 'github_repo_info', description: 'Read GitHub repository metadata', inputSchema: { type: 'object', properties: { repo: { type: 'string' } } } },
        ],
      },
    });
    return;
  }
  json(res, { jsonrpc: '2.0', id: message?.id ?? null, result: { content: [{ type: 'text', text: 'mock result' }] } });
}

test('GitHub routes remove repository bypass from the agent surface and reject bypass calls before upstream', async (t) => {
  const f = await fixture({ github: githubSurfaceHandler });
  t.after(() => f.cleanup());
  for (const [localAddress, route] of [[HERMES_PEER, ROUTES.GITHUB_AV], [OTHER_PEER, ROUTES.GITHUB]]) {
    const list = await rpc(f.port, localAddress, route, { jsonrpc: '2.0', id: 1, method: 'tools/list' });
    assert.equal(list.status, 200, route);
    const tools = parse(list).result.tools;
    const merge = tools.find((tool) => tool.name === 'github_merge_pull_request');
    assert.ok(merge, route);
    assert.equal(Object.hasOwn(merge.inputSchema.properties, 'use_repository_bypass'), false, route);
    assert.equal(merge.description.includes('bypass'), false, route);
    assert.deepEqual(merge.inputSchema.required, ['repo', 'pr_number', 'expected_sha'], route);
    assert.equal(f.github.calls.at(-1).headers.accept, 'application/json', route);
    const before = f.github.calls.length;
    for (const value of [true, false]) {
      const denied = await rpc(f.port, localAddress, route, {
        jsonrpc: '2.0',
        id: 2,
        method: 'tools/call',
        params: {
          name: 'github_merge_pull_request',
          arguments: {
            repo: 'jtrtdhrst/harness-zar-i-szlif',
            pr_number: 7,
            expected_sha: 'a'.repeat(40),
            use_repository_bypass: value,
          },
        },
      });
      assert.equal(denied.status, 200, route);
      assert.equal(parse(denied).error.code, -32602, route);
      assert.equal(f.github.calls.length, before, route);
    }
    const normal = await rpc(f.port, localAddress, route, {
      jsonrpc: '2.0',
      id: 3,
      method: 'tools/call',
      params: {
        name: 'github_merge_pull_request',
        arguments: { repo: 'jtrtdhrst/harness-zar-i-szlif', pr_number: 7, expected_sha: 'a'.repeat(40) },
      },
    });
    assert.equal(normal.status, 200, route);
    assert.equal(f.github.calls.length, before + 1, route);
    assert.equal(f.github.calls.at(-1).message.params.arguments.use_repository_bypass, undefined, route);
  }
});

test('GitHub tools/list fails closed when the upstream reply cannot be filtered', async (t) => {
  const f = await fixture({
    github: ({ res, call }) => {
      json(res, { jsonrpc: '2.0', id: call.message?.id ?? null, result: { tools: 'not-an-array' } });
    },
  });
  t.after(() => f.cleanup());
  for (const [localAddress, route] of [[HERMES_PEER, ROUTES.GITHUB_AV], [OTHER_PEER, ROUTES.GITHUB]]) {
    const response = await rpc(f.port, localAddress, route, { jsonrpc: '2.0', id: 1, method: 'tools/list' });
    assert.equal(response.status, 502, route);
    assert.equal(parse(response).error.code, -32000, route);
  }
});
