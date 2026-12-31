#!/usr/bin/env bash
set -euo pipefail

: "${SOURCE_SHA:?SOURCE_SHA must be the exact PR head SHA}"
[[ "$SOURCE_SHA" =~ ^[0-9a-f]{40}$ ]]
python3 mcp/emailens-mcp/test_compare_docker_image_layers.py -v

# Normalize image config and layer timestamps for repeat-build comparison.
source_epoch=0
failed=0
tmpdir=
cleanup() {
  [[ -z "$tmpdir" ]] || rm -rf -- "$tmpdir"
}
trap cleanup EXIT

requested_services="${REPRO_SERVICES:-emailens-mcp ubuntu-mcp}"
for service in $requested_services; do
  case "$service" in
    emailens-mcp|ubuntu-mcp) ;;
    *) echo "invalid reproducibility service: $service"; exit 1 ;;
  esac
  root="mcp/$service"
  expected_id=
  expected_layers=
  expected_image=
  for iteration in 1 2; do
    image="repro-$service:$iteration"
    # Per-run provenance timestamps change the image index, not the image content.
    docker buildx build --pull --no-cache --provenance=false --build-arg "SOURCE_DATE_EPOCH=$source_epoch" --label "org.opencontainers.image.revision=$SOURCE_SHA" --file "$root/Dockerfile" --output "type=image,name=$image,push=false,rewrite-timestamp=true,unpack=false" "$root"
    actual_id=$(docker image inspect --format '{{.Id}}' "$image")
    actual_layers=$(docker image inspect --format '{{json .RootFS.Layers}}' "$image")
    actual_revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")
    if [[ "$actual_revision" != "$SOURCE_SHA" ]]; then
      printf 'FAIL: %s build %s revision label mismatch: expected %s, got %s\n' "$service" "$iteration" "$SOURCE_SHA" "${actual_revision:-[missing]}"
      failed=1
    else
      printf 'PASS: %s build %s carries org.opencontainers.image.revision=%s\n' "$service" "$iteration" "$actual_revision"
    fi
    if [[ "$iteration" == 1 ]]; then
      expected_id=$actual_id
      expected_layers=$actual_layers
      expected_image=$image
    else
      if [[ "$actual_id" != "$expected_id" ]]; then
        printf 'FAIL: %s image IDs differ: first=%s second=%s\n' "$service" "$expected_id" "$actual_id"
        printf 'First rootfs layers: %s\nSecond rootfs layers: %s\n' "$expected_layers" "$actual_layers"
        failed=1
        tmpdir=$(mktemp -d)
        docker image save --output "$tmpdir/first.tar" "$expected_image"
        docker image save --output "$tmpdir/second.tar" "$image"
        python3 mcp/emailens-mcp/compare-docker-image-layers.py "$tmpdir/first.tar" "$tmpdir/second.tar"
        rm -rf -- "$tmpdir"
        tmpdir=
      else
        printf 'PASS: %s reproducible image ID %s\n' "$service" "$actual_id"
      fi
    fi
  done
done
exit "$failed"
