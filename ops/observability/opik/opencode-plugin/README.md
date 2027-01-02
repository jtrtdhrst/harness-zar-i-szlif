# OpenCode v2 run telemetry plugin

This directory contains the runtime plugin for allowlisted OpenCode session, message, and tool lifecycle metadata. It uses the existing local Multica Opik endpoint and the existing private project `multica-zar-i-szlif`. The source-managed exporter is retired; this plugin is the remaining source-managed passive Opik telemetry mechanism.

## Install

1. Install this package and its pinned `@opencode/plugin` dependency in the runtime image.
2. Add this package directory to the runtime-level OpenCode v2 `plugins` configuration used by the OpenCode server. Keep the configuration in the managed runtime deployment; do not add task-local legacy MCP configuration.
3. Restart one canary OpenCode server and verify its setup environment contains the current `MULTICA_TASK_ID`, `MULTICA_AGENT_ID`, `MULTICA_WORKSPACE_ID`, `MULTICA_TASK_CONFIG_ROOT`, and `MULTICA_RUN_SCOPE`. Confirm an event's fetched session `location.directory` equals the plugin's `ctx.location.directory`. Do not enable writes until both checks match the active native run.
4. Run a native task and read back its trace in the existing Opik project. Confirm trace ownership, deterministic span IDs, and that only the intended run/location appears.

The plugin fails closed when identity is missing, an event session cannot be read, its `location.directory` differs, the project is unavailable, or trace ownership does not match. It exports IDs, event names, a hashed location fingerprint, and complete measured token counts only. `session.usage.updated` carries cumulative per-session totals, so the plugin exports only the increment since the last observed cumulative total for that session (zero baseline for the first observed update; a non-monotonic total exports no usage and re-baselines). It never exports prompts, responses, tool arguments/results, errors, or filesystem paths.

## Rollback

Remove this package from the runtime-level OpenCode v2 plugin configuration and roll back the runtime image to its prior revision. Restart the server and confirm plugin spans stop. The retired exporter and its timer are not present and must not be reintroduced for rollback. Verify two separate native runs in Opik; if either run is misattributed or missing, keep the plugin rolled back and investigate without restoring the retired exporter.
