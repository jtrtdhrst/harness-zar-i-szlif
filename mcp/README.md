# MCP source index

Each service owns its source, build context and tests under `mcp/<service>/`. Follow the linked README for transport, authentication, configuration, tests and rollback. Use the service directory as the Docker build context.

| Service | Purpose | Primary Dockerfile |
| --- | --- | --- |
| [comfy-mcp](comfy-mcp/README.md) | ComfyUI image workflows and file handling | [Dockerfile](comfy-mcp/Dockerfile) |
| [coolify-mcp](coolify-mcp/README.md) | Coolify resource and deployment operations | [Dockerfile](coolify-mcp/Dockerfile) |
| [emailens-mcp](emailens-mcp/README.md) | Emailens HTTP bridge | [Dockerfile](emailens-mcp/Dockerfile) |
| [github-mcp](github-mcp/README.md) | GitHub operations and upstream read-only tools | [Dockerfile](github-mcp/Dockerfile) |
| [hindsight-mcp](hindsight-mcp/README.md) | Hindsight gateway and bank isolation | [Dockerfile](hindsight-mcp/Dockerfile) |
| [mantic-mcp](mantic-mcp/README.md) | Mautic marketing operations and scoped HTTP access | [Dockerfile.http](mantic-mcp/Dockerfile.http) |
| [multica-mcp](multica-mcp/README.md) | Multica CLI-backed workspace control plane | [Dockerfile](multica-mcp/Dockerfile) |
| [opik-mcp](opik-mcp/README.md) | Opik backend, access guard and proxy | [backend/Dockerfile](opik-mcp/backend/Dockerfile) |
| [plasmic-mcp](plasmic-mcp/README.md) | Self-hosted Plasmic authoring and inspection | [Dockerfile](plasmic-mcp/Dockerfile) |
| [playwright-mcp](playwright-mcp/README.md) | Browser automation and session proxy | [Dockerfile](playwright-mcp/Dockerfile) |
| [supabase-mcp](supabase-mcp/README.md) | Supabase database and storage operations | [Dockerfile](supabase-mcp/Dockerfile) |
| [ubuntu-mcp](ubuntu-mcp/README.md) | Ubuntu operations over authenticated SSH bridge | [Dockerfile](ubuntu-mcp/Dockerfile) |

Opik also contains `access-guard/Dockerfile` and proxy configuration. Comfy includes separate Dockerfiles for the MCP and ComfyUI components. These components have distinct runtime boundaries.

## Pending retirement

`harness-scoped-mcp/` contains the legacy operator helper. Its retirement is tracked in [PR #551](https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/551). Preserve its active consumers until the retirement and rollback checks are complete.

## Source and deployment

- [Build roots](../ops/service-build-roots.json) map source roots to managed resources.
- [Service registry](../ops/coolify-service-registry.json) records Coolify resource identifiers.
- [Image catalog](../ops/mcp-images/catalog.json) records observed image provenance. Its timestamps describe past observations.
- [Repository architecture](../docs/REPOSITORY-ARCHITECTURE.md) explains the boundaries between MCP servers, gateways and applications.

A source directory or passing build does not establish a production release. Verify the exact deployed revision and image digest, authenticated tool calls, unauthorized denial and rollback for each affected service. Do not commit credentials, runtime data or volume contents.
