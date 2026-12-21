#!/usr/bin/env node
/**
 * Plasmic MCP production release admission.
 *
 * Run from the checked-out repository before publishing or deploying a
 * production image. Fails closed if the native Coolify Git delivery builds a
 * different source tree than the reviewed canonical MCP code.
 *
 * --source-only validates the canonical Docker build safety without checking
 * the native Coolify delivery mapping (useful for development/PR unit tests).
 *
 * No credentials, network calls, writes or Docker daemon access.
 */
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const sourceRoot = "mcp/plasmic-mcp";
const dockerfilePath = `${sourceRoot}/Dockerfile`;
const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../../.."); // <repo>/mcp/plasmic-mcp/scripts -> <repo>
const problems = [];
// A missing canonical source file is a release blocker, not a crash: the CI
// assertion treats a non-zero exit as admissible only when it enumerates
// RELEASE_BLOCKED reasons.
const read = async (p) => {
  try {
    return await readFile(resolve(repo, p), "utf8");
  } catch (e) {
    problems.push(`cannot read ${p} (${e.code ?? e.message})`);
    return "";
  }
};
const readJson = async (p) => {
  const text = await read(p);
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (e) {
    problems.push(`cannot parse ${p} (${e.message})`);
    return null;
  }
};

const dockerfile = await read(dockerfilePath);
if (dockerfile) {
  if (!dockerfile.includes("RUN npm ci --omit=dev --ignore-scripts")) {
    problems.push("Dockerfile must use lockfile-only npm ci --omit=dev --ignore-scripts");
  }
  if (/\|\|\s*npm\s+install|npm\s+install\s+--omit=dev/.test(dockerfile)) {
    problems.push("Dockerfile must not silently fall back to npm install");
  }
  if (!/^USER mcp\s*$/m.test(dockerfile)) {
    problems.push("Docker image must run as unprivileged mcp user");
  }
}

if (!process.argv.includes("--source-only")) {
  // Production is a native Git-backed Coolify application: the canonical
  // source root, Dockerfile and watched target live in the ops inventory.
  const buildRoots = await readJson("ops/service-build-roots.json");
  const nativeWatch = await readJson("ops/native-watch-paths.json");

  const registered = buildRoots?.coolify_inventory?.resources?.find(
    (resource) => resource.id === "plasmic-mcp");
  const watched = nativeWatch?.applications?.find(
    (application) => application.service === "plasmic-mcp");

  if (!registered) {
    problems.push("ops/service-build-roots.json does not register plasmic-mcp");
  } else {
    if (registered.source_root !== sourceRoot) {
      problems.push(
        `service-build-roots source_root is ${registered.source_root}; expected ${sourceRoot}`);
    }
    if (registered.build_dockerfile !== dockerfilePath) {
      problems.push(
        `service-build-roots build_dockerfile is ${registered.build_dockerfile}; expected ${dockerfilePath}`);
    }
  }

  if (!watched) {
    problems.push("ops/native-watch-paths.json does not audit plasmic-mcp");
  } else {
    if (watched.root !== sourceRoot) {
      problems.push(`native watch root is ${watched.root}; expected ${sourceRoot}`);
    }
    if (!(watched.build_components ?? []).some(
      (component) => component.context === "." && component.dockerfile === "Dockerfile")) {
      problems.push("native delivery must build the app root with Dockerfile");
    }
    if (!(watched.prior_watch_paths ?? []).includes(`${sourceRoot}/**`)) {
      problems.push(`native watch paths do not include ${sourceRoot}/**`);
    }
  }
}

if (problems.length) {
  for (const problem of problems) console.error(`RELEASE_BLOCKED: ${problem}`);
  process.exitCode = 1;
} else {
  console.log(process.argv.includes("--source-only")
    ? "SOURCE_PREFLIGHT_OK: deterministic non-root Dockerfile"
    : "RELEASE_PREFLIGHT_OK: canonical MCP source matches the native Coolify Git delivery");
}
