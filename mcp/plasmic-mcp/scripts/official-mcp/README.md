# Official Plasmic MCP integration (pinned, attributed)

Official workflow source: https://docs.plasmic.app/learn/plasmic-mcp/ and the pinned upstream setup guide referenced in `PIN.json`.
The official Plasmic MCP is the `plasmic-designer` skill plus Chrome DevTools MCP (`chrome-devtools-mcp`), which drives the signed-in Plasmic Studio page through the browser-side `PLASMIC_AI_TOOLS` API.

- Upstream Plasmic repository: https://github.com/plasmicapp/plasmic
- Pinned upstream commit: `2ca77b0648168f791682bba30a919eb3a7918c2e`
- Official skill and references: `ai/skills/plasmic-designer` at that commit (attribution: Plasmic / plasmicapp/plasmic)
- License: MIT, Copyright (c) 2021 Plasmic; the upstream `LICENSE.md` at the pinned commit is preserved in `LICENSE.md`
- Chrome DevTools MCP package: `chrome-devtools-mcp@1.17.0` (BSD-3-Clause, ChromeDevTools; npm integrity and git head in `PIN.json`)

`chrome-devtools.mcp.json` is the native OpenCode MCP configuration equivalent to the official guide, pinned to the exact package version and matching the verified shared-runtime arguments: `--no-usage-statistics --no-performance-crux --headless --executablePath /opt/google/chrome/chrome --userDataDir /srv/multica-zar/.local/share/plasmic-studio-chrome`.

The pinned upstream skill was imported natively into Multica as `plasmic-designer` (`b9c24e98-3cba-4358-b9e6-a8d38a625443`) without overwriting the existing custom skill (the legacy skill was renamed; native skill.get confirms this id is named `plasmic-designer`). Native agent binding is handled separately by the owner.

## Verification state

Native runtime transport through Chrome DevTools MCP 1.17.0 succeeds after installing official Google Chrome Stable 159.0.8154.112 (signed Google apt package). The isolated browser profile is private (0700) and has no verified cloud login; no browser debugging port is exposed. Designer verification is tracked in ZARI-981. The self-hosted WAB adapter source remains in place until that replacement verification is independently completed.

The previous draft custom Write API client/tools were not committed: the Write API requires a separate enterprise secret and is not the native official MCP workflow.
