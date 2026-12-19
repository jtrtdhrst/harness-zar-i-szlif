// Focused regression for the shipped ComfyUI MCP runtime target.
//
// Production configures COMFYUI_URL to its own ComfyUI gateway (port 80).
// comfyui-mcp resolves --comfyui-url (argv) BEFORE COMFYUI_URL (env), so a
// Dockerfile CMD that pins --comfyui-url silently defeats the operator's
// environment override and can point the container at a host that does not
// resolve (EAI_AGAIN). The shipped command must therefore carry no URL flag:
// the image ENV keeps the generic default and the runtime environment is the
// override. Negative controls cover a re-pinned argv, a lost default and a
// hardcoded Compose value. No credential and no network call.
import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");
const DEFAULT_URL = "http://comfyui:8188";

function instruction(text, name) {
  const line = text.match(new RegExp(`^${name} .*$`, "m"))?.[0];
  assert.ok(line, `${name} instruction missing`);
  return line;
}

function command(text) {
  return JSON.parse(instruction(text, "CMD").slice("CMD ".length));
}

function environment(text) {
  const entries = instruction(text, "ENV").slice("ENV ".length).trim().split(/\s+/);
  return Object.fromEntries(entries.map((entry) => {
    const at = entry.indexOf("=");
    return [entry.slice(0, at), entry.slice(at + 1)];
  }));
}

function validate({ dockerfile, legacy, compose }) {
  for (const [name, text] of Object.entries({ Dockerfile: dockerfile, "Dockerfile.mcp": legacy })) {
    const argv = command(text);
    assert.equal(argv[0], "comfyui-mcp", `${name}: unexpected entrypoint`);
    assert.ok(!argv.includes("--comfyui-url"), `${name}: CMD pins --comfyui-url over COMFYUI_URL`);
    assert.ok(!argv.some((arg) => arg.startsWith("--comfyui-url=")), `${name}: CMD pins --comfyui-url= over COMFYUI_URL`);
    assert.equal(environment(text).COMFYUI_URL, DEFAULT_URL, `${name}: generic COMFYUI_URL default lost`);
  }
  assert.match(
    compose,
    /COMFYUI_URL=\$\{COMFYUI_URL:-http:\/\/comfyui:8188\}/,
    "compose.yml: COMFYUI_URL is not overridable with the generic default",
  );
}

function sources() {
  return { dockerfile: read("Dockerfile"), legacy: read("Dockerfile.mcp"), compose: read("compose.yml") };
}

test("shipped command honors an alternate COMFYUI_URL", () => {
  validate(sources());
  const argv = command(sources().dockerfile);
  const stub = mkdtempSync(join(tmpdir(), "comfy-mcp-runtime-"));
  try {
    const cli = join(stub, "comfyui-mcp");
    writeFileSync(cli, "#!/usr/bin/env node\nconsole.log(JSON.stringify({ argv: process.argv.slice(2), url: process.env.COMFYUI_URL }));\n");
    chmodSync(cli, 0o755);
    const alternate = "http://comfy-gateway:80";
    const result = spawnSync(argv[0], argv.slice(1), {
      env: { ...process.env, PATH: `${stub}:${process.env.PATH}`, COMFYUI_URL: alternate },
      encoding: "utf8",
    });
    assert.equal(result.status, 0, result.stderr);
    const observed = JSON.parse(result.stdout);
    assert.equal(observed.url, alternate, "alternate COMFYUI_URL did not reach the process");
    assert.ok(!observed.argv.includes("--comfyui-url"), "argv still overrides COMFYUI_URL");
  } finally {
    rmSync(stub, { recursive: true, force: true });
  }
});

test("runtime target wiring rejects unsafe mutations (negative controls)", () => {
  const base = sources();
  assert.throws(
    () => validate({
      ...base,
      dockerfile: base.dockerfile.replace(
        '"--allow-unauthenticated-non-loopback"',
        '"--comfyui-url", "http://comfyui:8188", "--allow-unauthenticated-non-loopback"',
      ),
    }),
    /pins --comfyui-url/,
    "a re-pinned URL flag must be rejected",
  );
  assert.throws(
    () => validate({ ...base, legacy: base.legacy.replace(`COMFYUI_URL=${DEFAULT_URL} `, "") }),
    /generic COMFYUI_URL default lost/,
    "a lost image default must be rejected",
  );
  assert.throws(
    () => validate({
      ...base,
      compose: base.compose.replace(`COMFYUI_URL=\${COMFYUI_URL:-${DEFAULT_URL}}`, `COMFYUI_URL=${DEFAULT_URL}`),
    }),
    /not overridable/,
    "a hardcoded Compose URL must be rejected",
  );
});
