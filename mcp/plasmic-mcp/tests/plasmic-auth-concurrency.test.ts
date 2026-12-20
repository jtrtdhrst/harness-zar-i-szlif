/**
 * ZARI-638: concurrent login/refresh must share one in-flight session.
 *
 * Two ensureAuth()/session-expiry paths used to run login() concurrently over
 * one cookie jar, CSRF field and `authenticating` boolean, so a read could see
 * loggedIn=true with an anonymous CSRF session. These fixtures are local and
 * deterministic (gated promises, no timers, no network, no credentials): they
 * fail on the pre-fix source by counting logins, not by timing out.
 */
import assert from "node:assert/strict";
import test from "node:test";
import { PlasmicClient } from "../libs/plasmic-client/client.ts";

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

const opts = {
  baseUrl: "https://wab.fixture.invalid",
  email: "agent@example.invalid",
  password: "not-a-real-secret",
};

test("concurrent reads share one in-flight login", async () => {
  let csrfCalls = 0;
  let logins = 0;
  const client = new PlasmicClient({
    ...opts,
    fetchImpl: async (input) => {
      const path = new URL(String(input)).pathname;
      if (path === "/api/v1/auth/csrf") {
        csrfCalls++;
        return json({ csrf: `csrf-${csrfCalls}` }, 200, { "set-cookie": `csrf=${csrfCalls}` });
      }
      if (path === "/api/v1/auth/login") {
        logins++;
        return json({ status: true }, 200, { "set-cookie": "session=user" });
      }
      if (path === "/api/v1/projects") return json({ projects: [] });
      throw new Error(`unexpected ${path}`);
    },
  });
  const [a, b] = await Promise.all([client.listProjects(), client.listProjects()]);
  assert.deepEqual(a, []);
  assert.deepEqual(b, []);
  assert.equal(logins, 1, "concurrent reads must share one login");
  assert.equal(csrfCalls, 2, "one login performs exactly two CSRF reads");
});

test("concurrent session expiry re-authenticates once and retries both reads", async () => {
  let logins = 0;
  let projectCalls = 0;
  let denied = 0;
  let releaseLogin!: () => void;
  // Hold the re-login until both reads observed the expiry, so the interleaving
  // is deterministic instead of depending on microtask order.
  const bothDenied = new Promise<void>((resolve) => { releaseLogin = resolve; });
  const client = new PlasmicClient({
    ...opts,
    fetchImpl: async (input) => {
      const path = new URL(String(input)).pathname;
      if (path === "/api/v1/auth/csrf") return json({ csrf: "csrf" }, 200, { "set-cookie": "csrf=1" });
      if (path === "/api/v1/auth/login") {
        logins++;
        if (logins > 1) await bothDenied;
        return json({ status: true }, 200, { "set-cookie": "session=user" });
      }
      if (path === "/api/v1/projects") {
        projectCalls++;
        if (projectCalls <= 2) {
          denied++;
          if (denied === 2) releaseLogin();
          return json({ error: { message: "Must be a normal user" } }, 403);
        }
        return json({ projects: [] });
      }
      throw new Error(`unexpected ${path}`);
    },
  });
  await client.ensureAuth();
  const [a, b] = await Promise.all([client.listProjects(), client.listProjects()]);
  assert.deepEqual(a, []);
  assert.deepEqual(b, []);
  assert.equal(logins, 2, "both expired reads share one re-login");
  assert.equal(projectCalls, 4, "each read is retried exactly once");
});

test("a failed shared login rejects every waiter once and a later attempt recovers", async () => {
  let logins = 0;
  let failing = true;
  const client = new PlasmicClient({
    ...opts,
    fetchImpl: async (input) => {
      const path = new URL(String(input)).pathname;
      if (path === "/api/v1/auth/csrf") return json({ csrf: "csrf" });
      if (path === "/api/v1/auth/login") {
        logins++;
        return failing ? json({ error: "denied" }, 500) : json({ status: true });
      }
      if (path === "/api/v1/projects") return json({ projects: [] });
      throw new Error(`unexpected ${path}`);
    },
  });
  const results = await Promise.allSettled([client.listProjects(), client.listProjects()]);
  assert.deepEqual(results.map((r) => r.status), ["rejected", "rejected"]);
  assert.equal(logins, 1, "the failed login was shared, not duplicated");
  failing = false;
  assert.deepEqual(await client.listProjects(), [], "a later attempt recovers after failure");
  assert.equal(logins, 2);
});

test("a write is never replayed, even while a concurrent read re-authenticates", async () => {
  let logins = 0;
  let posts = 0;
  let gets = 0;
  let releaseLogin!: () => void;
  let loginStarted!: () => void;
  const loginGate = new Promise<void>((resolve) => { releaseLogin = resolve; });
  const secondLoginStarted = new Promise<void>((resolve) => { loginStarted = resolve; });
  const client = new PlasmicClient({
    ...opts,
    fetchImpl: async (input, init) => {
      const path = new URL(String(input)).pathname;
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/v1/auth/csrf") return json({ csrf: "csrf" });
      if (path === "/api/v1/auth/login") {
        logins++;
        if (logins > 1) {
          loginStarted();
          await loginGate;
        }
        return json({ status: true });
      }
      if (path === "/api/v1/projects" && method === "GET") {
        gets++;
        return gets === 1
          ? json({ error: { message: "Must be a normal user" } }, 403)
          : json({ projects: [] });
      }
      if (path === "/api/v1/projects" && method === "POST") {
        posts++;
        return json({ error: { message: "Must be a normal user" } }, 403);
      }
      throw new Error(`unexpected ${method} ${path}`);
    },
  });
  await client.ensureAuth();
  const read = client.listProjects();
  await secondLoginStarted; // the read is now re-authenticating
  const write = client.createProject("x");
  releaseLogin();
  await read;
  await assert.rejects(write, /session lost during POST/);
  assert.equal(posts, 1, "a possibly committed write must never be replayed");
});
