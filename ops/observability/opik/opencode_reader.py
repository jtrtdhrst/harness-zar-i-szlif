#!/usr/bin/env python3
"""Independent, read-only OpenCode per-run telemetry reader.

Reads the configured ``OPENCODE_DB`` (or, when unset, the task-local
``.opencode-runtime.db``) for one completed native Multica run and returns
allowlisted per-message/per-tool segments bounded by the authenticated native
``started_at``/``completed_at`` interval. The SQLite database is opened
read-only (``mode=ro`` plus ``query_only``); it is never written.

What may leave the host: allowlisted model/provider identifiers, numerical
token/cache/reasoning usage, per-response timing and TTFT, tool
category/status/duration and the native run linkage.  Message text, prompts,
tool arguments or results, file paths and credentials are never returned.

Verified limits
- OpenCode sessions are reused across runs, so a ``ses_...`` join alone is
  never run attribution. A global DB session must map to the exact native
  ``work_dir`` before messages inside the native run bounds are attributed;
  out-of-bounds messages are reported as observed session reuse.
- Child-span keys are deterministic for idempotent linkage, but writing them to
  Opik belongs to the exporter integration stage (ZARI-708 / PR #477).  This
  reader therefore returns accurately segmented spans and aggregates only.
- A native usage comparison is a raw counter comparison: cache semantics are
  provider-defined, ``reasoning`` has no native counterpart, and a mismatch is
  not proof of lost usage.
"""
import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import time
import urllib.parse
import uuid
from pathlib import Path

READER_SCHEMA_VERSION = 1
DB_NAME = '.opencode-runtime.db'
# The global runtime DB grows past 512 MiB; indexed reads stay bounded by rows
# and MAX_READ_SECONDS rather than loading the file into memory.
MAX_DB_BYTES = 8 * 1024 * 1024 * 1024
MAX_READ_SECONDS = 30.0
MAX_MESSAGES = 10000
MAX_PARTS_PER_MESSAGE = 1000

SAFE_SESSION = re.compile(r'^ses_[A-Za-z0-9_-]{6,100}$')
SAFE_MODEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}$')
SAFE_PROVIDER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,63}$')
SAFE_VARIANT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,63}$')
SAFE_FINISH = re.compile(r'^[a-z][a-z0-9_]{0,31}$')

# session_v2 is the installed schema; legacy session is accepted only when it
# is the sole session table present and has the verified columns.
SESSION_TABLES = {
    'session_v2': {'id', 'directory'},
    'session': {'id', 'directory'},
}
REQUIRED_TABLES = {
    'session_message': {'id', 'session_id', 'type', 'seq', 'time_created', 'time_updated', 'data'},
    'session_part': {'message_id', 'session_id', 'ordinal', 'type', 'time_created', 'time_updated', 'data'},
}
TOKEN_FIELDS = (('input', ('input',)), ('output', ('output',)), ('reasoning', ('reasoning',)),
                ('cache_read', ('cache', 'read')), ('cache_write', ('cache', 'write')))
NATIVE_TOKEN_FIELDS = (('input', 'input_tokens'), ('output', 'output_tokens'),
                      ('cache_read', 'cache_read_tokens'), ('cache_write', 'cache_write_tokens'))

# Fixed taxonomy: the raw vendor tool name never leaves the host.
TOOL_CATEGORIES = {
    'shell': 'shell', 'bash': 'shell',
    'read': 'retrieval', 'grep': 'retrieval', 'glob': 'retrieval', 'ls': 'retrieval', 'list': 'retrieval',
    'edit': 'edit', 'write': 'edit', 'patch': 'edit', 'multiedit': 'edit',
    'webfetch': 'network', 'websearch': 'network',
    'task': 'delegation', 'subagent': 'delegation',
    'skill': 'skill',
}
TOOL_STATUS = {
    'pending': 'pending', 'running': 'running', 'completed': 'completed',
    'error': 'failed', 'failed': 'failed', 'cancelled': 'cancelled', 'aborted': 'cancelled',
}


class ReaderError(RuntimeError):
    """Hard rejection: unsafe path, invalid run identity or unreadable/oversized DB."""


