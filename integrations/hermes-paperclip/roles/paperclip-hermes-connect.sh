#!/bin/sh
# Owned Paperclip -> Coolify Hermes Gateway bridge. No vendor source patching.
# Intentionally fails closed if the reviewed Coolify service is absent/unhealthy.
set -eu
DOCKER=/usr/bin/docker
CONTAINER=2sganhxhhnioiqh4an9g2f4k
status=$($DOCKER inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$CONTAINER")
[ "$status" = 'healthy' ] || { echo 'Hermes Coolify gateway unhealthy' >&2; exit 74; }
pid=$($DOCKER inspect --format '{{.State.Pid}}' "$CONTAINER")
case "$pid" in ''|*[!0-9]*) exit 74;; esac
[ "$pid" -gt 1 ] || exit 74
exec /usr/bin/nsenter -t "$pid" -n /usr/bin/socat STDIO TCP:127.0.0.1:8642,connect-timeout=5
