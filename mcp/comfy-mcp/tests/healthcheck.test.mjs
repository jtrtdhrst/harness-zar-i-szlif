// Focused regression for the ComfyUI MCP readiness probe.
//
// The runtime image is node:22-bookworm-slim without curl/wget, and the
// upstream MCP server exposes no HTTP health endpoint (GET / is 404 and
// GET /mcp without an MCP body is 400). The portable readiness signal is
// therefore a TCP connect to the MCP port, implemented in Node by
// healthcheck.mjs and declared by both the image and the local Compose
// service. The suite runs the probe against a live and a closed loopback port
// and embeds negative controls for the static wiring. It needs no credential
// and makes no non-loopback network call.
import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import net from "node:net";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const probe = join(root, "healthcheck.mjs");
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");

function runProbe(port) {
  return spawnSync(process.execPath, [probe], {
    env: { ...process.env, COMFY_MCP_HEALTHCHECK_PORT: String(port) },
    encoding: "utf8",
    timeout: 15000,
  });
}

function healthcheckBlock(dockerfile) {
  const start = dockerfile.indexOf("HEALTHCHECK");
  assert.notEqual(start, -1, "HEALTHCHECK instruction missing");
  const lines = dockerfile.slice(start).split("\n");
  return lines[0].endsWith("\\") ? `${lines[0]}\n${lines[1]}` : lines[0];
}

function validate(sources) {
  for (const name of ["Dockerfile", "Dockerfile.mcp"]) {
    const dockerfile = sources[name];
    const block = healthcheckBlock(dockerfile);
    assert.doesNotMatch(block, /\b(curl|wget)\b/, `${name}: probe must not depend on curl/wget`);
    assert.match(block, /comfy-mcp-healthcheck\.mjs/, `${name}: Node probe not declared`);
    assert.match(dockerfile, /^EXPOSE 9100$/m, `${name}: MCP port changed`);
    assert.match(
      dockerfile,
      /^COPY healthcheck\.mjs \/usr\/local\/bin\/comfy-mcp-healthcheck\.mjs$/m,
      `${name}: probe is not copied into the image`,
    );
  }
  const compose = sources["compose.yml"];
  const composeBlock = compose.match(/^    healthcheck:\n(?:      .*\n)+/m)?.[0];
  assert.ok(composeBlock, "compose.yml: healthcheck missing");
  const composeTest = composeBlock.match(/^      test: .*$/m)?.[0] ?? "";
  assert.doesNotMatch(composeTest, /\b(curl|wget)\b/, "compose.yml: probe must not depend on curl/wget");
  assert.match(
    composeTest,
    /\["CMD", "node", "\/usr\/local\/bin\/comfy-mcp-healthcheck\.mjs"\]/,
    "compose.yml: healthcheck does not use the image probe",
  );
  const script = sources["healthcheck.mjs"];
  assert.match(script, /COMFY_MCP_HEALTHCHECK_PORT \?\? "9100"/, "default probe port must match EXPOSE 9100");
  assert.match(script, /net\.connect/, "probe must use a TCP connect");
}

function sources() {
  return {
    Dockerfile: read("Dockerfile"),
    "Dockerfile.mcp": read("Dockerfile.mcp"),
    "compose.yml": read("compose.yml"),
    "healthcheck.mjs": read("healthcheck.mjs"),
  };
}

test("static wiring rejects unsafe mutations (negative controls)", () => {
  validate(sources());
  const base = sources();
  assert.throws(
    () => validate({
      ...base,
      Dockerfile: base.Dockerfile.replace(
        /HEALTHCHECK[\s\S]*?comfy-mcp-healthcheck\.mjs"\]/,
        "HEALTHCHECK CMD curl -f http://127.0.0.1:9100/ || exit 1",
      ),
    }),
    /curl|wget/,
    "a curl-based healthcheck must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      Dockerfile: base.Dockerfile.replace(/HEALTHCHECK[\s\S]*?comfy-mcp-healthcheck\.mjs"\]/, ""),
    }),
    /HEALTHCHECK instruction missing/,
    "a missing HEALTHCHECK must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      "compose.yml": base["compose.yml"].replace("comfy-mcp-healthcheck.mjs", "health.sh"),
    }),
    /healthcheck does not use the image probe/,
    "a divergent Compose probe must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      "healthcheck.mjs": base["healthcheck.mjs"].replace('?? "9100"', '?? "8080"'),
    }),
    /default probe port/,
    "probe/EXPOSE port drift must be rejected",
  );
});

test("probe accepts a listening MCP port and rejects the closed one", async () => {
  const server = net.createServer();
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const { port } = server.address();
  try {
    const live = runProbe(port);
    assert.equal(live.status, 0, live.stderr);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
  const closed = runProbe(port);
  assert.equal(closed.status, 1, "a closed port must fail the probe");
  assert.match(closed.stderr, /ECONNREFUSED|failed/);
});

test("probe fails closed on an invalid port", () => {
  const result = runProbe(0);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /invalid port/);
});
