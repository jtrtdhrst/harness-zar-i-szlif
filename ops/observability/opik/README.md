# Opik integrations

- `mcp/opik-mcp/` contains the separate Opik MCP server and its access controls.
- `opencode-plugin/` contains the OpenCode telemetry plugin, tests and npm package build.
- `opencode.json` contains the native OpenCode Git plugin entry. Follow the [plugin instructions](opencode-plugin/README.md) to apply it through Multica.

The GitHub Actions workflow builds the plugin on changes to this directory. The retired exporter and its timer are not required. The OpenCode plugin emits passive telemetry and does not change MCP authorization.
