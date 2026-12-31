# Hindsight MCP - working gateway configuration and candidate

Coolify UUID `aglen8ervlo2lpi30oz8iii9`.
- `Caddyfile` is the preserved working production configuration (22.11.2026); SHA-256 `ef90edbd744c6839416272652215130a79008729e1297746cb86b3b2994d34b8`.
- `Dockerfile` and `.dockerignore` were recovered from existing PR #132.
- The dedicated Vectorize Hindsight admin route and proposed 14-bank variant were retired with the admin gateway cleanup. Shared Hindsight routes, databases, per-agent banks, volumes and security gates are preserved.
- `compose.candidate.yml` remains a candidate only. Do not switch Coolify without authenticated cross-bank/ACL tests and formal authorization.

Build: `docker build -f mcp/hindsight-mcp/Dockerfile -t hindsight-mcp:staging mcp/hindsight-mcp/`.
