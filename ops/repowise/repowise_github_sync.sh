#!/usr/bin/env bash
# Stage and verify GitHub main first; never switch or reset live source worktrees.
# Deployed as /opt/repowise-knowledge/sync-from-github.sh with the helpers from
# this directory. See ops/repowise/README.md for the install map.
set -Eeuo pipefail
exec 9>/run/lock/repowise-github-sync.lock
flock -n 9 || { echo "SYNC_SKIPPED lock-held"; exit 0; }
export REPOWISE_SYNC_LOCK_FD=9
export GIT_TERMINAL_PROMPT=0

BASE=/opt/repowise-knowledge
INDEX_TOOL=$BASE/sync-index-replicas.py
MCP_SMOKE=$BASE/mcp-stage-smoke.py
SEED_GATE=$BASE/repowise_sync_gate.py
STATUS=$BASE/github-main.json
LIVE=/var/lib/docker/volumes/oea9obpkhzbgkmipxwqmz2hj-repowise-workspace/_data
VOLUME=oea9obpkhzbgkmipxwqmz2hj-repowise-workspace
MIRRORS=/home/opencode/projects/repowise-mirrors
MCP=repowise-mcp-lecwi3emh9hjxir7gphmalie
STAGE_ONLY=${REPOWISE_SYNC_STAGE_ONLY:-0}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
STAGE=$BASE/staging-sync-$STAMP-$$
BACKUP=$BASE/rollback/sync-$STAMP-$$
DECISIONS_REL=.repowise/decisions.yaml
DECISIONS_SAVE=$BACKUP/preserved-harness-decisions.yaml
TEST_MCP=repowise-stage-smoke-$STAMP-$$
# A deterministic name lets TERM/INT cleanup stop the Docker-daemon-owned
# indexer even when systemd kills the attached docker CLI.
INDEX_RUNNER=repowise-indexer-$STAMP-$$
SYNC_SNAPSHOT_LAGGED=0
SYNC_LATEST_PRODUCT_SHA=
SYNC_LATEST_HARNESS_SHA=
INDEX_IMAGE=$(docker inspect --format '{{.Config.Image}}' "$MCP")

PRODUCT_SHA=
HARNESS_SHA=
BASELINE_PRODUCT_SHA=
BASELINE_HARNESS_SHA=
CONSUMERS=()
SERVICES_STOPPED=0
PROMOTED=0
VERIFIED=0
RECOVERY_FAILED=0
TEST_CREATED=0

fail() { echo "SYNC_ERROR $*" >&2; exit 1; }

write_status() {
  local tmp
  tmp=$(mktemp "$BASE/.github-main.XXXXXX")
  python3 - "$tmp" "$PRODUCT_SHA" "$HARNESS_SHA" <<'PY'
import datetime, json, sys
path, product, harness = sys.argv[1:]
with open(path, 'w') as fh:
    json.dump({'fetched_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'product': product, 'harness': harness}, fh)
    fh.write('\n')
PY
  chmod 0644 "$tmp"
  mv -f "$tmp" "$STATUS"
}

fetch_main() {
  # Both allowed repositories are public. The canonical GitHub HTTPS URL is
  # pinned per repo: no stale OpenCode container, legacy token sync, user
  # credential helper, or redirect through the former repository owner.
  # A future private-repo migration must install a separately reviewed,
  # scoped read-only GitHub App grant; this fetch fails closed until then.
  local repo mirror repo_url attempt done
  for repo in product harness; do
    mirror=$MIRRORS/$repo.git
    case "$repo" in
      product) repo_url=https://github.com/jtrtdhrst/zar-i-szlif.git ;;
      harness) repo_url=https://github.com/jtrtdhrst/harness-zar-i-szlif.git ;;
      *) fail "repository-outside-canonical-allowlist" ;;
    esac
    [[ -d "$mirror" && ! -L "$mirror" ]] || fail "untrusted-git-mirror repo=$repo"
    [[ $(git --git-dir="$mirror" rev-parse --is-bare-repository) == true ]] ||
      fail "not-a-bare-git-mirror repo=$repo"
    done=0
    for attempt in 1 2 3; do
      if timeout 100 git -c credential.helper= -c core.askpass=/bin/false \
          -c http.extraheader= --git-dir="$mirror" fetch --quiet --depth=50 \
          "$repo_url" +refs/heads/main:refs/heads/main; then
        done=1
        break
      fi
      echo "SYNC_FETCH_RETRY repo=$repo attempt=$attempt" >&2
      sleep 3
    done
    [[ $done == 1 ]] || fail "github-fetch repo=$repo"
  done
  PRODUCT_SHA=$(git --git-dir="$MIRRORS/product.git" rev-parse refs/heads/main)
  HARNESS_SHA=$(git --git-dir="$MIRRORS/harness.git" rev-parse refs/heads/main)
  [[ $PRODUCT_SHA =~ ^[0-9a-f]{40}$ && $HARNESS_SHA =~ ^[0-9a-f]{40}$ ]] || fail "invalid-main-sha"
  echo "SYNC_GITHUB_MAIN product=$PRODUCT_SHA harness=$HARNESS_SHA"
  write_status
}

check_live_worktrees() {
  local repo expected current
  for repo in product harness; do
    expected=$BASELINE_PRODUCT_SHA
    [[ $repo == harness ]] && expected=$BASELINE_HARNESS_SHA
    current=$(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD)
    [[ $current == "$expected" ]] || fail "live-worktree-changed-during-stage repo=$repo live=$current baseline=$expected; preserving live worktree"
  done
}

