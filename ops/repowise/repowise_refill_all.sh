#!/usr/bin/env bash
# Drain stale/unwritten model pages; reindex semantic vectors only after actual writes.
set -euo pipefail
MCP=repowise-mcp-lecwi3emh9hjxir7gphmalie
BASE=/opt/repowise-knowledge
# The systemd fast-freshness drop-in already holds the GitHub sync lock.
count() { docker exec -i "$MCP" python3 - < "$BASE/unwritten.py" "$1" --pending | wc -l; }
for repo in product harness; do
  # Full/code-only updates can leave deleted source-keyed flow pages stale.
  # Retire only paths proven absent from committed Git HEAD; keep the prose
  # as tombstones so historical evidence survives without polluting retrieval.
  retired_json=$(docker exec -i "$MCP" python3 - "$repo" --apply < "$BASE/repowise_retire_orphan_flows.py") || {
    echo "ORPHAN_RECONCILE_FAILED repo=$repo" >&2; exit 1;
  }
  retired=$(python3 -c 'import json,sys; print(int(json.load(sys.stdin)["retired"]))' <<< "$retired_json")
  echo "ORPHAN_FLOW_RETIRED repo=$repo count=$retired"
  before=$(count "$repo")
  "$BASE/refill-pages.sh" "$repo" "$MCP"
  after=$(count "$repo")
  if [[ "$after" -ne 0 ]]; then
    echo "PAGES_INCOMPLETE repo=$repo remaining=$after" >&2; exit 1
  fi
  if [[ "$before" -gt 0 || "$retired" -gt 0 ]]; then
    timeout 300 docker exec --workdir "/workspace/$repo" "$MCP" repowise reindex --embedder openai >/dev/null 2>&1 \
      || { echo "REINDEX_FAILED repo=$repo" >&2; exit 1; }
    timeout 120 docker exec --workdir "/workspace/$repo" "$MCP" repowise doctor --repair >/dev/null 2>&1 \
      || echo "REINDEX_DOCTOR_EXIT_NONZERO repo=$repo; verifying stores independently" >&2
    doctor_json=$(timeout 120 docker exec --workdir "/workspace/$repo" "$MCP" repowise doctor --format json 2>/dev/null) || :
    printf '%s\n' "$doctor_json" | python3 -c 'import json,sys; s=sys.stdin.read(); d=json.loads(s[s.index("{"):]); checks={x["id"]:x["ok"] for x in d["checks"]}; (checks.get("vector-store-sync") and checks.get("fts-index-sync")) or sys.exit(13); print("REFILL_STORE_OK")' \
      || { echo "REINDEX_STORE_MISMATCH repo=$repo" >&2; exit 1; }
    echo "REINDEX_DONE repo=$repo regenerated=$before"
  else
    echo "REINDEX_SKIPPED repo=$repo pending=0"
  fi
done
