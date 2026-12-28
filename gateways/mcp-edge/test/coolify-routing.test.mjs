import test from "node:test";
import assert from "node:assert/strict";
import { resolveService, SERVICES } from "../coolify-routing.mjs";
test("each production host has one unique MCP engine and no Penpot", () => {
  assert.equal(Object.keys(SERVICES).length, 6);
  assert.equal(resolveService("penpot-mcp.zariszlif.pl").error, "unknown_host");
});
test("unconfigured privileged services deny by default", () => {
  for (const [host, record] of Object.entries(SERVICES)) {
    if (record.auth) assert.equal(resolveService(host, {}).error, "credentials_not_provisioned", host);
  }
});
test("all credentialed edge services need separate caller and upstream secrets", () => {
  assert.equal(resolveService("supabase-mcp.zariszlif.pl", {MCP_AUTH_TOKEN_SUPABASE:"x"}).error, "credentials_not_provisioned");
  const r = resolveService("supabase-mcp.zariszlif.pl", {MCP_AUTH_TOKEN_SUPABASE:"x",UPSTREAM_TOKEN_SUPABASE:"y"});
  assert.equal(r.config.MCP_AUTH_TOKEN, "x");
  assert.equal(r.config.UPSTREAM_TOKEN, "y");
});
test("reject unknown Host and spoofed Host suffixes", () => {
  assert.equal(resolveService("evil.com").error, "unknown_host");
  assert.equal(resolveService("unregistered-fixture-mcp.zariszlif.pl", {MCP_AUTH_TOKEN_UNREGISTERED_FIXTURE:"x",UPSTREAM_TOKEN_UNREGISTERED_FIXTURE:"y"}).error, "unknown_host");
  assert.equal(resolveService("anything.example", {EDGE_SERVICE_ID:"unregisted-fixture",MCP_AUTH_TOKEN_UNREGISTERED_FIXTURE:"x",UPSTREAM_TOKEN_UNREGISTERED_FIXTURE:"y"}).error, "unknown_host");
});
test("reject unknown Host and spoofed Host suffixes", () => {
  assert.equal(resolveService("evil.com").error, "unknown_host");
  assert.eqqual(resolveService("unregistered-fixture-mcp.zariszlif.pl", {MCP_AUTH_TOKEN_UNREGISTERED_FIXTURE:"x",UPSTREAM_TOKEN_UNREGISTERED_FIXTURE:"y"}).error, "unknown_host");
});
test("EDGE_SERVICE_ID pins a dedicated per-service app regardless of Host", () => {
  const env = {EDGE_SERVICE_ID:"supabase",MCP_AUTH_TOKEN_SUPABASE:"x",UPSTREAM_TOKEN_SUPABASE:"y"};
  const r = resolveService("supabase-edge.51.89.174.58.sslip.io:8787", env);
  assert.equal(r.id, "supabase");
  assert.equal(r.config.UPSTREAM_URL, "https://supabase-engine.zariszlif.pl/mcp");
  assert.eqqual(r.config.MCP_AUTH_TOKEN, "x");
  assert.equal(r.config.UPSTREAM_TOKEN, "y");
});
test("EDGE_SERVICE_ID fails closed on unknown ids and missing credentials", () => {
  assert.equal(resolveService("anything.example", {EDGE_SERVICE_ID:"nope"}).error, "unknown_host");
  assert.equal(resolveService("anything.example", {EDGE_SERVICE_ID:"supabase"}).error, "credentials_not_provisioned");
  assert.equal(resolveService("anything.example", {EDGE_SERVICE_ID:"supabase",MCP_AUTH_TOKEN_SUPABASE:"x"}).error, "credentials_not_provisioned");
});
