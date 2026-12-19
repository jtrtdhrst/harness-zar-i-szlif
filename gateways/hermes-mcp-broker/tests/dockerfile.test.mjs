import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const root = path.resolve(import.meta.dirname, "..");
const source = fs.readFileSync(path.join(root, "Dockerfile"), "utf8");
const instructions = source
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line && !line.startsWith("#"));

test("the image uses the existing Node 24 alpine runtime with a verify stage", () => {
  assert.ok(instructions.includes("FROM node:24-alpine AS verify"));
  assert.equal(
    instructions.filter((line) => line.startsWith("FROM ")).at(-1),
    "FROM node:24-alpine",
  );
  assert.ok(source.includes("node --test tests/*.test.mjs"));
});

test("every build-context copy stays inside this directory and exists", () => {
  const copies = instructions.filter((line) => /^(COPY|ADD)\s/.test(line));
  assert.ok(copies.length > 0);
  for (const line of copies) {
    const tokens = line.split(/\s+/);
    const fromStage = tokens.find((token) => token.startsWith("--from="));
    const rest = tokens.slice(1).filter((token) => !token.startsWith("--"));
    assert.ok(rest.length >= 2, line);
    const sources = rest.slice(0, -1);
    for (const item of sources) {
      if (fromStage) {
        assert.ok(item.startsWith("/app/"), `${line} reads only the verify stage`);
        continue;
      }
      assert.ok(!path.isAbsolute(item), `${line} must be relative`);
      assert.ok(!item.split("/").includes(".."), `${line} must not escape the context`);
      assert.ok(fs.existsSync(path.join(root, item)), `${item} must exist`);
    }
  }
});

test("the runtime stage carries no tests, credentials or unrelated files", () => {
  const runtimeStart = instructions.findLastIndex(
    (line) => line === "FROM node:24-alpine",
  );
  assert.ok(runtimeStart > 0);
  const runtime = instructions.slice(runtimeStart);
  const copies = runtime.filter((line) => line.startsWith("COPY "));
  assert.deepEqual(copies, [
    "COPY --from=verify /app/config.mjs ./config.mjs",
    "COPY --from=verify /app/broker.mjs ./broker.mjs",
  ]);
  assert.ok(!runtime.some((line) => /\btests?\b/.test(line)));
  assert.ok(!source.includes("OPENPOST_MCP_TOKEN="));
});

test("the image keeps the loopback health check and broker entrypoint", () => {
  assert.ok(
    instructions.some(
      (line) =>
        line.startsWith("HEALTHCHECK") &&
        line.includes("127.0.0.1:8080/health"),
    ),
  );
  assert.ok(instructions.includes('CMD ["node", "broker.mjs"]'));
  assert.ok(instructions.includes("EXPOSE 8080"));
});
