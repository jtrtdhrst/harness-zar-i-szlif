# Multica ↔ Opik: verified telemetry and operator source

## Current 2026-11-29 production evidence and release gap

### Hermes SDK cost attribution (verified November 29)

The authenticated Multica `run.result.session_id` is only one join key for Hermes SDK traces. A session must be unique among scanned native runs **and** each finished SDK trace must have both timestamps strictly inside the source native run's authenticated `started_at`/`completed_at` interval. Never presume that a bounded scan contains all historical session reuses; traces from a reused session outside the current run interval remain unmodified. Missing run bounds or SDK end timestamps forbid attribution. The exporter retrieves Opik SDK traces by a bounded server-side `thread_id` filter; it validates project, source, integration and existing attribution, then re-reads each **full** canonical trace before PATCH to avoid overwriting truncated metadata. Only allowlisted IDs/names are added; original Hermes metadata and SDK model/provider/token/cost data remain unchanged. A conflicting prior attribution, reused Multica session, too many matches or unrelated integration is left unmodified and reported as a distinct unresolved state. Never attribute by nearby timestamps, infer absent model usage, or claim every SDK/MCP system trace belongs to an issue.

Real production proof: Multica ZARI-214 run `01a228e2-33fb-7db5-8b1a-9c12d7b7c218` has unique SDK session `local-8c8bd1a2b8a2477f9750f8700cc0921c107dece07082b6f32dbb98a6fc44eeb5`. The isolated same-PR source correlated exactly three existing Hermes traces including agent trace `01a228e3-4a0c-7084-8395-7fcc2c78577d`; readback verified Harness project and CHO agent IDs and **bytewise stable canonical JSON hash of original input/output**, preserving the original provider and usage. Opik trace-cost dashboard grouped by `metadata.source_project_id` now shows a nonzero estimated Harness model cost. Historical uncorrelated traces remain explicitly unattributed. Reused ZARI-214 session `local-ac3f...` on two different days is an observed counterexample; no guessed one-to-one mapping is allowed.

- The old `/opt/experiments/multica-poc/bin/multica` executable is gone. The authenticated native CLI is `/usr/local/bin/multica`; the `multica-zar` Unix user with `zar-prod` profile can read the real workspace and six native projects.
- Each lifecycle trace is sourced from a native terminal run (idempotent ID = native run UUID) and carries `source_workspace_id`, `source_project_id`, `source_project_name`, `source_issue_id`, `source_run_id`, `agent_id`, `runtime_id`, `attempt`, usage and measured timing. `multica-project:<UUID>` tags and `metadata.source_project_id` give native Opik per-project filtering, without fragmenting the separate Hermes SDK span tree. `sdk_thread_id` is emitted only when verified in native result.
- Same verified PR source, executed from an isolated temporary directory without modifying any running application, completed a real bounded production export: `DRY_RUN zar eligible 1286 planned_max 1`, then `EXPORT zar eligible 1286 created 1`. Real trace `01a228e8-1ac5-798c-8656-e592f48ec93c` (ZARI-355, CHO, Harness, cancelled) was read back and exactly filtered by project, issue and agent. Unknown token usage remains unavailable, not zero-billed. Six segmentation/privacy tests and other existing offline regressions PASS; PR CI for the updated head must be independently checked.
- VPS currently has **no** `multica-opik-export.service` or `multica-opik-export.timer` installed (observed November 29). Historical success on November 19 is NOT current scheduling proof. The existing bounded exporter timer source is now tracked in this PR, but requires normal independently authorized main promotion and systemd installation before continuous telemetry is claimed.
- Deployment from a reviewed, merged **exact main SHA**: install only `export.py`, `value_metrics.py`, `execution_hygiene.py`, `admission_metrics.py` from that SHA into `/opt/operations/multica-opik/releases/<main-sha>/`, with root-only source permissions, then atomically point `/opt/operations/multica-opik/releases/current` to `<main-sha>`. Do not overwrite historical `/opt/operations/multica-opik/{export.py,value_metrics.py,...}`. Install the exact reviewed systemd service/timer units from main (the service uses `releases/current/export.py`), run `systemctl daemon-reload`, `systemctl enable --now multica-opik-export.timer`, and one bounded `systemctl start multica-opik-export.service`. Verify unit start, two distinct timer invocations, authenticated Opik trace readback, exact project/agent/issue filters, SDK cost correlation, source SHA, journal and rollback. Roll back by disabling the new timer and restoring the previous systemd state; if a previous approved release exists, repoint `current` to its Git SHA. There are no duplicate cron/watchdog jobs or local backup copies; any durable backup goes exclusively to Cloudflare R2. Never deploy directly from an unreviewed PR head or bypass production/security gates.
- ZARI-213 isolation scope is DONE with security_hold=false as of November 29; service-specific identity, protected PR review, main CI and release approval remain separate.

