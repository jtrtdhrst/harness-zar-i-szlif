# OpenCode task-run recovery when a tool call never returns

Date: 2026-12-20. Scope: read-only runtime evidence from ZARI-646. This is an
operational limitation record, not a production release approval. Capacity
ownership stays with ZARI-645.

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

- The Multica idle watchdog is the supported recovery. The daemon log arms a
  10m0s window per task (the profile config currently declares
  `agent_idle_watchdog` 30m and `agent_tool_watchdog` 1h). With no new agent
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

A disposable SQLite fixture using OpenCode's pragmas (WAL,
`synchronous=NORMAL`, `busy_timeout=5000`) reproduced both failures without
touching a production database: `SQLITE_FULL` failed immediately with
`database or disk is full` and `PRAGMA integrity_check` returned `ok`; a second
WAL writer failed after 5.02s with `database is locked`.
