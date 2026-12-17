// Focused regression for the ComfyUI MCP image runtime hardening.
//
// The pinned upstream comfyui-mcp self-updates on load unless
// COMFYUI_MCP_AUTOUPDATE=0 (dist/services/self-update.js). On a global install
// that rewrites the pinned runtime on disk and can grow the image by >1 GB, so
// the final image must opt out and the install layer must not retain npm's
// cache. Both owned Dockerfiles are checked. Negative controls cover a
// re-enabled updater, a cache cleaned outside the install layer and a lost
// cache removal. No credential and no network call.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");

// Dockerfile instructions may span continuation lines; the cache cleanup must
// live in the SAME logical RUN as the install, so compare logical instructions.
function instructions(text) {
  const result = [];
  let current = null;
  for (const line of text.split("\n")) {
    if (current !== null) {
      current += `\n${line}`;
      if (!line.endsWith("\\")) {
        result.push(current);
        current = null;
      }
    } else if (/^[A-Z]+ /.test(line)) {
      if (line.endsWith("\\")) current = line;
      else result.push(line);
    }
  }
  return result;
}

function validate(files) {
  for (const [name, text] of Object.entries(files)) {
    const lines = instructions(text);
    const installIndex = lines.findIndex((line) =>
      line.startsWith("RUN ") && line.includes("npm i -g") && line.includes("comfyui-mcp@0.52.206"));
    assert.notEqual(installIndex, -1, `${name}: pinned install layer missing`);
    const install = lines[installIndex];
    assert.match(
      install,
      /COMFYUI_MCP_AUTOUPDATE=0 comfyui-mcp --version/,
      `${name}: build-time version probe can self-update`,
    );
    assert.match(install, /npm cache clean --force/, `${name}: npm cache not cleaned in the install layer`);
    assert.match(install, /rm -rf \/root\/\.npm/, `${name}: npm cache directory not removed in the install layer`);
    const envIndex = lines.findIndex((line, index) =>
      index > installIndex && line.startsWith("ENV ") && line.includes("COMFYUI_MCP_AUTOUPDATE=0"));
    assert.notEqual(envIndex, -1, `${name}: runtime ENV does not disable self-update`);
    const cmdIndex = lines.findIndex((line) => line.startsWith("CMD "));
    assert.ok(cmdIndex === -1 || envIndex < cmdIndex, `${name}: self-update opt-out must precede CMD`);
  }
}

function sources() {
  return { Dockerfile: read("Dockerfile"), "Dockerfile.mcp": read("Dockerfile.mcp") };
}

test("both owned Dockerfiles disable self-update and drop the npm cache", () => {
  validate(sources());
});

test("runtime hardening rejects unsafe mutations (negative controls)", () => {
  const base = sources();
  assert.throws(
    () => validate({
      ...base,
      Dockerfile: base.Dockerfile.replace("COMFYUI_MCP_AUTOUPDATE=0 comfyui-mcp --version", "comfyui-mcp --version"),
    }),
    /version probe can self-update/,
    "a self-updating build-time probe must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      "Dockerfile.mcp": base["Dockerfile.mcp"].replace(" \\\n    COMFYUI_MCP_AUTOUPDATE=0", ""),
    }),
    /runtime ENV does not disable self-update/,
    "a missing runtime opt-out must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      Dockerfile: base.Dockerfile.replace("npm cache clean --force", "true"),
    }),
    /npm cache not cleaned/,
    "a retained npm cache must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      Dockerfile: base.Dockerfile.replace(" && rm -rf /root/.npm", "\nRUN rm -rf /root/.npm"),
    }),
    /npm cache directory not removed in the install layer/,
    "cache removal outside the install layer must be rejected",
  );
});
