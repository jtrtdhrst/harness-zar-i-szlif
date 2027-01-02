# Opik telemetry plugin and retired exporter

This directory keeps the active OpenCode Opik telemetry plugin in
`opencode-plugin/`. The plugin emits passive OpenCode traces and its tests
remain in `opencode-plugin/runtime.test.mjs` and
`opencode-plugin/telemetry.test.mjs`.

The unattended `multica-opik-export` exporter subsystem is retired. Its
scripts, systemd service and timer units, exporter-only tests, and the stale
exporter runbook were removed from `main` because no live service, timer,
cron entry, or `/opt/operations/multica-opik` installation exists on the
Ubuntu host. The former files and operational history remain recoverable from
Git history.

Preserved and out of scope:

- `opencode-plugin/` including its package manifest, runtime, telemetry, and
  tests.
- The separate Opik MCP server under `mcp/opik-mcp/` and its access-guard
  workflow.
- Host security controls, credentials, and shared HOLDs.

CI for this directory is limited to the plugin syntax check and Node tests in
`.github/workflows/opik-telemetry-ci.yml`. No secrets are required.