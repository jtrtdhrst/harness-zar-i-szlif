# OpenCode task-run recovery when a tool call never returns

Date: 2026-12-20. Scope: read-only runtime evidence from ZARI-646 and ZARI-661.
This is an operational limitation record, not a production release approval.
Capacity ownership stays with ZARI-645.

## Observed failure

- 2026-12-20 18:31:57Z, ZARI-645 task `01a294b7-6b23-7e19-9f03-afaa5704daf6`:
  a shell tool call was recorded and returned no result. Host inspection found
  the OpenCode and PTY processes sleeping and no corresponding shell child.
- 18:32:34.928Z, OpenCode run `a4ec7a79` (the task's
  `serve --stdio --port 0`, watching the ZARI-645 workdir) logged
  `Failed to drain Session` with `SQLiteError: database or disk is full`.
- The root filesystem was 100% full at inspection (`/dev/sda1`, 193G, ~1.2G
  available), so SQLite could not grow a database or its WAL.
- A distinct earlier condition is `SQLiteError: database is locked`: 10
  occurrences, all on 2026-12-19, none on 2026-12-20. Do not attribute every
  stalled run to one cause; check the timestamped error first.

## Where the call is lost

In OpenCode's SQLite persistence layer, not in the Multica transport. The
Multica daemon delivered the tool call and never received a tool result. When
the session drain cannot commit, the in-flight result is not published to the
ACP client, so the agent waits with no message of its own.

- `SQLITE_FULL` (`database or disk is full`) fails immediately and is not
  retried into success; the database stays consistent.
- `SQLITE_BUSY` (`database is locked`) waits for the hardcoded
  `busy_timeout=5000` ms and then fails.
- OpenCode 2.5.1 exposes no flag, config key or documented environment variable
  for the busy timeout, WAL behavior or a shell-tool timeout. `serve --help`,
  `debug paths`, `debug config` and the `OPENCODE_*` environment names were
  checked; only `OPENCODE_DB` overrides the database path.

## Two databases, two writers

- Multica task ACP servers (`/opt/opencode/2.5.1/.../opencode acp`, then
  `opencode.exe serve --stdio --port 0`) receive
  `OPENCODE_DB=/proc/self/cwd/.opencode-runtime.db`, so each task writes its own
  workdir database.
- The global `$HOME/.local/share/opencode/opencode.db` (about 249M) is held by
  the long-running background service `/usr/local/bin/opencode serve --service`
  (v2.2.5, no `OPENCODE_DB`; `lsof` shows it as the sole holder). The ACP task
  runtime is v2.5.1, so the background service and the tasks are different
  versions as well as different databases.
- A statement that "the shared database" caused a task failure must name which
  process held it. Disk exhaustion affects both databases.

## Native recovery

- The Multica idle watchdog is the supported recovery. With no new agent
  message it force-stops the run; the platform records the system comment
  "agent produced no new messages for 10m0s and message queue was empty;
  force-stopped by idle watchdog" and reports the task as blocked with
  `failure_reason=idle_watchdog` (for example ZARI-646 task
  `01a294c9-dbb1-723f-8f81-f2a15119695f` at 19:04:47Z).
- The issue is then re-admitted as a new run through the native workflow
  (assignment, comment or persisted wakeup). The workspace, workdir, branch and
  files are preserved; conversation resume is not guaranteed
  (`resume_session=false` / `resume_reachable=false` were observed). The
  in-flight tool call is never resumed.
- Real handoff evidence, ZARI-656 task `01a29558-aa3f-7973-a852-43198fb6dfe1`
  (2026-12-20): last tool result 21:29:23Z, watchdog fired 21:40:52Z
  (`agent finished status=idle_watchdog`, OpenCode aborted after the 5 s cancel
  grace), member comment re-admitted it 21:48:42Z
  (`trigger_comment_id=01a2956d-aa91-76d5-9960-7466b734d7d9`, new run with
  `resume_session=true reuse_workdir=true`) keeping its branch and PR #245, and
  the next handoff reached `in_review` at 21:49:22Z.

## Effective watchdog and timeout configuration

