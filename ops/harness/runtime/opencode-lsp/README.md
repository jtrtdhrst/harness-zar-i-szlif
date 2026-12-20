# OpenCode TypeScript LSP configuration

Source-managed record of the verified OpenCode v2 TypeScript LSP stack installed
on the runtime at `/opt/multica-language-tools/lsp-v2-0.2.0-ts-5.9.3`. Role
agents load it through their native per-agent `OPENCODE_CONFIG_CONTENT`. There
is no new service, controller, credential or deployment lane.

## Tracked inputs

| File | Meaning |
| --- | --- |
| `package.json` | Exact direct versions and the `tar` override of the installed stack |
| `package-lock.json` | Installed lockfile; SHA256 `861b17a7e7e0e0a517bbe59ec94ae7b4c4a0cf1aa5082d11fce1f2f528caf3b5` is the identity of the installed tree |
| `lsp-plugin-entry.json` | The LSP element of `OPENCODE_CONFIG_CONTENT.plugins` (TypeScript-only scope) |

`node_modules/`, npm caches and secrets are never tracked (`.gitignore` already
excludes `**/node_modules/`). The lockfile `name` field
(`multica-lsp-runtime.pSNTIp`) is the install directory recorded by npm, not a
published package name.

## Pinned stack

| Package | Version |
| --- | --- |
| `@opencode/plugin` | `2.5.1` (peer of the LSP plugin, provided by the runtime) |
| `@tomdewildt/opencode-lsp` | `0.2.0` |
| `typescript` | `5.9.3` |
| `typescript-language-server` | `6.1.0` |
| `tar` (override) | `8.1.10` |

## Reproduce

From a scratch directory (never the repository root):

```sh
mkdir -p /tmp/opencode-lsp-repro && cd /tmp/opencode-lsp-repro
cp <repo>/ops/harness/runtime/opencode-lsp/package.json \
  <repo>/ops/harness/runtime/opencode-lsp/package-lock.json .
npm ci --ignore-scripts --legacy-peer-deps --omit=peer --no-audit --no-fund
sha256sum package-lock.json   # 861b17a7...caf3b5, unchanged by npm ci
npm ls --omit=peer           # the five pinned versions above
```

`--ignore-scripts` blocks lifecycle scripts, `--legacy-peer-deps` ignores peer
resolution and `--omit=peer` keeps peer packages out of the tree; the runtime
provides `@opencode/plugin` itself. `npm ci` never rewrites the lockfile; a
changed hash means the tracked input is not the installed stack.

## Runtime wiring

`OPENCODE_CONFIG_CONTENT` is native Multica agent state, not a repository file.
It is changed only through the authorized
`multica agent env set <agent-id> --custom-env-stdin` route; this repository
records the reviewed value, it does not grant or install it.

- The LSP entry is one element of the `plugins` array. The independent
  `@tarquinen/opencode-dcp@3.2.0` and `@dietrichgebert/ponytail@5.3.2` entries
  are not owned here and must be preserved.
- **TypeScript only:** the `typescript` server is the only enabled server. The
  other eleven built-in servers (`ansible`, `clojure-lsp`, `eslint`, `gopls`,
  `oxlint`, `pyright`, `ruff`, `rust`, `terraform`, `tflint`, `ty`) are
  explicitly `disabled`.
- The TypeScript server runs the tracked
  `node_modules/.bin/typescript-language-server --stdio` and pins
  `tsserver` to the tracked `typescript/lib/tsserver.js` with
  `disableAutomaticTypingAcquisition: true` (no runtime TypeScript download).
- It handles the plugin's TS/JS extension family: `.ts .tsx .js .jsx .mjs
  .cjs .mts .cts`.
- **Automatic read hook disabled:** `hooks.read.disabled` is `true`, so reading
  a file does not start a server; servers start lazily on edit/write/patch and
  diagnostics are reported after changes. No LSP tool is disabled.
- `diagnosticsTimeout` is `10000` ms and `idleTimeout` is `120000` ms.

## Rollback

Restore the prior `OPENCODE_CONFIG_CONTENT` value through the same native
Multica agent env route: remove the LSP entry and keep the DCP and Ponytail
entries. The prior plugin configuration was DCP + Ponytail only. Preserve the
current value before changing it. The `/opt` install is inert once no agent
references it and may be removed separately by an operator; rollback needs no
service restart beyond the agent task reloading its OpenCode config.

## Verification

```sh
python3 -m unittest discover -s ops/harness/runtime/opencode-lsp -p 'test_*.py' -v
```

CI (`.github/workflows/native-opencode-lsp.yml`) runs the same suite after a
clean `npm ci` and asserts the installed tree matches the pins. Runtime
acceptance needs a real task session: `lsp_definition`/`lsp_diagnostics` on a
TypeScript file and no server for an unsupported language. After merge, source
parity means `cmp` of both tracked package files against
`/opt/multica-language-tools/lsp-v2-0.2.0-ts-5.9.3/`, the recorded lock SHA256
and the live per-agent plugin entry. A file diff alone is not runtime proof.

## Known npm audit findings

Snapshot 2026-12-20 with `npm audit --package-lock-only --json`: 16 moderate,
0 high, 0 critical, all `fixAvailable: false`. Two are direct
(`@opencode/plugin`, `@tomdewildt/opencode-lsp`); the rest are transitive under
them (`minimatch`, `glob`, `pacote`, `sigstore`/`tuf-js`, `@npmcli/*`,
`@opencode/util`). The `tar` override pins the reviewed `8.1.10` instead of the
ranges requested upstream. The LSP server runs local code intelligence only;
the audit is a snapshot, not a guarantee, and must be re-run before changing
the lockfile.
