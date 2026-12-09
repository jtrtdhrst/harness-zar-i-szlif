#!/bin/sh
# Native Paperclip -> Coolify Hermes Gateway bridge. No vendor override.
# The Coolify resource UUID survives container replacement on deployment.
set -eu
DOCKER=/usr/bin/docker
CONTAINER=2sganhxhhnioiqh4an9g2f4k
status=$("$DOCKER" inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$CONTAINER")
[ "$status" = healthy ] || { echo 'Coolify Hermes Gateway is not healthy' >&2; exit 74; }
pid=$("$DOCKER" inspect --format '{{.State.Pid}}' "$CONTAINER")
case "$pid" in ''|*[!0-9]*) echo 'Invalid container process' >&2; exit 74;; esac
[ "$pid" -gt 1 ] || { echo 'Container process unavailable' >&2; exit 74; }
exec /usr/bin/nsenter -t "$pid" -n /usr/bin/socat STDIO TCP:127.0.0.1:8642,connect-timeout=5