class _SessionScan:
    """Mutable accumulator for one bounded, read-only session scan."""

    def __init__(self):
        self.messages = []
        self.tools = []
        self.soft = set()
        self.hard = set()
        self.absent = set()
        self.outside = 0
        self.rejected_messages = 0
        self.rejected_tools = 0


def _int(value):
    return value if type(value) is int and value >= 0 else None


def _first_int(*values):
    for value in values:
        parsed = _int(value)
        if parsed is not None:
            return parsed
    return None


def _ms(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return int(parsed.timestamp() * 1000)


def _iso(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


def _seconds(later, earlier):
    if later is None or earlier is None:
        return None
    return round((later - earlier) / 1000, 6)


def _payload(raw):
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _match(pattern, value):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _span_key(run_id, kind, identity):
    return hashlib.sha256((run_id + ':' + kind + ':' + identity).encode()).hexdigest()[:32]


def _native_run(run):
    if not isinstance(run, dict):
        raise ReaderError('invalid_native_run')
    run_id = run.get('id')
    try:
        run_id = str(uuid.UUID(run_id)) if isinstance(run_id, str) else None
    except ValueError:
        run_id = None
    if run_id is None:
        raise ReaderError('invalid_native_run_id')
    started, completed = _ms(run.get('started_at')), _ms(run.get('completed_at'))
    if started is None:
        raise ReaderError('native_run_bounds_unavailable')
    if completed is None:
        raise ReaderError('native_run_incomplete')
    if completed < started:
        raise ReaderError('native_run_clock_inversion')
    result = run.get('result')
    session = result.get('session_id') if isinstance(result, dict) else None
    if not isinstance(session, str) or not SAFE_SESSION.fullmatch(session):
        raise ReaderError('invalid_native_session')
    work_dir = run.get('work_dir')
    if not isinstance(work_dir, str) or not work_dir:
        raise ReaderError('invalid_work_dir')
    return dict(run_id=run_id, session_id=session, started_ms=started, completed_ms=completed, work_dir=work_dir)


def _workspace_root(value):
    if not isinstance(value, (str, os.PathLike)):
        raise ReaderError('invalid_workspace_root')
    path = Path(value)
    if not path.is_absolute():
        raise ReaderError('workspace_root_not_absolute')
    return path.resolve()


def _contained_work_dir(value, root):
    if not isinstance(value, (str, os.PathLike)):
        raise ReaderError('invalid_work_dir')
    path = Path(value)
    if not path.is_absolute():
        raise ReaderError('work_dir_not_absolute')
    # resolve() follows every symlink, so containment also rejects symlink escape.
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        raise ReaderError('work_dir_outside_workspace_root')
    return resolved if resolved.is_dir() else None


def _database_file(work_dir, root, max_db_bytes):
    configured = os.environ.get('OPENCODE_DB')
    db = Path(configured) if configured else work_dir / DB_NAME
    if not db.is_absolute():
        raise ReaderError('runtime_db_path_not_absolute')
    if db.is_symlink():
        raise ReaderError('runtime_db_symlink')
    resolved = db.resolve()
    if not configured and resolved != root and root not in resolved.parents:
        raise ReaderError('runtime_db_outside_workspace_root')
    if configured and resolved != db.absolute():
        raise ReaderError('runtime_db_symlink')
    try:
        info = resolved.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ReaderError('runtime_db_not_regular')
    if info.st_size > max_db_bytes:
        raise ReaderError('runtime_db_oversized')
    return resolved


def _read_error(exc):
    return ReaderError('runtime_db_read_timeout' if 'interrupted' in str(exc).lower()
                       else 'runtime_db_read_failed')


def _session_location_reason(con, run, work_dir, session_table):
    try:
        rows = con.execute(
            'select directory from "%s" where id=? limit 2' % session_table,
            (run['session_id'],)).fetchall()
    except sqlite3.Error as exc:
        raise _read_error(exc) from exc
    if not rows:
        return 'session_absent'
    if len(rows) > 1:
        return 'ambiguous_session_mapping'
    directory = rows[0][0]
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        return 'session_location_invalid'
    try:
        session_work_dir = Path(directory).resolve()
    except (OSError, RuntimeError, ValueError):
        return 'session_location_invalid'
    if session_work_dir != work_dir:
        return 'session_location_mismatch'
    return None


def _open_read_only(path, deadline):
    uri = 'file:' + urllib.parse.quote(str(path)) + '?mode=ro'
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5.0)
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        if time.monotonic() >= deadline:
            con.close()
            raise ReaderError('runtime_db_read_timeout')
        con.execute('PRAGMA query_only=ON')
        if con.execute('PRAGMA query_only').fetchone()[0] != 1:
            con.close()
            raise ReaderError('runtime_db_not_read_only')
        opened = [row[2] for row in con.execute('PRAGMA database_list') if row[1] == 'main']
        if len(opened) != 1 or Path(opened[0]).resolve() != path:
            con.close()
            raise ReaderError('runtime_db_identity_mismatch')
    except sqlite3.Error as exc:
        if 'con' in locals():
            con.close()
        if 'interrupted' in str(exc).lower():
            raise ReaderError('runtime_db_read_timeout') from exc
        raise ReaderError('runtime_db_unreadable') from exc
    return con


def _check_schema(con):
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}
        present = [table for table in SESSION_TABLES if table in tables]
        if len(present) != 1:
            raise ReaderError('runtime_db_ambiguous_schema' if len(present) > 1
                              else 'runtime_db_wrong_schema')
        session_table = present[0]
        for table, columns in list(REQUIRED_TABLES.items()) + [
                (session_table, SESSION_TABLES[session_table])]:
            if table not in tables:
                raise ReaderError('runtime_db_wrong_schema')
            have = {row[1] for row in con.execute('PRAGMA table_info("%s")' % table)}
            if not columns <= have:
                raise ReaderError('runtime_db_wrong_schema')
    except sqlite3.Error as exc:
        raise _read_error(exc) from exc
    return session_table