Production target: Żar i Szlif VPS, `/opt/operations/multica-opik/`. Source tracked here; authenticated Multica CLI exports only metadata. No prompt, tool argument, tool output, secret or credential is exported.

## Code and operational behavior

- `export.py` — run lifecycle to self-hosted Opik, source-native issue/run/agent ID and session linking, idempotent metadata patch with explicit project ID, independently read-back scores; recent-issue incremental scan.
- `value_metrics.py` — correctly distinguishes OpenCode Go quota-equivalent USD from actual billed charges. Computes known DeepSeek V4.1 Flash rates by weekday/time UTC, separate uncached input/output/cached reads, and rejects unknown models, missing usage, and cache-write pricing; cost absent rather than fabricated.
- `execution_hygiene.py` — objective tool-call pairing, from native `call_id` only; 27/27 live pair evidence. No content stored.
- `repair_plugin_profiles.py`, `fix_tool_span_types.py`, `fix_ttft.py` — private per-role plugin files, redacted tool typing, and removal of fake TTFT from total API duration in 14 role profiles.
- `multica-opik-export.service` — oneshot service invoked by existing systemd timer; last live run used `--max-items 40 --scan-window-days 3 --quality-items 10`. Missing scores are `unknown`, not fabricated. Full-scan backfill remains available when invoked without `--scan-window-days`.

## Distinct metrics

- `multica_run_completed`: 1 if native run ends completed, 0 if failed or cancelled; not test PASS, task correctness, production approval or release verification.
- `multica_tool_pairing_ratio`: matched native `tool_use`/`tool_result` by `call_id` divided by the maximum number of calls/results, only when a valid series is available; not result quality.
- `go_quota_usage_equivalent_usd`: estimate of OpenCode Go token quota usage from **published tariff**, not additional bill or actual provider invoice. Price source: https://docs.opencode.ai/docs/go/ (checked 2026-11-19). Approximate time tier uses UTC run start; API requests crossing a tier boundary are not individually priced.
- The source does **not** claim model success when an issue is still blocked or no independent GitHub CI/live/E2E evidence exists. Actual output-quality judge remains uncalibrated and content capture remains disabled.

## Live operator evidence — November 19, 2026

- `multica-opik-export.service`: `Result=success`, `ExecMainStatus=0`, timer active. With 3-day incremental scan, batch 40 + quality audit of 10 took 32.619 seconds vs 150-second systemd limit.
- A real native MCP Engineer run, `ZARI-33 / 01a1f496-a86d-717b-a2ca-0f8d40f760b4`: metadata contains `sdk_thread_id`, token/cache usage and model. Opik read-back shows `go_quota_usage_equivalent_usd=0.01357153`, `multica_run_completed=1` (off-peak).
- Opik actual SDK trace `01a1f497-90ef-722d-acc8-89f5e86f8081`: 41 spans, including 23 tool and 15 LLM.
- `multica_tool_pairing_ratio` automatically populated across recent run traces: ZARI-223 26/26, ZARI-261 7/7, ZARI-213 11/11, ZARI-240 12/12; independent readback via Opik MCP.
- Rollback copies in `/opt/operations/multica-opik/backups/`. `python3 -m py_compile`, execution_hygiene and value_metrics pure tests passed on host.

## SECURITY HOLD and native-agent Opik MCP

**ZARI-213 is still blocked**; this draft PR must not be self-merged. The direct workspace `opik` MCP was discovered and temporarily bound to MCP Engineer; its external endpoint `https://mcp-opik.kompaszbiorek.pl/mcp` returned HTTP 401 `invalid_token` because Cloudflare Access origin guard verifies signed JWTs limited to approved human identity. The failed agent binding was disabled; ChatGPT Opik connector's auth may not be copied to the agent.

To get a real authorized agent connection, use a **separately approved Cloudflare Service Auth policy** with a dedicated service principal and a pinned service identity at the origin. The current human-only guard must reject machine access until that new policy/identity is explicitly configured and independently reviewed. Do not bypass Cloudflare Access, disable the guard, share a human token or substitute an unauthenticated internal route.

Machine-to-machine auth docs: https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/ . The current operator's Cloudflare administration credentials are not accessible in the tools; no policy/credential was created.

## Regressions

Pure Python CI in `.github/workflows/opik-telemetry-ci.yml` compiles source and runs offline tests without any secrets. Native E2E release validation is independent and still requires explicitly approved deployment and privilege-scoped review.

Host-only readback: `python3 /opt/operations/multica-opik/export.py --profile zar --max-items 40 --scan-window-days 3 --quality-items 10 --dry-run`.
