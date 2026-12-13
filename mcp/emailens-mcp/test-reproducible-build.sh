#!/usr/bin/env bash
set -euo pipefail

: "${SOURCE_SHA:?SOURCE_SHA must be the exact PR head SHA}"
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]]

# Normalize image config and layer timestamps for repeat-build comparison.
source_epoch=0
failed=0
for service in emailens-mcp ubuntu-mcp; do
  root="mcp/$service"
  expected_id=
  expected_layers=
  for iteration in 1 2; do
    image="repro-$service:$iteration"
    docker buildx build --pull --no-cache --build-arg "SOURCE_DATE_EPOCH=$source_epoch" \
      --label "org.opencontainers.image.revision=$SOURCE_SHA" \
      --file "$root/Dockerfile" \
      --output "type=image,name=$image,push=false,rewrite-timestamp=true,unpack=false" "$root"
    actual_id=$(docker image inspect --format '{{.Id}}' "$image")
    actual_layers=$(docker image inspect --format '{{json .RootFS.Layers}}' "$image")
    if [[ "$iteration" == 1 ]]; then
      expected_id=$actual_id
      expected_layers=$actual_layers
    else
      if [[ "$actual_id" != "$expected_id" ]]; then
        printf 'FAIL: %s image IDs differ: first=%s second=%s\n' "$service" "$expected_id" "$actual_id"
        printf 'First rootfs layers: %s\nSecond rootfs layers: %s\n' "$expected_layers" "$actual_layers"
        failed=1
      else
        printf 'PASS: %s reproducible image ID %s\n' "$service" "$actual_id"
      fi
    fi
  done
done
exit "$failed"
