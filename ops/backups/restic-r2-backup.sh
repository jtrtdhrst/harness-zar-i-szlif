#!/usr/bin/env bash
# Existing fleet Restic R2 backup, now also covering durable Multica/Hermes role state.
# Source-managed mirror of /usr/local/sbin/restic-r2-backup.sh. Never embed credentials.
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
# These two existing paths were previously absent from the fleet backup.
# Role homes contain durable private profile/auth/state as well as rebuildable caches.
role_candidates=(/srv/multica-zar/hermes-native-agent-homes /srv/multica-zar/.multica/profiles/zar-prod)
extras=()
for candidate in "${extra_candidates[@]}" "${role_candidates[@]}"; do
  [[ -e "$candidate" ]] && extras+=("$candidate")
done
echo "FLEET_BACKUP_START=$(date -u +%FT%TZ) ROOTFUL=${#volumes[@]} ROOTLESS=${#rootless[@]} EXTRA=${#extras[@]}"
# The rooted exclusions apply only under /srv/multica-zar and cannot silently
# remove cache coverage from unrelated Docker volume and Coolify backup paths.
restic --no-cache backup --retry-lock 20m --tag fleet-coverage \
  --exclude '/srv/multica-zar/hermes-native-agent-homes/**/cache/**' \
  --exclude '/srv/multica-zar/hermes-native-agent-homes/**/installs/**' \
  --exclude '/srv/multica-zar/hermes-native-agent-homes/**/logs/**' \
  --exclude '/srv/multica-zar/hermes-native-agent-homes/**/sessions/**' \
  --exclude '/srv/multica-zar/hermes-native-agent-homes/**/tools/**' \
  --exclude '/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions/**' \
  "${volumes[@]}" "${rootless[@]}" "${extras[@]}"
echo "FLEET_BACKUP_COMPLETE=$(date -u +%FT%TZ)"
if ! restic --no-cache forget --retry-lock 20m --tag fleet-coverage --group-by host,tags --keep-daily 7 --keep-weekly 4 --keep-monthly 6; then
  echo "FLEET_RETENTION_DEFERRED" >&2
fi
echo "FLEET_BACKUP_SUCCESS=YES"
/usr/local/sbin/supabase-db-backup-r2
