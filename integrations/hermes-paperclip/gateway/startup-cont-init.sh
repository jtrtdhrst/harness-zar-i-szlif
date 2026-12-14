#!/command/with-contenv /bin/sh
set -eu

exec /opt/hermes/.venv/bin/python -B /opt/hermes/gateway/startup.py reconcile-skills