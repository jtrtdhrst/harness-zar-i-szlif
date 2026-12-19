// Startup/configuration regression for the native Git-backed Ubuntu MCP
// candidate (Coolify application mq7dlbs5kdrytj81tmqth984).
//
// It asserts the deployment inputs the candidate needs to start and
// authenticate: the source Dockerfile build, the read-only host configuration
// bind that supplies the bridge bearer token, the existing audit volume, the
// preserved runtime variable names and isolated candidate network names.
// Docker Compose registers the service name as a network alias, so the service
// name itself must never be a production name.
// It embeds no credential and performs no deployment.
import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
// Normalize CRLF so anchors are independent of the checked-out line endings.
const read = (relative) => readFileSync(join(root, relative), "utf8").replace(/\r\n/g, "\n");

const CANDIDATE = "compose.candidate.yml";
const TEMPLATE = "../../ops/coolify/ubuntu-mcp.compose.yaml";
// Production names observed in the live service template. A candidate must
// never answer on a production name, neither through an explicit alias nor
// through the service name that Docker Compose registers automatically.
const PRODUCTION_SERVICE = "ubuntu-mcp";
const PRODUCTION_ALIAS = "ubuntu-mcp-bridge-lkzpdbpxyg1fn8m0uz2aocom";
const CANDIDATE_SERVICE = "ubuntu-mcp-candidate";
const CANDIDATE_ALIAS = "ubuntu-mcp-bridge-mq7dlbs5kdrytj81tmqth984";
const SECRET = /ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}/;

function envEntries(source) {
  const lines = source.split("\n");
  const start = lines.findIndex((line) => line === "    environment:");
  assert.notEqual(start, -1, "environment block missing");
  const entries = {};
  for (let i = start + 1; i < lines.length; i++) {
    const line = lines[i];
    if (/^ {4}\S/.test(line) || /^ {2}\S/.test(line) || /^\S/.test(line)) break;
    const match = line.match(/^ {6}([A-Z][A-Z0-9_]*):\s*'?(.*?)'?$/);
    if (match) entries[match[1]] = match[2];
  }
  return entries;
}

