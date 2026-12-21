import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

const run = (script: string, ...args: string[]) => spawnSync(
  process.execPath, [script, ...args], {
    cwd: root, encoding: "utf8", timeout: 10_000,
  },
);
const check = (args: string[] = []) => run("scripts/release-preflight.mjs", ...args);

type BuildRoots = {
  coolify_inventory: {
    resources: { id: string; source_root: string; build_dockerfile: string }[];
  };
};
type NativeWatch = {
  applications: {
    service: string;
    root: string;
    build_components: { context: string; dockerfile: string }[];
    prior_watch_paths: string[];
  }[];
};

// A disposable repo-shaped checkout so mapping regressions never touch the real
// ops inventory.
const fixtureRepo = (mutate: (files: { buildRoots: BuildRoots; nativeWatch: NativeWatch }) => void) => {
  const dir = mkdtempSync(join(tmpdir(), "plasmic-preflight-"));
  const scripts = join(dir, "mcp/plasmic-mcp/scripts");
  mkdirSync(scripts, { recursive: true });
  mkdirSync(join(dir, "ops"), { recursive: true });
  cpSync(join(root, "scripts/release-preflight.mjs"), join(scripts, "release-preflight.mjs"));
  cpSync(join(root, "Dockerfile"), join(dir, "mcp/plasmic-mcp/Dockerfile"));

  const buildRoots: BuildRoots = {
    coolify_inventory: {
      resources: [
        { id: "plasmic-mcp", source_root: "mcp/plasmic-mcp", build_dockerfile: "mcp/plasmic-mcp/Dockerfile" },
      ],
    },
  };
  const nativeWatch: NativeWatch = {
    applications: [
      {
        service: "plasmic-mcp",
        root: "mcp/plasmic-mcp",
        build_components: [{ context: ".", dockerfile: "Dockerfile" }],
        prior_watch_paths: ["mcp/plasmic-mcp/**"],
      },
    ],
  };
  mutate({ buildRoots, nativeWatch });
  writeFileSync(join(dir, "ops/service-build-roots.json"), JSON.stringify(buildRoots));
  writeFileSync(join(dir, "ops/native-watch-paths.json"), JSON.stringify(nativeWatch));
  return dir;
};

test("canonical Dockerfile passes deterministic non-root source preflight", () => {
  const r = check(["--source-only"]);
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /SOURCE_PREFLIGHT_OK/);
});

test("canonical native Coolify delivery passes the full preflight", () => {
  const r = check();
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /RELEASE_PREFLIGHT_OK/);
  assert.doesNotMatch(r.stderr, /RELEASE_BLOCKED/);
});

test("full preflight fails closed when the canonical source root is wrong", (t) => {
  const dir = fixtureRepo(({ buildRoots }) => {
    buildRoots.coolify_inventory.resources[0].source_root = "apps/plasmic";
  });
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const r = run(join(dir, "mcp/plasmic-mcp/scripts/release-preflight.mjs"));
  assert.equal(r.status, 1, r.stdout);
  assert.match(r.stderr, /RELEASE_BLOCKED: service-build-roots source_root is apps\/plasmic; expected mcp\/plasmic-mcp/);
  assert.doesNotMatch(r.stdout, /RELEASE_PREFLIGHT_OK/);
});

test("full preflight fails closed when the native watch application is missing", (t) => {
  const dir = fixtureRepo(({ nativeWatch }) => {
    nativeWatch.applications = [];
  });
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const r = run(join(dir, "mcp/plasmic-mcp/scripts/release-preflight.mjs"));
  assert.equal(r.status, 1, r.stdout);
  assert.match(r.stderr, /RELEASE_BLOCKED: ops\/native-watch-paths\.json does not audit plasmic-mcp/);
});

test("full preflight fails closed when the native watched target is wrong", (t) => {
  const dir = fixtureRepo(({ nativeWatch }) => {
    nativeWatch.applications[0].prior_watch_paths = ["apps/plasmic/**"];
  });
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const r = run(join(dir, "mcp/plasmic-mcp/scripts/release-preflight.mjs"));
  assert.equal(r.status, 1, r.stdout);
  assert.match(r.stderr, /RELEASE_BLOCKED: native watch paths do not include mcp\/plasmic-mcp\/\*\*/);
});
