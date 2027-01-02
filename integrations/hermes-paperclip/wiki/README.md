# Hermes Gateway — scoped read-only Paperclip Wiki MCP

**Current production contract: 14 real Hermes profiles; the retired `hermes-test` actor is NOT configured or supported.**

## Retired snapshot synchronization (ZARI-1020)

The Paperclip Wiki snapshot synchronizer (`sync.sh`), its `hermes-paperclip-wiki-sync` systemd units and the obsolete `health/readiness.sh` gate were retired because no installed unit or active consumer remains on the host. The scoped read-only MCP server below remains the tracked source for existing Hermes profiles; do not reinstall a second synchronizer, timer or readiness wrapper from this repository.

## Agent profile isolation

The only current Wiki MCP server source is [`wiki_scoped.py`](wiki_scoped.py), installed in the Hermes persistent data volume at `/opt/data/mcp/wiki_scoped.py`. Each of the 14 real profiles binds its **own** read-only stdio server, e.g.:

```yaml
mcp_servers:
  wiki_fs:
    command: /opt/hermes/.venv/bin/python
    args:
      - /opt/data/mcp/wiki_scoped.py
      - --profile
      - cho
    tools:
      include: [wiki_list, wiki_read, wiki_search]
platform_toolsets:
  api_server:
    - wiki_fs
```

This YAML is illustrative; preserve any other explicitly approved `platform_toolsets.api_server` values rather than replacing the entire list. The scoped code only allows own `wiki/agents/PROFILE/` pages and approved shared locations, rejects traversal/symlinks, exposes only `wiki_list`, `wiki_read` and `wiki_search`, and never writes Paperclip or Hermes state.

## Validation and explicit limitations

- Production empirical 2026-11-03: `hermes -p PROFILE mcp test wiki_fs` **14/14 PASS**, repeated after a Coolify Hermes restart. Evidence `/opt/hermes-gateway-ops/e2e-evidence/real-14-profile-wiki-mcp.json`.
- Real scope-denial test: Engineer requesting `wiki/agents/engineer/` returned one page; CPO requesting the identical prefix returned zero pages. Hermes-native Opik traces prove actual tool spans.
- The live scoped tests run **inside Hermes with its MCP package and Wiki snapshot**. GitHub Actions statically compiles this module and checks the retained gateway sources, but **does not claim production MCP authorization from skipped offline unit tests**.
- The snapshot Wiki MCP does **not** supply short-lived Paperclip `runtimeMcp` grants or privileged production task rights to Hermes. A real Paperclip-issued run must establish agent/run-bound tool permissions and same-run Opik traces before production adapter migration; see canonical [PR #28](https://github.com/miloszspyrka-code/harness-zar-i-szlif/pull/28) and [PR #18](https://github.com/miloszspyrka-code/harness-zar-i-szlif/pull/18).

## Rollback

No sync timer or readiness wrapper remains in source. If restoring a prior verified deployment, restore the independently approved prior unit files and source from Git; retain the authoritative Paperclip Wiki and current Hermes persistent data. Do not delete snapshots or change unrelated agent configurations. Historical `Hermes Test` POC instructions remain available in Git history, not as runnable production documentation.
