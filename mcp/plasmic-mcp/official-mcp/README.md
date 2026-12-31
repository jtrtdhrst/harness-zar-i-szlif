# Official Plasmic MCP integration (pinned, attributed)

Official workflow source: https://docs.plasmic.app/learn/plasmic-mcp/ and the pinned upstream setup guide referenced in `PIN.json`.
The official Plasmic MCP is the `plasmic-designer` skill plus Chrome DevTools MCP (`chrome-devtools-mcp`), which drives the signed-in Plasmic Studio page through the browser-side `PLASMIC_AI_TOOLS` API.

- Upstream Plasmic repository: https://github.com/plasmicapp/plasmic
- Pinned upstream commit: `2ca77b0648168f791682bba30a919eb3a7918c2e`
- Official skill and references: `ai/skills/plasmic-designer` at that commit (attribution: Plasmic / plasmicapp/plasmic)
- License: MIT, Copyright (c) 2021 Plasmic; the upstream `LICENSE.md` at the pinned commit is preserved in `LICENSE.md`
- Chrome DevTools MCP package: `chrome-devtools-mcp@1.17.0` (BSD-3-Clause, ChromeDevTools; npm integrity and git head in `PIN.json`)

`chrome-devtools.mcp.json` is the native OpenCode MCP configuration equivalent to the official guide, pinned to the exact package version with usage statistics disabled.

The upstream skill was imported natively into Multica as `plasmic-designer-2` (`b9c24e98-3cba-4358-b9e6-a8d38a625443`) without overwriting the existing custom skill. Native agent binding is handled separately by the owner after the prerequisites are verified.

## Replacement verification blocker

The official workflow requires an interactive Chrome window running Chrome DevTools MCP with a persisted, manually authenticated Plasmic Studio session for the authorized cloud project. No browser was started directly by this cleanup, and no Plasmic Cloud credentials, cookies, project tokens or authorization grants were created or committed here. The authenticated Studio/MCP transport and a real authorized cloud project read/authorization-denial E2E are NOT VERIFIED. The self-hosted WAB adapter source remains in place until that replacement verification is independently completed by the authorized owner/QA path.

The previous draft custom Write API client/tools were not committed: the Write API requires a separate enterprise secret and is not the native official MCP workflow.
