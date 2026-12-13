#!/usr/bin/env bash
set -euo pipefail

: "${SOURCE_SHA:?SOURCE_SHA must be the exact PR head SHA}"
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]]

# Normalize image timestamps so the config and layer IDs are comparable.
source_epoch=0
for service in emailens-mcp ubuntu-mcp; do
  root="mcp/$service"
  expected_id=
  for iteration in 1 2; do
    image="repro-$service:$iteration"
    docker build --pull --no-cache --build-arg "SOURCE_DATE_EPOCH=$source_epoch" \
      --label "org.opencontainers.image.revision=$SOURCE_SHA" \
      --file "$root/Dockerfile" --tag "$image" "$root"
    actual_id=$(docker image inspect --format '{{.Id}}' "$image")
    if [[ "$iteration" == 1 ]]; then
      expected_id=$actual_id
    else
      test "$actual_id" = "$expected_id"
      printf 'PASS: %s reproducible image ID %s\n' "$service" "$actual_id"
    fi
  done
done