def _tokens(data):
    tokens = data.get('tokens')
    if not isinstance(tokens, dict):
        return {name: None for name, _ in TOKEN_FIELDS}, False
    out = {}
    for name, path in TOKEN_FIELDS:
        value = tokens
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            out[name] = None
        elif type(value) is int and value >= 0:
            out[name] = value
        else:
            return None, True
    return out, False


def _model(data):
    model = data.get('model') if isinstance(data.get('model'), dict) else {}
    return dict(id=_match(SAFE_MODEL, model.get('id')),
                provider=_match(SAFE_PROVIDER, model.get('providerID')),
                variant=_match(SAFE_VARIANT, model.get('variant')))


def _cost(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _tool_status(value):
    return TOOL_STATUS.get(value, 'unknown') if isinstance(value, str) else 'unknown'


def _tool_category(name):
    return TOOL_CATEGORIES.get(name, 'other') if isinstance(name, str) else 'other'


class _MessageRecord:
    """Parsed message interval; payload stays local and is never exported."""

    def __init__(self, data, created, completed):
        self.data = data
        self.created = created
        self.completed = completed


def _message_record(mtype, time_created, time_updated, raw):
    data = _payload(raw)
    if data is None:
        return None, 'malformed_message'
    times = data.get('time')
    if not isinstance(times, dict):
        times = {}
    created = _first_int(times.get('created'), time_created)
    if mtype == 'assistant':
        completed = _int(times.get('completed'))
        if completed is None:
            return None, 'incomplete_message'
    else:
        completed = _first_int(times.get('completed'), time_updated)
    if created is None or completed is None or completed < created:
        return None, 'malformed_message_time'
    return _MessageRecord(data, created, completed), None


def _read_parts(con, run, message_id, scan):
    try:
        rows = con.execute(
            'select ordinal,type,time_created,time_updated,data from session_part '
            'where message_id=? and session_id=? order by ordinal,rowid limit ?',
            (message_id, run['session_id'], MAX_PARTS_PER_MESSAGE + 1)).fetchall()
    except sqlite3.Error as exc:
        raise _read_error(exc) from exc
    if len(rows) > MAX_PARTS_PER_MESSAGE:
        scan.hard.add('part_limit_exceeded')
        return
    seen_ordinals, seen_part_ids = set(), set()
    for ordinal, ptype, time_created, time_updated, raw in rows:
        data = _payload(raw)
        if data is None:
            scan.rejected_tools += 1
            scan.soft.add('malformed_tool')
            continue
        if (data.get('type') or ptype) != 'tool':
            continue
        # Provider part/call IDs are not proven globally unique, and an ordinal
        # repeats only when the native rows themselves are ambiguous.
        part_id = data.get('id') if isinstance(data.get('id'), str) and data.get('id') else None
        if ordinal in seen_ordinals or (part_id is not None and part_id in seen_part_ids):
            scan.hard.add('duplicate_tool_identity')
            continue
        seen_ordinals.add(ordinal)
        if part_id is not None:
            seen_part_ids.add(part_id)
        state = data.get('state')
        if not isinstance(state, dict):
            state = {}
        times = data.get('time')
        if not isinstance(times, dict):
            times = {}
        status = _tool_status(state.get('status'))
        created = _first_int(times.get('created'), time_created)
        ran = _int(times.get('ran'))
        completed = _first_int(times.get('completed'), time_updated if status in ('completed', 'failed') else None)
        if created is None or (ran is not None and ran < created) or (
                completed is not None and completed < (ran if ran is not None else created)):
            scan.rejected_tools += 1
            scan.soft.add('malformed_tool_time')
            continue
        if created < run['started_ms'] or created > run['completed_ms']:
            scan.hard.add('tool_outside_run_bounds')
            continue
        if completed is not None and completed > run['completed_ms']:
            scan.hard.add('tool_outside_run_bounds')
            continue
        if status == 'unknown':
            scan.soft.add('unknown_tool_status')
        if status == 'running':
            scan.soft.add('tool_still_running')
        identity = '%s:%s:%s' % (message_id, ordinal, part_id or 'none')
        scan.tools.append(dict(
            span_key=_span_key(run['run_id'], 'tool', identity),
            parent_span_key=_span_key(run['run_id'], 'llm', message_id),
            kind='tool',
            category=_tool_category(data.get('name')),
            status=status,
            time=dict(created_ms=created, ran_ms=ran, completed_ms=completed),
            wait_seconds=_seconds(ran, created),
            duration_seconds=_seconds(completed, ran)))


def _read_session(con, run):
    start, end = run['started_ms'], run['completed_ms']
    scan = _SessionScan()
    try:
        rows = con.execute(
            'select id,type,seq,time_created,time_updated,data from session_message '
            'where session_id=? order by seq,id limit ?',
            (run['session_id'], MAX_MESSAGES + 1)).fetchall()
    except sqlite3.Error as exc:
        raise _read_error(exc) from exc
    if len(rows) > MAX_MESSAGES:
        scan.hard.add('message_limit_exceeded')
        return scan
    if not rows:
        scan.absent.add('session_absent')
        return scan
    seen_ids, seen_seq = set(), set()
    for mid, mtype, seq, time_created, time_updated, raw in rows:
        if not isinstance(mid, str) or not mid:
            scan.rejected_messages += 1
            scan.soft.add('malformed_message')
            continue
        if mid in seen_ids or (type(seq) is int and seq in seen_seq):
            scan.hard.add('duplicate_message_identity')
            continue
        seen_ids.add(mid)
        if type(seq) is int:
            seen_seq.add(seq)
        record, reason = _message_record(mtype, time_created, time_updated, raw)
        if record is None:
            scan.rejected_messages += 1
            scan.soft.add(reason or 'malformed_message')
            continue
        created, completed, data = record.created, record.completed, record.data
        if completed <= start or created >= end:
            scan.outside += 1
            continue
        if created < start or completed > end:
            scan.hard.add('message_overlaps_run_boundary')
            continue
        if mtype != 'assistant':
            continue
        tokens, malformed = _tokens(data)
        if malformed or tokens is None:
            scan.rejected_messages += 1
            scan.soft.add('malformed_message_tokens')
            continue
        times = data.get('time')
        if not isinstance(times, dict):
            times = {}
        first = _int(times.get('firstToken'))
        streamed = _int(times.get('streamed'))
        if first is not None:
            if first < created or first > completed:
                scan.rejected_messages += 1
                scan.soft.add('malformed_message_time')
                continue
        if any(value is None for value in tokens.values()):
            scan.soft.add('partial_message_tokens')
        finish = data.get('finish')
        scan.messages.append(dict(
            span_key=_span_key(run['run_id'], 'llm', mid),
            kind='llm',
            model=_model(data),
            tokens=tokens,
            cost_reported=_cost(data.get('cost')),
            finish=finish if isinstance(finish, str) and SAFE_FINISH.fullmatch(finish) else None,
            time=dict(created_ms=created, first_token_ms=first,
                      completed_ms=completed, streamed_ms=streamed),
            ttft_seconds=_seconds(first, created),
            duration_seconds=_seconds(completed, created)))
        _read_parts(con, run, mid, scan)
    return scan


def _token_totals(messages):
    keys = [name for name, _ in TOKEN_FIELDS]
    sums = {key: 0 for key in keys}
    measured = {key: 0 for key in keys}
    for message in messages:
        for key in keys:
            value = message['tokens'][key]
            if value is not None:
                sums[key] += value
                measured[key] += 1
    missing = {key: len(messages) - measured[key] for key in keys}
    return ({key: (sums[key] if measured[key] else None) for key in keys}, measured, missing)


def _latency(values):
    """Measured count and sum; no measurement is unknown, a measured zero is 0."""
    measured = [value for value in values if value is not None]
    return len(measured), (round(sum(measured), 6) if measured else None)


def _model_segments(messages):
    groups = {}
    for message in messages:
        model = message['model']
        groups.setdefault((model.get('id') or '', model.get('provider') or '',
                           model.get('variant') or ''), []).append(message)
    segments = []
    for key in sorted(groups):
        entries = groups[key]
        tokens, measured, missing = _token_totals(entries)
        ttft_count, ttft_sum = _latency([entry['ttft_seconds'] for entry in entries])
        duration_count, duration_sum = _latency([entry['duration_seconds'] for entry in entries])
        segments.append(dict(
            model=dict(id=key[0] or None, provider=key[1] or None, variant=key[2] or None),
            message_count=len(entries), tokens=tokens, token_measured=measured,
            token_missing=missing, ttft_measured=ttft_count, ttft_seconds_sum=ttft_sum,
            duration_measured=duration_count, duration_seconds_sum=duration_sum))
    return segments


def _tool_segment(tools):
    duration_count, duration_sum = _latency([tool['duration_seconds'] for tool in tools])
    wait_count, wait_sum = _latency([tool['wait_seconds'] for tool in tools])
    return dict(
        count=len(tools),
        status_counts={status: sum(1 for tool in tools if tool['status'] == status)
                       for status in sorted({tool['status'] for tool in tools})},
        duration_measured=duration_count, duration_seconds_sum=duration_sum,
        duration_missing=len(tools) - duration_count,
        wait_measured=wait_count, wait_seconds_sum=wait_sum,
        wait_missing=len(tools) - wait_count)


def _aggregates(messages, tools, rejected_messages, rejected_tools):
    tokens, measured, missing = _token_totals(messages)
    costs = [message['cost_reported'] for message in messages if message['cost_reported'] is not None]
    ttft_count, ttft_sum = _latency([message['ttft_seconds'] for message in messages])
    duration_count, duration_sum = _latency([message['duration_seconds'] for message in messages])
    tool_summary = _tool_segment(tools)
    categories = sorted({tool['category'] for tool in tools})
    statuses = sorted({tool['status'] for tool in tools})
    return dict(
        message_count=len(messages),
        tool_count=len(tools),
        rejected_message_count=rejected_messages,
        rejected_tool_count=rejected_tools,
        tokens=tokens,
        token_measured=measured,
        token_missing=missing,
        tokens_complete=(all(value == 0 for value in missing.values()) if messages else None),
        cost_reported_sum=sum(costs) if costs else None,
        cost_measured=len(costs),
        ttft_measured=ttft_count,
        ttft_seconds_sum=ttft_sum,
        duration_measured=duration_count,
        duration_seconds_sum=duration_sum,
        by_model=_model_segments(messages),
        tool_status_counts=tool_summary['status_counts'],
        tool_duration_seconds_sum=tool_summary['duration_seconds_sum'],
        tool_duration_measured=tool_summary['duration_measured'],
        tool_duration_missing=tool_summary['duration_missing'],
        tool_wait_seconds_sum=tool_summary['wait_seconds_sum'],
        tool_wait_measured=tool_summary['wait_measured'],
        tool_wait_missing=tool_summary['wait_missing'],
        by_tool_category={category: _tool_segment([tool for tool in tools if tool['category'] == category])
                          for category in categories},
        by_tool_status={status: _tool_segment([tool for tool in tools if tool['status'] == status])
                        for status in statuses})


def compare_native_usage(aggregates, native_usage):
    """Compare local counters with native Multica usage where semantics permit."""
    if not isinstance(native_usage, list) or not native_usage:
        return dict(state='unavailable', reason='no_native_usage')
    native = {name: 0 for name, _ in NATIVE_TOKEN_FIELDS}
    for entry in native_usage:
        if not isinstance(entry, dict):
            return dict(state='partial', reason='invalid_native_entry')
        for name, field in NATIVE_TOKEN_FIELDS:
            value = entry.get(field)
            if type(value) is not int or value < 0:
                return dict(state='partial', reason='incomplete_native_usage')
            native[name] += value
    local = {name: aggregates['tokens'][name] for name, _ in NATIVE_TOKEN_FIELDS}
    if any(value is None for value in local.values()):
        return dict(state='partial', reason='local_usage_incomplete', native_sum=native)
    deltas = {name: local[name] - native[name] for name, _ in NATIVE_TOKEN_FIELDS}
    return dict(state='match' if not any(deltas.values()) else 'mismatch',
                native_sum=native, local_sum=local, deltas=deltas,
                reasoning='no_native_counterpart')


def _conclude(result, state, reasons):
    result['state'] = state
    result['reasons'] = sorted(set(reasons))
    return result


def read_run(native_run, workspace_root, *, native_usage=None, max_db_bytes=MAX_DB_BYTES):
    """Return allowlisted, bounded telemetry for one completed native run."""
    if type(max_db_bytes) is not int or max_db_bytes < 1:
        raise ReaderError('invalid_db_limit')
    run = _native_run(native_run)
    result: dict = dict(
        reader_schema_version=READER_SCHEMA_VERSION,
        state='unavailable',
        reasons=[],
        content_exported=False,
        run=dict(run_id=run['run_id'], session_id=run['session_id'],
                 started_at=_iso(run['started_ms']), completed_at=_iso(run['completed_ms'])),
        session=dict(reuse_observed=False, out_of_bounds_messages=0),
        messages=[],
        tools=[],
        aggregates=_aggregates([], [], 0, 0),
        native_usage=dict(state='unavailable', reason='not_evaluated'))
    root = _workspace_root(workspace_root)
    work_dir = _contained_work_dir(run['work_dir'], root)
    if work_dir is None:
        return _conclude(result, 'unavailable', ['work_dir_missing'])
    run['work_dir'] = str(work_dir)
    db = _database_file(work_dir, root, max_db_bytes)
    if db is None:
        return _conclude(result, 'unavailable', ['runtime_db_missing'])
    con = _open_read_only(db, time.monotonic() + MAX_READ_SECONDS)
    try:
        session_table = _check_schema(con)
        location_reason = _session_location_reason(con, run, work_dir, session_table)
        if location_reason:
            state = 'ambiguous' if location_reason == 'ambiguous_session_mapping' else 'unavailable'
            return _conclude(result, state, [location_reason])
        scan = _read_session(con, run)
    finally:
        con.close()
    result['session'] = dict(reuse_observed=scan.outside > 0,
                             out_of_bounds_messages=scan.outside)
    result['messages'] = scan.messages
    result['tools'] = scan.tools
    if scan.hard:
        result['messages'], result['tools'] = [], []
        result['aggregates'] = _aggregates([], [], scan.rejected_messages, scan.rejected_tools)
        result['native_usage'] = compare_native_usage(
            result['aggregates'], native_usage if native_usage is not None else native_run.get('usage'))
        return _conclude(result, 'ambiguous', scan.hard | scan.soft)
    result['aggregates'] = _aggregates(result['messages'], result['tools'],
                                       scan.rejected_messages, scan.rejected_tools)
    result['native_usage'] = compare_native_usage(
        result['aggregates'], native_usage if native_usage is not None else native_run.get('usage'))
    if scan.soft:
        return _conclude(result, 'partial', scan.soft)
    if not result['messages'] and not result['tools']:
        reasons = scan.absent or ({'no_messages_in_run_bounds'} if scan.outside else {'no_assistant_messages'})
        return _conclude(result, 'unavailable', reasons)
    return _conclude(result, 'verified', [])
