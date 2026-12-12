#!/usr/bin/env bash
# Existing R2 fleet timer. Back up durable Multica/Hermes role configuration
# and memory via explicit paths; only uv caches are excluded. Stream SQLite
# state through an online snapshot rather than capturing live DB/WAL separately.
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
# uv's cache holds downloadable wheels and metadata, not installed packages or
# application state. Exclude only real uv cache directories within Docker volumes.
uv_cache_excludes=()
for volume in "${volumes[@]}"; do
  for uv_cache in "$volume/cache/uv" "$volume/root/.cache/uv"; do
    [[ -d "$uv_cache" && ! -L "$uv_cache" ]] &&
      uv_cache_excludes+=(--exclude "$uv_cache")
  done
done
rootless=()
if [[ -d /home/opencode/.local/share/docker/volumes ]]; then
  mapfile -d "" -t rootless < <(find /home/opencode/.local/share/docker/volumes -mindepth 2 -maxdepth 2 -type d -name _data -print0 | sort -z)
fi
# Preserve the owned Alpha Moves runtime sources and durable intake/delivery
# receipts without archiving the whole n8n-dl home or render workspace.
extra_candidates=(/data/coolify /data/caddy /etc /usr/local/sbin /root/coolify-secrets /root/.hermes /root/opencode-go-proxy /etc/repowise-publisher /home/opencode/server/config /home/opencode/server/data /home/opencode/server/recovery-secrets /home/opencode/projects /opt/hermes-gateway-ops /opt/repowise-knowledge /opt/comfy-mcp-access-bridge
  /home/n8n-dl/bin/owner_video_job.py
  /home/n8n-dl/bin/youtube_r2_ingest.py
  /home/n8n-dl/bin/r2_to_openshorts.py
  /home/n8n-dl/.alpha-moves-r2/media-receipts
  /srv/alpha-moves-render/v1/releases/20261210-source-intake-v73/source_preflight_v73.py)
extras=()
collect_existing_candidates() {
  local candidate
  for candidate in "$@"; do [[ -e "$candidate" ]] && extras+=("$candidate"); done
}
collect_existing_candidates "${extra_candidates[@]}"

# Stream a SQLite online-backup artifact, never the live database and WAL as
# separately timed filesystem inputs. Restic records it at the live DB path.
alpha_moves_sqlite_database=/home/n8n-dl/state/shorts_delivery_v61.sqlite
alpha_moves_sqlite_wal="${alpha_moves_sqlite_database}-wal"
alpha_moves_sqlite_shm="${alpha_moves_sqlite_database}-shm"
alpha_moves_sqlite_present=0
if [[ -e "$alpha_moves_sqlite_database" || -L "$alpha_moves_sqlite_database" ||
      -e "$alpha_moves_sqlite_wal" || -L "$alpha_moves_sqlite_wal" ]]; then
  if [[ ! -d /home/n8n-dl/state || -L /home/n8n-dl/state ||
        ! -f "$alpha_moves_sqlite_database" || -L "$alpha_moves_sqlite_database" ||
        -L "$alpha_moves_sqlite_wal" || -L "$alpha_moves_sqlite_shm" ]]; then
    echo "ALPHA_MOVES_SQLITE_PATH_UNSAFE" >&2; exit 1
  fi
  sqlite_bytes="$(stat -c '%s' -- "$alpha_moves_sqlite_database")"
  sqlite_wal_bytes=0
  if [[ -e "$alpha_moves_sqlite_wal" ]]; then
    sqlite_wal_bytes="$(stat -c '%s' -- "$alpha_moves_sqlite_wal")"
  fi
  sqlite_free_kib="$(df -Pk -- /var/tmp | awk 'NR == 2 {print $4}')"
  if [[ ! "$sqlite_bytes" =~ ^[0-9]+$ || ! "$sqlite_wal_bytes" =~ ^[0-9]+$ ||
        ! "$sqlite_free_kib" =~ ^[0-9]+$ ]]; then
    echo "ALPHA_MOVES_SQLITE_SPACE_CHECK_FAILED" >&2; exit 1
  fi
  sqlite_required_kib="$(( (sqlite_bytes + sqlite_wal_bytes) * 2 / 1024 + 65536 ))"
  if (( sqlite_free_kib < sqlite_required_kib )); then
    echo "ALPHA_MOVES_SQLITE_INSUFFICIENT_HEADROOM" >&2; exit 1
  fi
  alpha_moves_sqlite_present=1
