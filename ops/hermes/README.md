# Hermes Coolify gateway foreground recovery

## Confirmed failure (2026-12-03 UTC)

The existing `hermes-isolated` Coolify service UUID
`fpe7gmkwires5abh6byx2os5` uses pinned image
`nousresearch/hermes-agent:v0.22.5` (image digest in
`gateway-foreground.json`) and Compose command `["gateway","run"]`.

This image's CLI help, verified inside an isolated container with no network or
persistent mounts, documents `gateway run --no-supervise` as the foreground
fallback when s6 supervision launches gateways. Repeated starts of the original
container completed initialization and then s6 orderly shutdown; native
`hermes_system info` reported `gateway_live=false`. Docker inspect showed
`OOMKilled=false`; some forced stops also followed SIGTERM + 10s grace.

## Approved desired configuration

Change **only** the existing Coolify Compose service `hermes` command to:

```yaml
command: ["gateway", "run", "--no-supervise"]
```

This is a supported CLI flag, not a vendor-code patch, new controller, extra
container, or image upgrade. Do not copy tokens or environment contents into
source control.

## Release and recovery protocol

1. Confirm this exact service UUID, current image ID, current command, current
   state and independent existing-service release HOLD. Read back the live
   Compose configuration without displaying credentials.
2. Obtain independent source review, a formal current-head GitHub approval and
   the trusted COO grant bound to the exact source SHA, target UUID and HOLD.
   A bot bypass is not release admission.
3. Save the original Compose configuration through the supported, protected
   configuration/backup mechanism. Verify restore capability and no concurrent
   Coolify deployment. Do not change any other Compose service or authentication.
4. Apply the one-command difference through native Coolify service configuration.
   Start the **existing** service, not a parallel gateway; verify the image ID
   and all other service/secret settings are unchanged.
5. Confirm the container stays `running/healthy` through two consecutive health
   checks, the native Hermes API reports `gateway_live=true`, and profiles
   `default`, `am-community`, `am-content`, `am-integrations` and
   `av-platform` remain available. Verify a permitted task can run and
   an unauthorized request is denied; record actual tool IDs and readbacks.
6. If it fails, stop repeating identical starts. Investigate the original
   process and use the exact saved Compose rollback via native Coolify, without
   re-enabling unsafe release paths or bypassing HOLD.

This repository change is an **unapplied desired-state contract** until those
release and production acceptance gates are independently verified. Passing CI
or merging this document does not make the running gateway healthy.
