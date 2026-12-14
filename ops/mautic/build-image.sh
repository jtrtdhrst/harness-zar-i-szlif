#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DOCKER_BIN="${DOCKER:-docker}"
mapfile -t LOCK < <(python3 - "$ROOT/build.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as source:
    build = json.load(source)
base = build["base_image"]
for value in (
    build["upstream_repository"],
    build["upstream_commit"],
    build["mautic_version"],
    build["flavour"],
    base["tag"] + "@" + base["digest"],
    base["platform"],
    build["local_image"],
):
    print(value)
PY
)

if [[ "${#LOCK[@]}" -ne 7 ]]; then
  printf 'Invalid build lock: expected seven fields, got %s\n' "${#LOCK[@]}" >&2
  exit 2
fi

upstream_repository="${LOCK[0]}"
upstream_commit="${LOCK[1]}"
mautic_version="${LOCK[2]}"
flavour="${LOCK[3]}"
base_tag="${LOCK[4]}"
platform="${LOCK[5]}"
image="${LOCK[6]}"
context="${upstream_repository}#${upstream_commit}"

"$DOCKER_BIN" buildx build \
  --platform "$platform" \
  --pull \
  --build-arg "MAUTIC_VERSION=$mautic_version" \
  --build-arg "FLAVOUR=$flavour" \
  --build-arg "BASE_TAG=$base_tag" \
  --load \
  --tag "$image" \
  "$context"

version_output="$("$DOCKER_BIN" run --rm \
  --network none \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,nodev \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --entrypoint php \
  "$image" \
  /var/www/html/docroot/bin/console --version 2>&1)"
printf '%s\n' "$version_output"
if ! grep -Eq "(^|[^0-9])${mautic_version//./\\.}([^0-9]|$)" <<<"$version_output"; then
  printf 'Built image did not report expected Mautic version %s\n' "$mautic_version" >&2
  exit 1
fi
