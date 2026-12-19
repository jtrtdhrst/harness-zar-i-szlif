import assert from "node:assert/strict";
import test from "node:test";

import { loadConfig, normalizeIp, ROUTES } from "../config.mjs";

const TOKEN = "test-openpost-token";

test("normalizes IPv4-mapped, zoned, padded and absent addresses", () => {
  assert.equal(normalizeIp("::ffff:127.0.0.1"), "127.0.0.1");
  assert.equal(normalizeIp("fe80::1%eth0"), "fe80::1");
  assert.equal(normalizeIp(" 127.0.0.1 "), "127.0.0.1");
  assert.equal(normalizeIp(undefined), "");
  assert.equal(normalizeIp(null), "");
});

test("defaults to port 8080 and denies every peer when no allowlist is set", () => {
  const config = loadConfig({ OPENPOST_MCP_TOKEN: TOKEN });
  assert.equal(config.port, 8080);
  for (const route of Object.values(ROUTES)) {
    assert.equal(config.peers[route].size, 0, route);
  }
});

test("parses comma-separated peers, trims entries and deduplicates", () => {
  const config = loadConfig({
    OPENPOST_MCP_TOKEN: TOKEN,
    BROKER_GITHUB_PEERS: " 127.0.0.2 , 127.0.0.3,127.0.0.2,",
    BROKER_GITHUB_UPSTREAM_URL: "https://github.example.invalid/mcp/",
    BROKER_GITHUB_TOKEN_FILE: "/run/token.json",
  });
  assert.deepEqual([...config.peers[ROUTES.GITHUB]].sort(), [
    "127.0.0.2",
    "127.0.0.3",
  ]);
});

test("keeps GitHub and GitHub AV peers disjoint", () => {
  assert.throws(
    () =>
      loadConfig({
        OPENPOST_MCP_TOKEN: TOKEN,
        BROKER_GITHUB_PEERS: "127.0.0.2",
        BROKER_GITHUB_AV_PEERS: "127.0.0.2",
        BROKER_GITHUB_UPSTREAM_URL: "https://github.example.invalid/mcp/",
        BROKER_GITHUB_TOKEN_FILE: "/run/token.json",
        BROKER_GITHUB_AV_TOKEN_FILE: "/run/av-token.json",
      }),
    /must be disjoint/,
  );
});

test("rejects an invalid peer address", () => {
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: TOKEN, BROKER_GITHUB_PEERS: "not-an-ip" }),
    /invalid peer address/,
  );
});

test("requires an upstream and token file for a configured GitHub peer", () => {
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: TOKEN, BROKER_GITHUB_PEERS: "127.0.0.2" }),
    /BROKER_GITHUB_PEERS requires/,
  );
  assert.throws(
    () =>
      loadConfig({
        OPENPOST_MCP_TOKEN: TOKEN,
        BROKER_GITHUB_AV_PEERS: "127.0.0.2",
        BROKER_GITHUB_UPSTREAM_URL: "https://github.example.invalid/mcp/",
      }),
    /BROKER_GITHUB_AV_PEERS requires/,
  );
});

test("requires an upstream for a configured OpenShorts or OpenPost peer", () => {
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: TOKEN, BROKER_OPENSHORTS_PEERS: "127.0.0.2" }),
    /BROKER_OPENSHORTS_PEERS requires/,
  );
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: TOKEN, BROKER_OPENPOST_PEERS: "127.0.0.2" }),
    /BROKER_OPENPOST_PEERS requires/,
  );
});

test("requires the existing OpenPost token", () => {
  assert.throws(() => loadConfig({}), /OPENPOST_MCP_TOKEN is required/);
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: "UNSET" }),
    /OPENPOST_MCP_TOKEN is required/,
  );
});

test("rejects a non-http upstream and an invalid port", () => {
  assert.throws(
    () =>
      loadConfig({
        OPENPOST_MCP_TOKEN: TOKEN,
        BROKER_OPENSHORTS_UPSTREAM_URL: "file:///etc/passwd",
      }),
    /absolute http\(s\) URL/,
  );
  assert.throws(
    () => loadConfig({ OPENPOST_MCP_TOKEN: TOKEN, PORT: "70000" }),
    /PORT must be an integer/,
  );
});

test("exposes only the reviewed read-only tool allowlists", () => {
  const config = loadConfig({ OPENPOST_MCP_TOKEN: TOKEN });
  assert.deepEqual([...config.routes[ROUTES.OPENSHORTS].tools], [
    "get_job_status",
    "list_clips",
    "get_quota",
  ]);
  assert.deepEqual([...config.routes[ROUTES.OPENPOST].tools], [
    "search_operations",
    "query_operation",
  ]);
});