function validate({ compose, template, dockerfile }) {
  // Native Git build from the service-local source Dockerfile - no prebuilt,
  // mutable or digest-pinned image reference in this candidate.
  assert.match(compose, /^    build:\n      context: \.\n      dockerfile: Dockerfile$/m);
  assert.doesNotMatch(compose, /__APPROVED_IMAGE__|:latest\b|:HEAD\b|@sha256:/);
  // The read-only host bind is the only source of the bridge bearer token and
  // known_hosts; the audit volume is the existing named volume.
  assert.match(compose, /^      - '\/home\/opencode\/server\/config\/ubuntu-mcp:\/bridge-config:ro'$/m);
  assert.match(compose, /^      - 'ubuntu-mcp-audit:\/audit'$/m);
  assert.match(compose, /^volumes:\n  ubuntu-mcp-audit:\n    external: true\n    name: ubuntu-mcp-audit$/m);
  // The service name becomes an automatic network alias: it must be the
  // isolated candidate name, never the production one.
  const serviceName = compose.match(/^services:\n(?:  #.*\n)*  ([a-z0-9][a-z0-9-]*):\n/m)?.[1];
  assert.equal(serviceName, CANDIDATE_SERVICE, "isolated candidate service name missing");
  assert.notEqual(serviceName, PRODUCTION_SERVICE, "candidate reuses the production service name");
  // Isolated candidate aliases by default; a production name never appears.
  // Every alias stays overridable so an authorized cutover can restore the
  // production names through native configuration.
  const aliasesBlock = compose.match(/^        aliases:\n((?:(?:          #.*|          - .*)\n)+)/m)?.[1];
  assert.ok(aliasesBlock, "network aliases block missing");
  const aliasEntries = [...aliasesBlock.matchAll(/^          - '(.+)'$/gm)].map((match) => match[1]);
  const aliasDefaults = aliasEntries.map((entry) => {
    const match = entry.match(/^\$\{([A-Z][A-Z0-9_]*):-([a-z0-9-]+)\}$/);
    assert.ok(match, `alias is not configurable with a safe default: ${entry}`);
    return match[2];
  });
  assert.ok(aliasDefaults.includes(CANDIDATE_ALIAS), "candidate bridge alias default missing");
  assert.ok(!aliasDefaults.includes(PRODUCTION_ALIAS), "candidate reuses the production bridge alias");
  assert.ok(!aliasDefaults.includes(PRODUCTION_SERVICE), "candidate reuses the production service alias");
  for (const alias of aliasDefaults) {
    assert.ok(
      alias === CANDIDATE_ALIAS || alias.startsWith(CANDIDATE_SERVICE),
      `alias is not candidate-isolated: ${alias}`);
  }
  // Existing runtime configuration is preserved by variable name. Values may
  // add a default but may not retarget a production variable.
  const candidateEnv = envEntries(compose);
  const templateEnv = envEntries(template);
  assert.deepEqual(Object.keys(candidateEnv).sort(), Object.keys(templateEnv).sort());
  for (const [key, value] of Object.entries(templateEnv)) {
    const reference = value.match(/^\$\{([A-Z][A-Z0-9_]*)\}$/);
    if (reference) {
      const name = reference[1];
      assert.match(candidateEnv[key], new RegExp(`^\\$\\{${name}(?::-?[^}]*)?\\}$`),
        `${key}: production variable ${name} was retargeted`);
    } else {
      assert.equal(candidateEnv[key], value, `${key}: literal runtime value changed`);
    }
  }
  // Dockerfile defaults must agree with the mounted paths, otherwise the
  // container reads the token or writes the audit outside the preserved mounts.
  assert.match(dockerfile, /BRIDGE_TOKEN_FILE=\/bridge-config\/bridge-bearer-token/);
  assert.match(dockerfile, /BRIDGE_AUDIT_FILE=\/audit\/ubuntu-mcp-audit\.jsonl/);
  assert.match(dockerfile, /SSH_MANAGER_KNOWN_HOSTS=\/bridge-config\/known_hosts/);
  // No credential literal in source configuration.
  assert.doesNotMatch(compose, SECRET);
  assert.doesNotMatch(template, SECRET);
}

const inputs = () => ({
  compose: read(CANDIDATE),
  template: read(TEMPLATE),
  dockerfile: read("Dockerfile"),
});

test("candidate preserves the Ubuntu startup and authentication configuration", () => {
  validate(inputs());
});

test("candidate parses as real Docker Compose without resolving secrets", () => {
  const result = spawnSync(
    "docker",
    ["compose", "-f", join(root, CANDIDATE), "config", "--no-interpolate", "--quiet"],
    { encoding: "utf8" },
  );
  assert.equal(result.error, undefined, `docker compose unavailable: ${result.error?.message}`);
  assert.equal(result.status, 0, result.stderr);
});

test("negative controls: unsafe mutations are rejected", () => {
  const mutations = {
    "production-service-name": (input) => {
      input.compose = input.compose.replace(
        `  ${CANDIDATE_SERVICE}:\n`, `  ${PRODUCTION_SERVICE}:\n`);
    },
    "production-bridge-alias": (input) => {
      input.compose = input.compose.replace(
        `\${UBUNTU_MCP_NETWORK_ALIAS:-${CANDIDATE_ALIAS}}`, PRODUCTION_ALIAS);
    },
    "production-service-alias": (input) => {
      input.compose = input.compose.replace(
        `\${UBUNTU_MCP_SERVICE_ALIAS:-${CANDIDATE_SERVICE}}`, PRODUCTION_SERVICE);
    },
    "hardcoded-alias": (input) => {
      input.compose = input.compose.replace(
        `'\${UBUNTU_MCP_NETWORK_ALIAS:-${CANDIDATE_ALIAS}}'`, `'${CANDIDATE_ALIAS}'`);
    },
    "writable-host-bind": (input) => {
      input.compose = input.compose.replace("/bridge-config:ro", "/bridge-config");
    },
    "audit-volume-dropped": (input) => {
      input.compose = input.compose.replace("      - 'ubuntu-mcp-audit:/audit'\n", "");
    },
    "runtime-variable-retargeted": (input) => {
      input.compose = input.compose.replace(
        "SSH_SERVER_UBUNTU_HOST: '${SSH_SERVER_UBUNTU_HOST}'",
        "SSH_SERVER_UBUNTU_HOST: '${UNRELATED_HOST}'");
    },
    "literal-token": (input) => {
      input.compose = input.compose.replace(
        "BRIDGE_PUBLIC_URL: '${BRIDGE_PUBLIC_URL}'",
        "BRIDGE_PUBLIC_URL: 'not-a-url-but-a-literal'");
    },
    "prebuilt-image": (input) => {
      input.compose = input.compose.replace(
        "    build:\n      context: .\n      dockerfile: Dockerfile",
        "    image: '127.0.0.1:5000/ubuntu-mcp:latest'");
    },
  };
  const original = inputs();
  for (const [label, mutate] of Object.entries(mutations)) {
    const input = inputs();
    mutate(input);
    assert.ok(
      Object.keys(original).some((key) => input[key] !== original[key]),
      `${label}: mutation was a no-op`);
    assert.throws(() => validate(input), undefined, label);
  }
});