fi
sqlite_backup_command="$(cat <<'SQLITE_COMMAND'
set -euo pipefail
tmpdir="$(mktemp -d /var/tmp/restic-r2-sqlite.XXXXXX)"
trap 'rm -f -- "$tmpdir/shorts_delivery_v61.sqlite"; rmdir -- "$tmpdir" 2>/dev/null || true' EXIT
python3 - "$1" "$tmpdir/shorts_delivery_v61.sqlite" <<'PYSQLITE'
import sqlite3
import sys
from urllib.parse import quote

source_uri = "file:" + quote(sys.argv[1], safe="/") + "?mode=ro"
source = sqlite3.connect(source_uri, uri=True, timeout=30.0)
destination = sqlite3.connect(sys.argv[2], timeout=30.0)
try:
    source.backup(destination, pages=1000, sleep=0.05)
    if destination.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise RuntimeError("SQLite snapshot integrity check failed")
finally:
    destination.close()
    source.close()
PYSQLITE
cat -- "$tmpdir/shorts_delivery_v61.sqlite"
SQLITE_COMMAND
)"

# Explicit durable-state contract, not a full task-workdir/log/cache archive.
# Role homes may be writable by agents: reject symlink escapes before Restic
# receives ANY path, including the three required Multica state paths.
native_candidates=()
native_role_count=0
native_path_within_root() {
  local root="$1" candidate="$2" canonical_root resolved
  [[ -d "$root" && ! -L "$root" ]] || return 1
  canonical_root="$(realpath -e -- "$root")" || return 1
  [[ "$canonical_root" == "$root" ]] || return 1
  resolved="$(realpath -e -- "$candidate")" || return 1
  [[ "$resolved" == "$canonical_root"/* ]]
}
# Restic stores symlinks as links, not referent content. The existing pinned
# Hermes bootstrap keeps *specific* role files in an operator-approved legacy
# state root. Back up these exact referent files explicitly and reject every
# other link escape; never follow an arbitrary agent-provided symlink.
native_backed_legacy_link() {
  local candidate="$1" trusted_root="$2" role_home="$3" resolved entry role_name logical_name
  # The trusted legacy tree is shared; a basename match alone must NEVER
  # allow a link from role A to role B's credential or config.
  [[ -d "$role_home" && ! -L "$role_home" ]] || return 1
  role_name="${role_home##*/}"
  logical_name="${candidate##*/}"
  [[ "$candidate" == "$role_home/$logical_name" ||
     "$candidate" == "$role_home/profiles/$role_name/$logical_name" ]] || return 1
  [[ -L "$candidate" && -d "$trusted_root" && ! -L "$trusted_root" ]] || return 1
  [[ "$(realpath -e -- "$trusted_root")" == "$trusted_root" ]] || return 1
  resolved="$(realpath -e -- "$candidate")" || return 1
  [[ -f "$resolved" && ! -L "$resolved" ]] || return 1
  [[ "$resolved" == "$trusted_root"/* ]] || return 1
  [[ "${resolved##*/}" == "${candidate##*/}" ]] || return 1
  case "$logical_name" in
    auth.json)
      # Hermes deliberately uses one shared bootstrap auth.json; this is
      # the only cross-profile file permitted by the pinned runtime layout.
      [[ "$resolved" == "$trusted_root/auth.json" ||
         "$resolved" == "$trusted_root/profiles/$role_name/auth.json" ]] || return 1
      ;;
    .env|SOUL.md|config.yaml)
      [[ "$resolved" == "$trusted_root/profiles/$role_name/$logical_name" ]] || return 1
      ;;
    *) return 1 ;;
  esac
  native_legacy_refs_count=$((native_legacy_refs_count + 1))
  for entry in "${native_candidates[@]}"; do
    [[ "$entry" == "$resolved" ]] && return 0
  done
  native_candidates+=("$resolved")
}
collect_native_candidates() {
  local role_root="$1" multica_root="$2" legacy_root="$3" candidate role_home
  native_candidates=("$multica_root/config.json" "$multica_root/hermes-state" "$multica_root/hermes-session")
  native_role_count=0
  native_legacy_refs_count=0
  for candidate in "${native_candidates[@]}"; do
    [[ -e "$candidate" ]] ||
      { echo "NATIVE_MULTICA_STATE_MISSING" >&2; return 1; }
    native_path_within_root "$multica_root" "$candidate" ||
      { echo "NATIVE_MULTICA_LINK_ESCAPE" >&2; return 1; }
  done
  [[ -d "$role_root" && ! -L "$role_root" ]] ||
    { echo "NATIVE_ROLE_ROOT_UNTRUSTED" >&2; return 1; }
  [[ "$(realpath -e -- "$role_root")" == "$role_root" ]] ||
    { echo "NATIVE_ROLE_ROOT_UNTRUSTED" >&2; return 1; }
  for role_home in "$role_root"/*; do
    [[ -d "$role_home" && ! -L "$role_home" ]] ||
      { echo "NATIVE_ROLE_ROOT_UNTRUSTED" >&2; return 1; }
    native_path_within_root "$role_root" "$role_home" ||
      { echo "NATIVE_ROLE_ROOT_UNTRUSTED" >&2; return 1; }
    native_role_count=$((native_role_count + 1))
    for candidate in "$role_home"/.env "$role_home"/auth.json "$role_home"/config.yaml \
        "$role_home"/SOUL.md "$role_home"/memories \
        "$role_home"/profiles/*/.env "$role_home"/profiles/*/auth.json \
        "$role_home"/profiles/*/config.yaml "$role_home"/profiles/*/SOUL.md \
        "$role_home"/profiles/*/state.db "$role_home"/profiles/*/state.db-wal \
        "$role_home"/profiles/*/hermes_otel_live.db \
        "$role_home"/profiles/*/hermes_otel_live.db-wal \
        "$role_home"/profiles/*/memories "$role_home"/profiles/*/sessions; do
      if [[ -e "$candidate" || -L "$candidate" ]]; then
        if native_path_within_root "$role_home" "$candidate"; then
          native_candidates+=("$candidate")
        elif native_backed_legacy_link "$candidate" "$legacy_root" "$role_home"; then
          native_candidates+=("$candidate")
        else
          echo "NATIVE_ROLE_LINK_ESCAPE" >&2; return 1
        fi
      fi
    done
  done
  if (( native_role_count < 6 )); then echo "NATIVE_ROLE_STATE_INCOMPLETE" >&2; return 1; fi
}
collect_native_candidates /srv/multica-zar/hermes-native-agent-homes \
  /srv/multica-zar/.multica/profiles/zar-prod \
  /srv/multica-zar/hermes-clean-20261127/data || exit 1
echo "FLEET_BACKUP_START=$(date -u +%FT%TZ) ROOTFUL=${#volumes[@]} ROOTLESS=${#rootless[@]} EXTRA=${#extras[@]} NATIVE=${#native_candidates[@]} ROLES=$native_role_count LEGACY_LINKS=$native_legacy_refs_count SQLITE=$alpha_moves_sqlite_present"
timeout --signal=TERM --kill-after=30s 5h \
  restic --no-cache backup --retry-lock 20m --tag fleet-coverage \
    "${uv_cache_excludes[@]}" "${volumes[@]}" "${rootless[@]}" "${extras[@]}" "${native_candidates[@]}"
echo "FLEET_BACKUP_COMPLETE=$(date -u +%FT%TZ)"
if (( alpha_moves_sqlite_present )); then
  restic_version="$(restic version 2>/dev/null | awk 'NR == 1 {print $2}')"
  if [[ ! "$restic_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "RESTIC_VERSION_UNVERIFIED" >&2; exit 1
  fi
  if [[ "$restic_version" == "0.18.0" ]]; then
    echo "RESTIC_NESTED_STDIN_FILENAME_UNSUPPORTED" >&2; exit 1
  fi
  if ! restic backup --help 2>&1 | grep -q -- '--stdin-from-command'; then
    echo "RESTIC_STDIN_FROM_COMMAND_UNSUPPORTED" >&2; exit 1
  fi
  timeout --signal=TERM --kill-after=30s 10m \
    restic --no-cache backup --retry-lock 2m \
      --tag fleet-coverage --tag alpha-moves-sqlite \
      --stdin-filename "$alpha_moves_sqlite_database" \
      --stdin-from-command -- bash -c "$sqlite_backup_command" _ "$alpha_moves_sqlite_database"
fi
if ! timeout --signal=TERM --kill-after=30s 20m \
  restic --no-cache forget --retry-lock 20m --tag fleet-coverage --group-by host,tags --keep-daily 7 --keep-weekly 4 --keep-monthly 6; then
  echo "FLEET_RETENTION_DEFERRED" >&2
fi
timeout --signal=TERM --kill-after=30s 10m /usr/local/sbin/supabase-db-backup-r2
echo "FLEET_BACKUP_SUCCESS=YES"