- Every OpenCode task invocation is logged as
  `invoking backend ... provider=opencode ... timeout=0s idle_watchdog_override=10m0s`
  followed by `idle watchdog armed ... window=10m0s`. The effective OpenCode
  idle window is therefore 10 minutes, not the profile's
  `agent_idle_watchdog` (30m).
- `MULTICA_OPENCODE_IDLE_WATCHDOG` (documented default 10m) sets that window.
  `MULTICA_AGENT_TOOL_WATCHDOG` (1h here) is the silence ceiling for a single
  tool call, and `MULTICA_AGENT_TIMEOUT` is unset (`timeout=0s`), so there is no
  absolute per-run wall-clock cap; the watchdogs are the only stall limit.
- Configuration precedence is command-line flag, then environment variable,
  then profile config, then built-in default. `opencode_idle_watchdog` is not an
  accepted `multica config set` key (`unknown config key`), so the OpenCode
  window can only be changed through the daemon environment or flags, not the
  profile file.
- All five recorded idle firings in the zar-prod daemon log show
  `threshold=10m0s tool_in_flight=false`: the watchdog ends a run that is
  silent, not one that is executing a tool.

## Retry and re-admission limits

- The official runs documentation states that a regular run executes at most
  twice by default and that only transient faults are retried automatically
  (runtime offline 2, reclaimed after daemon restart 2, platform-judged
  execution timeout 2, Codex stalled 2, skill bundle download 2, tool network
  interruption up to 3). `idle_watchdog` is not in that table: the failure is
  not retried automatically.
- When no other active run or retry exists, the failure moves an `in_progress`
  issue back to `todo`; a new run starts only from a native trigger
  (assignment, comment, persisted wakeup). Manual retry is
  `multica issue runs <issue-id> --full-id` followed by
  `multica issue rerun-task <run-id>` (keeps files, may continue the session).
- No recurring wakeup, controller or retry loop is authorized for this
  condition; recovery stays a one-shot native trigger after the cause is
  cleared.

## Safe recovery condition

1. Restore free space first (ZARI-645 owns runtime/installation growth) and
   verify headroom with `df` before re-admission.
2. Do not restart healthy long-running tasks; the watchdog only ends idle ones.
3. Re-admit with a new run after capacity is restored. Retrying while the disk
   is full reproduces the same failure unchanged.
4. No supported repair exists in this repository without a vendor patch, which
   is forbidden. Do not add a watchdog, scheduler, retry loop or wider
   permissions for this condition.

## Isolated verification

`scripts/opencode_persistence_fixture.py` reproduces both lost-result modes on
disposable SQLite databases using OpenCode's pragmas (WAL,
`synchronous=NORMAL`, `busy_timeout=5000`); `scripts/test_opencode_persistence_fixture.py`
holds the regressions. Run:

```
python3 scripts/opencode_persistence_fixture.py
python3 -m unittest scripts.test_opencode_persistence_fixture -v
```

- `SQLITE_FULL` via a bounded `max_page_count`: the large result write fails
  immediately (`database or disk is full`, ~0.004 s), the result is absent, a
  retry while the database is still full repeats the same error, a retry after
  space is available succeeds, and `PRAGMA integrity_check` returns `ok`.
- `SQLITE_BUSY` with a second WAL writer: the write fails after the hardcoded
  5 s (`database is locked`, ~5.03 s), the result is absent, a retry after the
  lock is released succeeds, and `integrity_check` returns `ok`.

An idle failure cannot be reproduced deterministically in isolation without
injecting a fault into the daemon/ACP stream, so its native behavior is
verified from the recorded daemon log and the official documentation quoted
above rather than re-simulated.

## Actionable owners

- Multica upstream: `idle_watchdog` is not auto-retried and has no documented
  native re-admission rule; automatic recovery would be a platform retry-policy
  or workflow change, not a local Harness configuration.
- OpenCode upstream: a failed session drain drops the in-flight tool result,
  and the busy timeout is hardcoded at 5000 ms with no documented setting.
- Workspace/runtime owner: disk capacity (ZARI-645) and the OpenCode idle
  window. The profile declares 30m but OpenCode runs with 10m; raising it via
  `MULTICA_OPENCODE_IDLE_WATCHDOG` would delay stall recovery, so this record
  makes no such change.
