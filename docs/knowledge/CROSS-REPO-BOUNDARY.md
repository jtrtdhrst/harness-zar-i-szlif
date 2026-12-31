# Product and Harness - single workspace, separate owners

| Domain | Repository owner | Verify against |
| --- | --- | --- |
| Product UI, onboarding, patrols, fundraising, app DB and product MCP | `product` | Repo source, actual product release SHA, schema and Worker config |
| Independent MCP services, Hermes, Hindsight, Qdrant, Opik and CI/deployment controllers | `harness` | Service source, Coolify deployment, agent runtime |
| Shared API/provider-consumer contracts | `product` + `harness` | Code signatures, endpoint hosts, tests, actual runtime connections |
| Agent orchestration, prompts, source-provider and memory integrations | `harness` | Current Multica/Hermes configuration, not archived Paperclip instructions |

For every new task: inspect the exact repository and SHA through authorized native GitHub access, read affected files and contracts, verify cross-repo impact against current implementation/config/tests/deployment, then document tests, review, rollout and readback. Do not use retired RepoWise lookup tooling or archived Paperclip instructions as active policy.

**Provenance**: Paperclip Wiki historical source is preserved but is NOT a real-time topology, and archived AGENTS.md is not current runtime policy.

Keep original repo code and harness outside this documentation migration.