# Prepare source updates without altering a running checkout. Only fast-forward
# Git commits already verified against private GitHub main in the staged index.
# Refuse any overlapping local tracked/untracked path; leave unrelated dirty
# submodules and files intact.
prepare_live_sources() {
  local repo old expected path
  local -a changed
  for repo in product harness; do
    old=$BASELINE_PRODUCT_SHA
    expected=$PRODUCT_SHA
    [[ $repo == harness ]] && { old=$BASELINE_HARNESS_SHA; expected=$HARNESS_SHA; }
    [[ $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD) == "$old" ]] || fail "source-head-moved repo=$repo"
    git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" merge-base --is-ancestor "$old" "$expected" || fail "source-non-fast-forward repo=$repo"
    mapfile -d '' -t changed < <(git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" diff --name-only -z "$old" "$expected")
    for path in "${changed[@]}"; do
      if [[ $repo == harness && $path == "$DECISIONS_REL" ]] &&
         [[ -n $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" status --porcelain -- "$path") ]]; then
        # A generated, accepted decision store is tracked by OLD Git, but
        # current main intentionally deletes that tracked path. Preserve it
        # only when the independently indexed stage has identical bytes.
        [[ -z $(git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" ls-tree -r --name-only "$expected" -- "$path") ]] || fail "decisions-still-tracked-in-target"
        [[ -f "$LIVE/$repo/$path" && -f "$STAGE/$repo/$path" ]] || fail "decisions-preserve-missing"
        cmp -s "$LIVE/$repo/$path" "$STAGE/$repo/$path" || fail "decisions-changed-since-stage"
        echo "SOURCE_GENERATED_DECISIONS_ADMITTED bytes=$(wc -c < "$LIVE/$repo/$path")"
        continue
      fi
      [[ -z $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" status --porcelain -- "$path") ]] || fail "source-dirty-overlap repo=$repo path=$path"
    done
    git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" fetch --quiet --no-tags "$STAGE/$repo" "$expected" || fail "source-fetch-failed repo=$repo"
    echo "SOURCE_PREPARED repo=$repo old=$old new=$expected paths=${#changed[@]}"
  done
}

advance_live_sources() {
  local repo old expected now preserve_decisions
  for repo in product harness; do
    old=$BASELINE_PRODUCT_SHA
    expected=$PRODUCT_SHA
    [[ $repo == harness ]] && { old=$BASELINE_HARNESS_SHA; expected=$HARNESS_SHA; }
    now=$(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD)
    [[ $now == "$old" ]] || fail "source-head-drift-during-promotion repo=$repo"
    preserve_decisions=0
    if [[ $repo == harness && $old != "$expected" ]] &&
       [[ -f "$LIVE/$repo/$DECISIONS_REL" && -f "$STAGE/$repo/$DECISIONS_REL" ]] &&
       [[ -z $(git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" ls-tree -r --name-only "$expected" -- "$DECISIONS_REL") ]]; then
      cmp -s "$LIVE/$repo/$DECISIONS_REL" "$STAGE/$repo/$DECISIONS_REL" || fail "decisions-promotion-source-changed"
      [[ -d "$BACKUP" && ! -e "$DECISIONS_SAVE" ]] || fail "decisions-backup-not-ready"
      cp -p "$LIVE/$repo/$DECISIONS_REL" "$DECISIONS_SAVE" || fail "decisions-preserve-copy-failed"
      cmp -s "$DECISIONS_SAVE" "$STAGE/$repo/$DECISIONS_REL" || fail "decisions-preserve-readback-failed"
      if git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" ls-files --error-unmatch -- "$DECISIONS_REL" >/dev/null 2>&1; then
        git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" restore --source=HEAD --worktree -- "$DECISIONS_REL" || fail "decisions-source-restore-failed"
      fi
      preserve_decisions=1
    fi
    if [[ $old != "$expected" ]]; then
      # An unrelated live Git reader/writer may briefly own index.lock.
      # Never delete the lock or bypass the fail-closed HEAD/readback gates.
      local attempt merge_output
      for attempt in 1 2 3; do
        if merge_output=$(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" merge --ff-only "$expected" 2>&1); then
          [[ -z $merge_output ]] || printf '%s\n' "$merge_output"
          break
        fi
        printf '%s\n' "$merge_output" >&2
        # Retry ONLY the exact live repo's transient index.lock collision.
        [[ $merge_output == *"$LIVE/$repo/.git/index.lock"* &&
           $merge_output == *"File exists"* ]] ||
          fail "source-fast-forward-failed repo=$repo"
        [[ $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD) == "$old" ]] ||
          fail "source-head-drift-after-lock repo=$repo"
        [[ $attempt -lt 3 ]] || fail "source-index-lock-retries-exhausted repo=$repo"
        echo "SOURCE_INDEX_LOCK_RETRY repo=$repo attempt=$attempt" >&2
        sleep 2
      done
    fi
    if [[ $preserve_decisions == 1 ]]; then
      cp -p "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL" || fail "decisions-post-merge-restore-failed"
      cmp -s "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL" || fail "decisions-post-merge-readback-failed"
      echo "SOURCE_GENERATED_DECISIONS_PRESERVED"
    fi
    [[ $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD) == "$expected" ]] || fail "source-advance-readback-failed repo=$repo"
    echo "SOURCE_ADVANCED repo=$repo commit=$expected"
  done
}

restore_live_sources() {
  local repo baseline now
  for repo in product harness; do
    baseline=$BASELINE_PRODUCT_SHA
    [[ $repo == harness ]] && baseline=$BASELINE_HARNESS_SHA
    now=$(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD) || return 1
    if [[ $repo == harness && -f "$DECISIONS_SAVE" && $now != "$baseline" ]] &&
       [[ -f "$LIVE/$repo/$DECISIONS_REL" ]]; then
      cmp -s "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL" || return 1
      mv "$LIVE/$repo/$DECISIONS_REL" "$BACKUP/preserved-harness-decisions-after-failure.yaml" || return 1
    fi
    if [[ $now != "$baseline" ]]; then
      # Native merge-aware reset preserves unrelated dirty paths, unlike --hard.
      git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" reset --merge "$baseline" || return 1
    fi
    if [[ $repo == harness && -f "$DECISIONS_SAVE" ]]; then
      cp -p "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL" || return 1
      cmp -s "$DECISIONS_SAVE" "$LIVE/$repo/$DECISIONS_REL" || return 1
    fi
    [[ $(git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" rev-parse HEAD) == "$baseline" ]] || return 1
    echo "SOURCE_ROLLBACK_OK repo=$repo commit=$baseline"
  done
}

run_indexer() {
  [[ "$INDEX_RUNNER" == repowise-indexer-"$STAMP"-"$$" ]] || fail "index-runner-identity-drift"
  if docker inspect "$INDEX_RUNNER" >/dev/null 2>&1; then fail "index-runner-name-collision"; fi
  docker run --rm --network none --name "$INDEX_RUNNER" --label "zari.stage.path=$STAGE" \
    --memory=6g --memory-swap=7g --cpus=2 \
    --mount "type=bind,source=$STAGE,target=/workspace" \
    --workdir /workspace --entrypoint /usr/bin/env "$INDEX_IMAGE" \
    -i HOME=/tmp PATH="$IMAGE_PATH" REPOWISE_TELEMETRY_DISABLED=1 \
    DO_NOT_TRACK=1 REPOWISE_NO_COST_TRACKING=1 "$@"
}

start_consumers() {
  local name
  for name in "${CONSUMERS[@]}"; do
    [[ $name == repowise-mcp-* ]] && continue
    if [[ $(docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true) != true ]]; then
      docker start "$name" >/dev/null
    fi
  done
  for name in "${CONSUMERS[@]}"; do
    [[ $name == repowise-mcp-* ]] || continue
    if [[ $(docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true) != true ]]; then
      docker start "$name" >/dev/null
    fi
  done
  SERVICES_STOPPED=0
}

stop_consumers() {
  local name
  SERVICES_STOPPED=1
  for name in "${CONSUMERS[@]}"; do
    [[ $name == repowise-mcp-* ]] || continue
    if [[ $(docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true) == true ]]; then
      docker stop --time 30 "$name" >/dev/null
    fi
  done
  for name in "${CONSUMERS[@]}"; do
    [[ $name == repowise-mcp-* ]] && continue
    if [[ $(docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true) == true ]]; then
      docker stop --time 30 "$name" >/dev/null
    fi
  done
  SERVICES_STOPPED=1
}

cleanup() {
  local rc=$?
  local runner_stage=""
  trap - EXIT TERM INT
  set +e
  # docker run --rm only removes the container after its process exits. If
  # systemd terminates the Docker CLI, its Docker-daemon-owned indexer can
  # continue in the background unless we stop the exact scoped container.
  if docker inspect "$INDEX_RUNNER" >/dev/null 2>&1; then
    runner_stage=$(docker inspect "$INDEX_RUNNER" --format '{{index .Config.Labels "zari.stage.path"}}' 2>/dev/null)
    if [[ "$runner_stage" == "$STAGE" ]]; then
      docker rm -f "$INDEX_RUNNER" >/dev/null 2>&1 || rc=1
      echo "SYNC_INDEX_RUNNER_CLEANED name=$INDEX_RUNNER"
    else
      echo "SYNC_CRITICAL refusing to stop indexer with foreign stage label" >&2
      rc=1
    fi
  fi
  if [[ $TEST_CREATED == 1 ]]; then docker rm -f "$TEST_MCP" >/dev/null 2>&1; fi
  if [[ $PROMOTED == 1 && $VERIFIED != 1 ]]; then
    echo "SYNC_RECOVERY post-promotion verification failed; restoring backup=$BACKUP" >&2
    stop_consumers
    local args=(python3 "$INDEX_TOOL" rollback --backup-root "$BACKUP")
    local name
    for name in "${CONSUMERS[@]}"; do args+=(--require-stopped "$name"); done
    if "${args[@]}" && restore_live_sources; then
      PROMOTED=0
      start_consumers
    else
      echo "SYNC_CRITICAL database-or-git-rollback-failed backup=$BACKUP; consumers remain stopped" >&2
      RECOVERY_FAILED=1
      rc=1
    fi
  fi
  if [[ $SERVICES_STOPPED == 1 && $RECOVERY_FAILED == 0 ]]; then
    if ! start_consumers; then
      echo "SYNC_CRITICAL service-restart-failed consumers=${CONSUMERS[*]}" >&2
      rc=1
    fi
  fi
  unset REPOWISE_API_KEY REPOWISE_EMBEDDER
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

# A previously published index can be behind a fast-forwarded live Git checkout
# after an interrupted promotion. Verify the index against its OWN recorded SHA,
# never trust an advanced checkout as proof that the database was reindexed.
read_indexed_baseline() {
  local repo=$1 live_sha=$2 indexed
  indexed=$(python3 - "$LIVE/$repo/.repowise/state.json" <<'STATEPY'
import json, re, sys
from pathlib import Path
try:
    value = json.loads(Path(sys.argv[1]).read_text())['last_sync_commit']
except (OSError, ValueError, KeyError, TypeError):
    sys.exit(3)
if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{40}', value):
    sys.exit(3)
print(value)
STATEPY
  ) || fail "invalid-indexed-commit repo=$repo"
  [[ $indexed =~ ^[0-9a-f]{40}$ ]] || fail "invalid-indexed-commit repo=$repo"
  git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" merge-base --is-ancestor "$indexed" "$live_sha" ||
    fail "indexed-commit-not-ancestor repo=$repo"
  git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" diff --quiet ||
    fail "dirty-live-source repo=$repo"
  git -c "safe.directory=$LIVE/$repo" -C "$LIVE/$repo" diff --cached --quiet ||
    fail "dirty-live-index repo=$repo"
  printf '%s\n' "$indexed"
}

# BEGIN VERIFIED_R2_ROLLBACK_ARCHIVE
# A local snapshot is needed during promotion and automatic recovery only.
# Successful snapshots are archived into the existing encrypted R2 repository.
# A failed or interrupted upload/readback keeps the local snapshot for retry.
archive_verified_rollback() (
  set -Eeuo pipefail
  umask 077
  local rollback_path=$1
  local restic_env=${2:-/root/coolify-secrets/restic-r2.env}
  [[ -f "$restic_env" && ! -L "$restic_env" ]] || return 1
  set -a
  . "$restic_env"
  set +a
  case "${RESTIC_REPOSITORY:-}" in
    s3:https://*.r2.cloudflarestorage.com/bacupcoolify|s3:https://*.r2.cloudflarestorage.com/bacupcoolify/*) ;;
    *) echo "ROLLBACK_R2_REPOSITORY_REFUSED" >&2; return 1 ;;
  esac
  python3 - "$BASE/rollback" "$rollback_path" <<'ARCHIVEPY'
import hashlib, json, os, re, shutil, stat, subprocess, sys
from pathlib import Path

root, backup = map(Path, sys.argv[1:])
if (root.is_symlink() or backup.is_symlink() or not backup.is_dir()
        or backup.parent != root or backup.resolve().parent != root.resolve()
        or not re.fullmatch(r"sync-\d{8}T\d{6}Z-\d+", backup.name)):
    raise SystemExit("ROLLBACK_R2_UNSAFE_PATH")
marker = backup / ".verified-archive-ready"
manifest = backup / "manifest.json"
if (not marker.is_file() or marker.is_symlink() or not manifest.is_file()
        or manifest.is_symlink()):
    raise SystemExit("ROLLBACK_R2_NOT_VERIFIED")
if json.loads(manifest.read_text()).get("version") != 1:
    raise SystemExit("ROLLBACK_R2_INVALID_MANIFEST")

def hash_stream(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()

def inventory():
    files = {}
    for p in sorted(backup.rglob("*")):
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode) or p.stat().st_nlink != 1:
            raise RuntimeError("ROLLBACK_R2_UNSAFE_ARTIFACT")
        with p.open("rb") as stream:
            files[p] = hash_stream(stream)
    if not files or manifest not in files or marker not in files:
        raise RuntimeError("ROLLBACK_R2_INCOMPLETE_INVENTORY")
    return files

before = inventory()
cmd = ["restic", "--no-cache", "--retry-lock", "2m"]
result = subprocess.run(cmd + ["backup", "--json", "--tag", "repowise-rollback", str(backup)],
                        check=True, stdout=subprocess.PIPE, text=True, timeout=900)
summaries = [item for line in result.stdout.splitlines()
             if (item := json.loads(line)).get("message_type") == "summary"]
if len(summaries) != 1:
    raise RuntimeError("ROLLBACK_R2_NO_UNIQUE_SUMMARY")
snapshot = summaries[0].get("snapshot_id", "")
if not re.fullmatch(r"[a-f0-9]{8,64}", snapshot):
    raise RuntimeError("ROLLBACK_R2_INVALID_SNAPSHOT")
# Read every archived file back from the exact encrypted snapshot, without
# creating a second local archive. Exit status AND SHA-256 must both match.
for path, expected in before.items():
    with subprocess.Popen(["timeout", "600", *cmd, "dump", snapshot, str(path)],
                          stdout=subprocess.PIPE) as proc:
        actual = hash_stream(proc.stdout)
        if proc.wait() or actual != expected:
            raise RuntimeError("ROLLBACK_R2_READBACK_MISMATCH")
if inventory() != before:
    raise RuntimeError("ROLLBACK_R2_SOURCE_CHANGED")
# Only the exact, verified, successfully published transaction is disposable.
shutil.rmtree(backup)
if backup.exists():
    raise RuntimeError("ROLLBACK_R2_LOCAL_DELETE_INCOMPLETE")
print(f"ROLLBACK_R2_VERIFIED snapshot={snapshot} files={len(before)} local_removed=1")
ARCHIVEPY
)
# END VERIFIED_R2_ROLLBACK_ARCHIVE

[[ -x $INDEX_TOOL && -x $MCP_SMOKE && -x $SEED_GATE ]] || fail "missing sync helper"
# Retry only snapshots explicitly marked after successful live verification.
# No retry or offsite mutation in stage-only mode.
if [[ $STAGE_ONLY != 1 ]]; then
  for archived in "$BASE"/rollback/sync-*; do
    [[ -f "$archived/.verified-archive-ready" ]] || continue
    archive_verified_rollback "$archived" || fail "rollback-r2-retry-failed"
  done
fi
fetch_main
# Capture exact internally consistent live baseline. GitHub main may legitimately
# advance, but concurrent live worktree changes during staged validation must fail.
BASELINE_PRODUCT_SHA=$(git -c "safe.directory=$LIVE/product" -C "$LIVE/product" rev-parse HEAD)
BASELINE_HARNESS_SHA=$(git -c "safe.directory=$LIVE/harness" -C "$LIVE/harness" rev-parse HEAD)
[[ $BASELINE_PRODUCT_SHA =~ ^[0-9a-f]{40}$ && $BASELINE_HARNESS_SHA =~ ^[0-9a-f]{40}$ ]] || fail "invalid-live-baseline-sha"
INDEXED_PRODUCT_SHA=$(read_indexed_baseline product "$BASELINE_PRODUCT_SHA")
INDEXED_HARNESS_SHA=$(read_indexed_baseline harness "$BASELINE_HARNESS_SHA")
# Existing check-live still verifies each SQLite index's repo identity and
# indexed commit, FTS/namespace consistency, and workspace artifacts.
if ! python3 "$INDEX_TOOL" check-live --product-sha "$INDEXED_PRODUCT_SHA" --harness-sha "$INDEXED_HARNESS_SHA"; then
  # The workspace metadata may also lag a fully validated, fast-forwarded wiki
  # index. Admit only a read-only, exact-SHA coherent seed; reindex in stage.
  python3 "$INDEX_TOOL" check-recoverable-workspace --product-sha "$INDEXED_PRODUCT_SHA" --harness-sha "$INDEXED_HARNESS_SHA" ||
    fail "inconsistent-live-baseline"
fi
if [[ $INDEXED_PRODUCT_SHA != "$BASELINE_PRODUCT_SHA" || $INDEXED_HARNESS_SHA != "$BASELINE_HARNESS_SHA" ]]; then
  echo "SYNC_RECOVERABLE_SOURCE_DRIFT product_index=$INDEXED_PRODUCT_SHA product_git=$BASELINE_PRODUCT_SHA harness_index=$INDEXED_HARNESS_SHA harness_git=$BASELINE_HARNESS_SHA"
fi
INITIAL_PRODUCT_SHA=$PRODUCT_SHA
INITIAL_HARNESS_SHA=$HARNESS_SHA
check_live_worktrees
if python3 "$INDEX_TOOL" check-live --product-sha "$PRODUCT_SHA" --harness-sha "$HARNESS_SHA"; then
  echo "SYNC_CURRENT product=$PRODUCT_SHA harness=$HARNESS_SHA"
  VERIFIED=1
  exit 0
fi

echo "SYNC_STAGE_BEGIN path=$STAGE"
mkdir -m 0700 "$STAGE"
python3 "$INDEX_TOOL" seed --stage-root "$STAGE"
for repo in product harness; do
  state=$STAGE/.seed-state-$repo
  mv "$STAGE/$repo/.repowise" "$state"
  rmdir "$STAGE/$repo"
  git clone --quiet --no-hardlinks --no-checkout "$MIRRORS/$repo.git" "$STAGE/$repo"
  expected=$PRODUCT_SHA
  [[ $repo == harness ]] && expected=$HARNESS_SHA
  git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" checkout --quiet --detach "$expected"
  [[ $(git -c "safe.directory=$STAGE/$repo" -C "$STAGE/$repo" rev-parse HEAD) == "$expected" ]] || fail "stage-checkout-mismatch repo=$repo"
  mkdir -p "$STAGE/$repo/.repowise"
  cp -an "$state/." "$STAGE/$repo/.repowise/"
  case "$state" in "$STAGE"/.seed-state-*) rm -rf -- "$state" ;; *) fail "unsafe-stage-state-path" ;; esac
done
chown -R 999:999 "$STAGE"
IMAGE_PATH=$(docker image inspect --format '{{json .Config.Env}}' "$INDEX_IMAGE" | python3 -c 'import json,sys; env=json.load(sys.stdin); print(next((x.split("=",1)[1] for x in env if x.startswith("PATH=")), "/usr/local/bin:/usr/bin:/bin"))')
# Incremental native update is safe only when both staged seeds have already
# passed the full baseline upgrade. A missing/partial seed fails closed.
for repo in product harness; do
  python3 "$SEED_GATE" "$STAGE/$repo/.repowise/state.json" >/dev/null || fail "stage-seed-not-full repo=$repo"
done
run_indexer repowise update --workspace --no-cost-tracking --no-agents --index-only --progress json
# Second pass refreshes structural pages the first pass only decayed (product scripts/*.mjs).
run_indexer repowise update --workspace --no-cost-tracking --no-agents --index-only --progress json
python3 "$INDEX_TOOL" shard --stage-root "$STAGE"
python3 "$INDEX_TOOL" validate --root "$STAGE"
# GitHub main is allowed to move FORWARD during a long staged index. Preserve
# the fully validated initial snapshot, publish it as an explicitly lagged
# knowledge index, and let the existing native timer catch up. A rewrite or
# missing ancestry fails closed; do not substitute new refs for staged bytes.
fetch_main
SYNC_LATEST_PRODUCT_SHA=$PRODUCT_SHA
SYNC_LATEST_HARNESS_SHA=$HARNESS_SHA
if [[ $PRODUCT_SHA != $INITIAL_PRODUCT_SHA || $HARNESS_SHA != $INITIAL_HARNESS_SHA ]]; then
  for repo in product harness; do
    initial=$INITIAL_PRODUCT_SHA
    latest=$SYNC_LATEST_PRODUCT_SHA
    [[ $repo == harness ]] && { initial=$INITIAL_HARNESS_SHA; latest=$SYNC_LATEST_HARNESS_SHA; }
    git --git-dir="$MIRRORS/$repo.git" merge-base --is-ancestor "$initial" "$latest" ||
      fail "main-non-fast-forward-during-stage repo=$repo"
  done
  SYNC_SNAPSHOT_LAGGED=1
  echo "SYNC_MAIN_ADVANCED_STAGE_VALIDATED product=$INITIAL_PRODUCT_SHA harness=$INITIAL_HARNESS_SHA newest_product=$SYNC_LATEST_PRODUCT_SHA newest_harness=$SYNC_LATEST_HARNESS_SHA"
fi
PRODUCT_SHA=$INITIAL_PRODUCT_SHA
HARNESS_SHA=$INITIAL_HARNESS_SHA
check_live_worktrees

export REPOWISE_API_KEY="$(docker inspect "$MCP" --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^REPOWISE_API_KEY=//p')"
export REPOWISE_EMBEDDER="$(docker inspect "$MCP" --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^REPOWISE_EMBEDDER=//p')"
[[ -n $REPOWISE_API_KEY ]] || fail "live-mcp-api-key-missing"
if docker inspect "$TEST_MCP" >/dev/null 2>&1; then fail "test-container-name-collision"; fi
docker run -d --name "$TEST_MCP" --restart=no --network none --memory=1g --cpus=1 \
  --mount "type=bind,source=$STAGE,target=/workspace,readonly" \
  --mount "type=bind,source=$MCP_SMOKE,target=/tmp/mcp-stage-smoke.py,readonly" \
  --env REPOWISE_API_KEY --env REPOWISE_EMBEDDER --env REPOWISE_TELEMETRY_DISABLED=1 --env DO_NOT_TRACK=1 \
  --entrypoint repowise "$INDEX_IMAGE" mcp /workspace --transport streamable-http \
  --host 0.0.0.0 --port 7338 --tools get_answer,get_context,get_symbol,search_codebase,get_risk,get_change_risk,get_why,get_overview,get_health,get_dead_code,list_repos,get_dependency_path,get_execution_flows,get_blast_radius,get_architecture,get_conformance >/dev/null
TEST_CREATED=1
ready=0
for _ in $(seq 1 30); do
  if docker exec "$TEST_MCP" python3 -c 'import socket; s=socket.create_connection(("127.0.0.1",7338),timeout=1); s.close()' >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
[[ $ready == 1 ]] || fail "stage-mcp-did-not-listen"
docker exec "$TEST_MCP" python3 /tmp/mcp-stage-smoke.py

docker rm -f "$TEST_MCP" >/dev/null
TEST_CREATED=0
if [[ $STAGE_ONLY == 1 ]]; then
  echo "SYNC_STAGE_OK path=$STAGE product=$PRODUCT_SHA harness=$HARNESS_SHA"
  VERIFIED=1
  exit 0
fi

mapfile -t CONSUMERS < <(docker ps --filter "volume=$VOLUME" --format '{{.Names}}' | sort)
((${#CONSUMERS[@]} >= 2)) || fail "live-workspace-consumers-not-found"
has_api=0
has_mcp=0
for name in "${CONSUMERS[@]}"; do
  [[ $name == oea9obpkhzbgkmipxwqmz2hj-* ]] && has_api=1
  [[ $name == repowise-mcp-* ]] && has_mcp=1
done
[[ $has_api == 1 && $has_mcp == 1 ]] || fail "required-repowise-consumers-not-found"
# An additional authenticated deployment-publisher sidecar binds the Product
# directory directly, not the named workspace volume. The live-file guard
# intentionally rejects promotion while it is running. Admit its exact scoped
# container to the SAME stop / validate / rollback / restart transaction,
# never by bypassing the live-file guard or ignoring the sidecar's mount.
PUBLISHER=repowise-deployment-publisher-product
if [[ $(docker inspect --format '{{.State.Running}}' "$PUBLISHER" 2>/dev/null || true) == true ]]; then
  docker inspect "$PUBLISHER" | python3 -c '
import json, pathlib, sys
containers=json.load(sys.stdin)
if len(containers)!=1: raise SystemExit("publisher_container_count_mismatch")
c=containers[0]
h=c["HostConfig"]
if c["Config"]["User"]!="999:999" or not h["ReadonlyRootfs"] or h["NetworkMode"]!="host":
    raise SystemExit("publisher_isolation_changed")
live=pathlib.Path("/var/lib/docker/volumes/oea9obpkhzbgkmipxwqmz2hj-repowise-workspace/_data/product").resolve()
episodes=live/".repowise"/"episodes"
mounts=c["Mounts"]
if not any(pathlib.Path(m["Source"]).resolve()==live and not m["RW"] for m in mounts):
    raise SystemExit("publisher_scoped_readonly_product_mount_missing")
if not any(pathlib.Path(m["Source"]).resolve()==episodes and m["RW"] for m in mounts):
    raise SystemExit("publisher_scoped_episodes_mount_missing")
if any(m["RW"] and pathlib.Path(m["Source"]).resolve()!=episodes for m in mounts):
    raise SystemExit("publisher_unexpected_writable_mount")
' || fail "publisher_mount_or_identity_changed"
  CONSUMERS+=("$PUBLISHER")
  echo "SYNC_SCOPED_PUBLISHER_INCLUDED name=$PUBLISHER"
fi
# Coolify staging publisher also bind-mounts the Product subtree directly.
# Discover it by stable, verified Coolify labels (not ephemeral container name).
# Guard remains authoritative: unknown mounts still abort before any file swap.
# Scan running containers, not a mutable single-label filter: a changed Coolify
# label must never silently exclude a publisher that still mounts Product.
# Capture errors explicitly; a process substitution would hide docker failures.
RUNNING_IDS=$(docker ps --quiet) || fail "coolify-docker-list-failed"
[[ -n $RUNNING_IDS ]] || fail "coolify-no-running-containers"
# Project only the identity/isolation/mount fields required for admission.
# Never copy unrelated containers' Config.Env into the sync process.
INSPECT_FORMAT='{"Name":{{json .Name}},"State":{"Status":{{json .State.Status}},"Running":{{json .State.Running}}},"Config":{"User":{{json .Config.User}},"Labels":{"coolify.managed":{{json (index .Config.Labels "coolify.managed")}},"coolify.projectName":{{json (index .Config.Labels "coolify.projectName")}},"coolify.resourceName":{{json (index .Config.Labels "coolify.resourceName")}},"coolify.applicationUuid":{{json (index .Config.Labels "coolify.applicationUuid")}},"com.docker.compose.project":{{json (index .Config.Labels "com.docker.compose.project")}}}},"HostConfig":{"ReadonlyRootfs":{{json .HostConfig.ReadonlyRootfs}},"NetworkMode":{{json .HostConfig.NetworkMode}}},"Mounts":[{{range $i,$m:=.Mounts}}{{if $i}},{{end}}{"Source":{{json $m.Source}},"Destination":{{json $m.Destination}},"RW":{{json $m.RW}}}{{end}}]}'
ALL_RUNNING_INSPECT=$(docker inspect --format "$INSPECT_FORMAT" $RUNNING_IDS) || fail "coolify-docker-inspect-failed"
COOLIFY_PUBLISHER=$(python3 -c '
import json,pathlib,sys
try: containers=[json.loads(line) for line in sys.stdin if line.strip()]
except (ValueError,TypeError): raise SystemExit("publisher_discovery_invalid_json")
if not isinstance(containers,list): raise SystemExit("publisher_discovery_invalid_shape")
live=pathlib.Path("/var/lib/docker/volumes/oea9obpkhzbgkmipxwqmz2hj-repowise-workspace/_data/product").resolve()
episodes=live/".repowise"/"episodes"
app_uuid="gl8bvfjtw2af8hkox4mguzzr"
def touches_product(source):
    path=pathlib.Path(source).resolve()
    return path==live or path in live.parents or live in path.parents
matches=[]
for c in containers:
    name=str(c.get("Name") or "").lstrip("/")
    labels=(c.get("Config") or {}).get("Labels") or {}
    if not isinstance(labels,dict): raise SystemExit("publisher_discovery_invalid_labels")
    sources=[m.get("Source") for m in c.get("Mounts") or [] if m.get("Source")]
    plausible=(labels.get("coolify.applicationUuid")==app_uuid
              or labels.get("com.docker.compose.project")==app_uuid
              or labels.get("coolify.resourceName")=="repowise-deployment-publisher-staging"
              or any(touches_product(source) for source in sources)
                 and name!="repowise-deployment-publisher-product")
    if plausible: matches.append(name)
if len(matches)>1: raise SystemExit("publisher_discovery_expected_exactly_one_got_"+str(len(matches)))
if not matches:
    print("NO_RUNNING_PUBLISHER")
    raise SystemExit(0)
if not matches[0]: raise SystemExit("publisher_discovery_empty_name")
print(matches[0])
' <<< "$ALL_RUNNING_INSPECT") || fail "coolify-publisher-discovery-failed"
unset ALL_RUNNING_INSPECT
if [[ $COOLIFY_PUBLISHER == NO_RUNNING_PUBLISHER ]]; then
  # A stopped Coolify resource cannot hold a live Product bind mount. Admit
  # only the one known resource after a fresh exact-name Docker inspection;
  # never auto-start it or add it to the live-consumer stop/start transaction.
  KNOWN_STOPPED_PUBLISHER=publisher-gl8bvfjtw2af8hkox4mguzzr-20261122T155230
  KNOWN_STOPPED_INSPECT=$(docker inspect --format "$INSPECT_FORMAT" "$KNOWN_STOPPED_PUBLISHER") ||
    fail "coolify-known-stopped-publisher-inspect-failed"
  printf '%s\n' "$KNOWN_STOPPED_INSPECT" | python3 -c '
import json,sys
try: c=json.load(sys.stdin)
except (ValueError,TypeError): raise SystemExit("stopped_publisher_invalid_json")
want={"coolify.managed":"true","coolify.projectName":"repowise-knowledge",
      "coolify.resourceName":"repowise-deployment-publisher-staging",
      "coolify.applicationUuid":"gl8bvfjtw2af8hkox4mguzzr"}
if c.get("Name")!="/publisher-gl8bvfjtw2af8hkox4mguzzr-20261122T155230":
    raise SystemExit("stopped_publisher_name_mismatch")
state=c.get("State") or {}
if state.get("Running") is not False or state.get("Status")!="exited":
    raise SystemExit("stopped_publisher_not_exited")
cfg=c.get("Config") or {}; labels=cfg.get("Labels") or {}; host=c.get("HostConfig") or {}
if any(labels.get(k)!=v for k,v in want.items()):
    raise SystemExit("stopped_publisher_identity_changed")
if cfg.get("User")!="999:999" or host.get("ReadonlyRootfs") is not True or host.get("NetworkMode")!="host":
    raise SystemExit("stopped_publisher_isolation_changed")
' || fail "coolify-known-stopped-publisher-invalid"
  echo "SYNC_COOLIFY_PUBLISHER_STOPPED_VERIFIED name=$KNOWN_STOPPED_PUBLISHER"
else
for coolify_publisher in "$COOLIFY_PUBLISHER"; do
  docker inspect --format "$INSPECT_FORMAT" "$coolify_publisher" | python3 -c '
import json,pathlib,sys
cs=[json.loads(line) for line in sys.stdin if line.strip()]
if len(cs)!=1: raise SystemExit("publisher_container_count_mismatch")
c=cs[0]; cfg=c["Config"]; host=c["HostConfig"]; labels=cfg.get("Labels") or {}
want={"coolify.managed":"true","coolify.projectName":"repowise-knowledge",
      "coolify.resourceName":"repowise-deployment-publisher-staging",
      "coolify.applicationUuid":"gl8bvfjtw2af8hkox4mguzzr"}
if any(labels.get(k)!=v for k,v in want.items()):
    raise SystemExit("publisher_identity_changed")
state=c.get("State") or {}
if state.get("Running") is not True:
    raise SystemExit("publisher_not_running")
if cfg.get("User")!="999:999" or not host.get("ReadonlyRootfs") or host.get("NetworkMode")!="host":
    raise SystemExit("publisher_isolation_changed")
live=pathlib.Path("/var/lib/docker/volumes/oea9obpkhzbgkmipxwqmz2hj-repowise-workspace/_data/product").resolve()
episodes=live/".repowise"/"episodes"
expected={
  "/workspace/product":(live,False),
  "/workspace/product/.repowise/episodes":(episodes,True),
  "/run/lock/repowise-github-sync.lock":(pathlib.Path("/run/lock/repowise-github-sync.lock").resolve(),False),
  "/run/secrets/repowise-token":(pathlib.Path("/etc/repowise-publisher/product.token").resolve(),False),
}
mounts=c["Mounts"]
if len(mounts)!=len(expected): raise SystemExit("publisher_unexpected_mount_count")
seen=set()
for m in mounts:
    dest=m["Destination"]
    if dest not in expected or dest in seen: raise SystemExit("publisher_unexpected_mount")
    seen.add(dest)
    source,rw=expected[dest]
    if pathlib.Path(m["Source"]).resolve()!=source or bool(m["RW"])!=rw:
        raise SystemExit("publisher_mount_or_rw_mismatch")
if seen!=set(expected): raise SystemExit("publisher_mount_missing")
' || fail "coolify-publisher-mount-or-identity-changed"
  CONSUMERS+=("$coolify_publisher")
  echo "SYNC_COOLIFY_PUBLISHER_INCLUDED name=$coolify_publisher"
done
fi
prepare_live_sources
check_live_worktrees
stop_consumers
promote_args=(python3 "$INDEX_TOOL" promote --stage-root "$STAGE" --backup-root "$BACKUP")
for name in "${CONSUMERS[@]}"; do promote_args+=(--require-stopped "$name"); done
"${promote_args[@]}"
PROMOTED=1
advance_live_sources
start_consumers

healthy=0
for _ in $(seq 1 60); do
  state=$(docker inspect --format '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$MCP" 2>/dev/null || true)
  if [[ $state == running\|healthy ]]; then healthy=1; break; fi
  sleep 2
done
[[ $healthy == 1 ]] || fail "production-mcp-not-healthy"
python3 "$INDEX_TOOL" check-live --product-sha "$PRODUCT_SHA" --harness-sha "$HARNESS_SHA"
# BEGIN REPOWISE_INDEX_ONLY_STATUS_GATE
# --index-only deliberately defers rendering changed file pages: Repowise may
# report stale=true with zero commits behind. Never conflate deferred prose
# with an out-of-date code index, invalid repository mapping or wrong SHA.
status_json=$(docker exec "$MCP" repowise status --workspace --format json 2>/dev/null) || fail "live-status-command-failed"
printf '%s\n' "$status_json" | PRODUCT_SHA="$PRODUCT_SHA" HARNESS_SHA="$HARNESS_SHA" LIVE="$LIVE" python3 -c '
import json, os, sqlite3, sys
from pathlib import Path

data = json.load(sys.stdin)
expected = {"product": os.environ["PRODUCT_SHA"], "harness": os.environ["HARNESS_SHA"]}
rows = data.get("repos")
if not (isinstance(rows, list) and len(rows) == len(expected)): raise SystemExit("status-repository-count")
by_alias = {r["alias"]: r for r in rows}
if not (set(by_alias) == set(expected)): raise SystemExit("status-repository-identity")
for alias, sha in expected.items():
    r = by_alias[alias]
    if not (r.get("indexed") is True): raise SystemExit(f"{alias}: index missing")
    if not (r.get("mapping_valid") is True): raise SystemExit(f"{alias}: mapping invalid")
    if not (r.get("head") == sha): raise SystemExit(f"{alias}: Git head mismatch")
    if not (type(r.get("commits_behind")) is int and r["commits_behind"] == 0): raise SystemExit(f"{alias}: Git commits behind")
    if not (type(r.get("stale")) is bool): raise SystemExit(f"{alias}: invalid stale status")
    root = Path(os.environ["LIVE"]) / alias / ".repowise"
    state = json.loads((root / "state.json").read_text())
    if not (state.get("last_sync_commit") == sha): raise SystemExit(f"{alias}: indexed state SHA mismatch")
    if r["stale"]:
        # Repowise status itself marks this status for stale file-scoped
        # documentation. A zero-commit status with NO such pages is suspect.
        db = sqlite3.connect("file:" + str(root / "wiki.db") + "?mode=ro", uri=True)
        try:
            count = db.execute(
                "SELECT COUNT(*) FROM wiki_pages WHERE freshness_status IN (?,?,?) "
                "AND page_type IN (?,?)",
                ("stale", "expired", "needs_refresh", "file_page", "symbol_spotlight"),
            ).fetchone()[0]
        finally:
            db.close()
        if not (count > 0): raise SystemExit(f"{alias}: stale without deferred file documentation")
        print(f"SYNC_STRUCTURAL_DOCS_DEFERRED repo={alias} pages={count}")
print("LIVE_STATUS_INDEX_ONLY_OK")
'
# END REPOWISE_INDEX_ONLY_STATUS_GATE
docker exec "$MCP" python3 - < "$MCP_SMOKE"

# Rebuild vectors with the real embedder: the staged indexer runs without
# network and would otherwise leave mock vectors in the promoted index.
for repo in harness product; do
  timeout 300 docker exec "$MCP" sh -lc "cd /workspace/$repo && repowise reindex --embedder openai" >/dev/null 2>&1 \
    || echo "SYNC_EMBED_FAILED repo=$repo" >&2
  # RepoWise reindex may embed archived tombstones; remove orphan store rows.
  timeout 120 docker exec "$MCP" sh -lc "cd /workspace/$repo && repowise doctor --repair" >/dev/null 2>&1 \
    || echo "SYNC_DOCTOR_EXIT_NONZERO repo=$repo; verifying stores independently" >&2
  doctor_json=$(timeout 120 docker exec "$MCP" sh -lc "cd /workspace/$repo && repowise doctor --format json" 2>/dev/null) || :
  printf '%s\n' "$doctor_json" | python3 -c 'import json,sys; s=sys.stdin.read(); d=json.loads(s[s.index("{"):]); c={x["id"]:x["ok"] for x in d["checks"]}; (c.get("vector-store-sync") and c.get("fts-index-sync")) or sys.exit(13); print("SYNC_STORE_OK")' \
    || fail "sync-store-reconciliation-failed repo=$repo"
done

VERIFIED=1
PROMOTED=0
unset REPOWISE_API_KEY REPOWISE_EMBEDDER
# The run is fully admitted and independently verified: staging is disposable.
# Rollback uses only the separately persisted backup snapshot, never staging.
# Do NOT remove staging on any early failure, stage-only run or failed rollback.
[[ "$STAGE" == "$BASE/staging-sync-$STAMP-${BASHPID}" ]] || fail "stage-cleanup-path-mismatch"
[[ -d "$STAGE" && ! -L "$STAGE" ]] || fail "stage-cleanup-unsafe-directory"
[[ -f "$BACKUP/manifest.json" && ! -L "$BACKUP/manifest.json" ]] || fail "stage-cleanup-no-rollback-manifest"
python3 - "$STAGE" "$BACKUP" "$LIVE" <<'PY'
import json
import pathlib
import sys
stage, backup, live = map(pathlib.Path, sys.argv[1:])
manifest = json.loads((backup / "manifest.json").read_text())
if (manifest.get("version") != 1
        or manifest.get("stage_root") != str(stage)
        or manifest.get("live_root") != str(live)
        or not all((backup / repo / ".repowise/wiki.db").is_file() for repo in ("harness", "product"))):
    raise SystemExit("stage-cleanup-rollback-contract-failed")
PY
rm -rf --one-file-system -- "$STAGE"
[[ ! -e "$STAGE" ]] || fail "stage-cleanup-incomplete"
echo "SYNC_STAGE_PRUNED verified=1 rollback=$BACKUP"
if [[ ${SYNC_SNAPSHOT_LAGGED:-0} == 1 ]]; then
  echo "SYNC_SNAPSHOT_LAGGED published_product=$PRODUCT_SHA published_harness=$HARNESS_SHA latest_product=$SYNC_LATEST_PRODUCT_SHA latest_harness=$SYNC_LATEST_HARNESS_SHA; native timer will retry"
fi
# The verified live state no longer needs a persistent local rollback copy.
# Mark only this transaction, after all live and stage-cleanup gates passed.
[[ ! -e "$BACKUP/.verified-archive-ready" ]] || fail "rollback-r2-marker-exists"
(umask 077; set -o noclobber; printf 'verified\n' > "$BACKUP/.verified-archive-ready") || fail "rollback-r2-marker-failed"
archive_verified_rollback "$BACKUP" || fail "rollback-r2-archive-failed"
echo "SYNC_SUCCESS product=$PRODUCT_SHA harness=$HARNESS_SHA rollback=R2_VERIFIED"
