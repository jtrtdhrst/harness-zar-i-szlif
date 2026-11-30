#!/usr/bin/env bash
# Existing R2 fleet timer. Back up durable Multica/Hermes role configuration
# and memory via explicit paths, without rescanning rebuildable runtime caches.
set -euo pipefail
umask 077
exec 8>/run/lock/restic-r2-fleet.lock
flock -n 8
set -a
. /root/coolify-secrets/restic-r2.env
set +a
docker info >/dev/null
mapfile -d "" -t volumes < <(find /var/lib/docker/volumes -mindepth 2 -maxdepth 2 -type d -name _data -print0 | sort -z)
if (( ${#volumes[@]} < 1 )); then echo "NO_DOCKER_VOLUMES"; exit 1; fi
rootless=()
if [[ -d /home/opencode/.local/share/docker/volumes ]]; then
  mapfile -d "" -t rootless < <(find /home/opencode/.local/share/docker/volumes -mindepth 2 -maxdepth 2 -type d -name _data -print0 | sort -z)
fi
extra_candidates=(/data/coolify /data/caddy /etc /usr/local/sbin /root/coolify-secrets /root/.hermes /root/opencode-go-proxy /etc/repowise-publisher /home/opencode/server/config /home/opencode/server/data /home/opencode/server/recovery-secrets /home/opencode/projects /opt/hermes-gateway-ops /opt/repowise-knowledge /opt/comfy-mcp-access-bridge)
extras=()
for candidate in "${extra_candidates[@]}"; do [[ -e "$candidate" ]] && extras+=("$candidate"); done

# Explicit durable-state contract. This is NOT a full task-workdir/log/cache
# archive; Multica backend persistence is independently covered in Coolify
# Docker volumes. Never silently omit the role identity and state files.
native_candidates=(
  /srv/multica-zar/.multica/profiles/zar-prod/config.json
  /srv/multica-zar/.multica/profiles/zar-prod/hermes-state
  /srv/multica-zar/.multica/profiles/zar-prod/hermes-session
)
role_root=/srv/multica-zar/hermes-native-agent-homes
# A symlinked profile DIRECTORY can escape the private role root even when the
# leaf entry looks harmless. Resolve each candidate before passing it to Restic.
native_path_within_role() {
  local role_home="$1" candidate="$2" resolved
  resolved="$(realpath -e -- "$candidate")" || return 1
  [[ "$resolved" == "$role_home"/* ]]
}
role_count=0
for role_home in "$role_root"/*; do
  [[ -d "$role_home" && ! -L "$role_home" ]] || { echo "NATIVE_ROLE_ROOT_UNTRUSTED" >&2; exit 1; }
  role_count=$((role_count + 1))
  for candidate in "$role_home"/.env "$role_home"/auth.json "$role_home"/config.yaml \
      "$role_home"/SOUL.md "$role_home"/memories \
      "$role_home"/profiles/*/.env "$role_home"/profiles/*/auth.json \
      "$role_home"/profiles/*/config.yaml "$role_home"/profiles/*/SOUL.md \
      "$role_home"/profiles/*/state.db "$role_home"/profiles/*/state.db-wal \
      "$role_home"/profiles/*/hermes_otel_live.db \
      "$role_home"/profiles/*/hermes_otel_live.db-wal \
      "$role_home"/profiles/*/memories "$role_home"/profiles/*/sessions; do
    if [[ -e "$candidate" || -L "$candidate" ]]; then
      native_path_within_role "$role_home" "$candidate" ||
        { echo "NATIVE_ROLE_LINK_ESCAPE" >&2; exit 1; }
      native_candidates+=("$candidate")
    fi
  done
done
# Missing agent-home trees are a backup failure, not a misleading PASS.
if (( role_count < 6 )); then echo "NATIVE_ROLE_STATE_INCOMPLETE" >&2; exit 1; fi
for candidate in "${native_candidates[@]:0:3}"; do
  [[ -e "$candidate" ]] || { echo "NATIVE_MULTICA_STATE_MISSING" >&2; exit 1; }
done
echo "FLEET_BACKUP_START=$(date -u +%FT%TZ) ROOTFUL=${#volumes[@]} ROOTLESS=${#rootless[@]} EXTRA=${#extras[@]} NATIVE=${#native_candidates[@]} ROLES=$role_count"
timeout --signal=TERM --kill-after=30s 20m \
  restic --no-cache backup --retry-lock 20m --tag fleet-coverage \
    "${volumes[@]}" "${rootless[@]}" "${extras[@]}" "${native_candidates[@]}"
echo "FLEET_BACKUP_COMPLETE=$(date -u +%FT%TZ)"
if ! restic --no-cache forget --retry-lock 20m --tag fleet-coverage --group-by host,tags --keep-daily 7 --keep-weekly 4 --keep-monthly 6; then
  echo "FLEET_RETENTION_DEFERRED" >&2
fi
echo "FLEET_BACKUP_SUCCESS=YES"
/usr/local/sbin/supabase-db-backup-r2
