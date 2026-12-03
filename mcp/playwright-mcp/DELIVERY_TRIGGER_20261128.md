# Controlled owned-source delivery verification, 2026-11-28

Service: playwright-mcp.

This documentation-only fixture intentionally changes the exact owned source root to verify that protected-main pushes select the matching service for CI, immutable OCI image publishing and (where configured) native Coolify webhook candidate deployment. It does not change runtime code, dependencies, credentials, authorization or production promotion policy. Verify the actual GitHub job result, digest, candidate source SHA, health, authenticated MCP behavior, and rollback separately. A skipped or failed build means NOT VERIFIED. Qdrant MCP is retired and must never be added to the build matrix.
