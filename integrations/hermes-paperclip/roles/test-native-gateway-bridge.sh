#!/bin/sh
# Contract test for the native Paperclip -> Coolify Hermes transport.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SCRIPT="$ROOT/paperclip-hermes-connect.sh"
sh -n "$SCRIPT"
grep -q 'CONTAINER=2sganhxhhnioiqh4an9g2f4k' "$SCRIPT"
grep -q '\[ "$status" = healthy \]' "$SCRIPT"
grep -q 'nsenter -t "$pid" -n' "$SCRIPT"
grep -q 'connect-timeout=5' "$SCRIPT"
! grep -q 'hermes-fpe7gmkwires5abh6byx2os5' "$SCRIPT"
printf '%s\n' 'PASS: stable Coolify identity, health gating, namespace bridge and no stale container'
