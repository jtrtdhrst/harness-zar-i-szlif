#!/usr/bin/env python3
"""Regressions for the independent read-only OpenCode telemetry reader.

Disposable SQLite fixtures only; no production database, Multica daemon or
external service is touched.  Fixtures deliberately contain secret-looking
message/tool content to prove it never leaves the reader.
"""
import datetime
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import opencode_reader as reader

RUN_ID = '01a29ebc-e851-7d56-81fb-4557ae970648'
SESSION = 'ses_abc123def456'
START_MS = 1766424820000
END_MS = START_MS + 360000
SECRET = 'SUPER_SECRET_PROMPT_AND_TOOL_OUTPUT'


def iso(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


START, END = iso(START_MS), iso(END_MS)


def tokens(input=10, output=5, reasoning=2, cache_read=3, cache_write=1):
    return {'input': input, 'output': output, 'reasoning': reasoning,
            'cache': {'read': cache_read, 'write': cache_write}}


def message(mid, seq, created, completed, *, mtype='assistant', usage=None, first=None,
            streamed=None, cost=0.25, model=None, session=SESSION, extra=None):
    data = {'time': {'created': created, 'completed': completed},
            'model': model or {'id': 'subq-savant-1.4-free', 'providerID': 'opencode-go', 'variant': 'free'},
            'cost': cost, 'finish': 'stop'}
    if usage is not None:
        data['tokens'] = usage
    if first is not None:
        data['time']['firstToken'] = first
    if streamed is not None:
        data['time']['streamed'] = streamed
    if extra:
        data.update(extra)
    return (mid, session, mtype, seq, created, completed, json.dumps(data))


def tool(message_id, ordinal, created, ran, completed, *, status='completed', name='bash',
         session=SESSION, part_id=None, call_id='call_1', extra=None):
    data = {'type': 'tool', 'id': part_id or 'prt_%s' % ordinal, 'name': name,
            'state': {'status': status,
                      'input': {'command': SECRET, 'workdir': '/private/path'},
                      'content': [{'text': SECRET}],
                      'metadata': {'status': status, 'truncated': False, 'exit': 0}},
            'time': {'created': created, 'ran': ran, 'completed': completed}}
    if extra:
        data.update(extra)
    return (message_id, session, ordinal, 'tool', call_id, created, completed, json.dumps(data))


def write_db(path, messages=(), parts=(), *, directory=None, sessions=None,
             schema='session', version='2.5.1'):
    con = sqlite3.connect(path)
    if schema == 'session_v2':
        con.execute('CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT NOT NULL, '
                    'version TEXT NOT NULL)')
        session_rows = [(SESSION, str(directory or path.parent), version)] if sessions is None else sessions
        con.executemany('insert into session_v2 values (?,?,?)', session_rows)
    else:
        con.execute('CREATE TABLE session (id TEXT, directory TEXT)')
        session_rows = [(SESSION, str(directory or path.parent))] if sessions is None else sessions
        con.executemany('insert into session values (?,?)', session_rows)
    con.execute('CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, '
                'time_created INTEGER, time_updated INTEGER, data TEXT)')
    con.execute('CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, '
                'call_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)')
    con.executemany('insert into session_message values (?,?,?,?,?,?,?)', messages)
    con.executemany('insert into session_part values (?,?,?,?,?,?,?,?)', parts)
    con.commit()
    con.close()


def run_record(**overrides):
    run = {'id': RUN_ID, 'started_at': START, 'completed_at': END,
           'work_dir': str(overrides.pop('work_dir', '')), 'result': {'session_id': SESSION}}
    run.update(overrides)
    return run


FORBIDDEN_KEYS = {'content', 'command', 'workdir', 'arguments', 'text', 'title', 'path', 'prompt', 'data'}


class ReaderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='opencode-reader-')
        self.addCleanup(tmp.cleanup)
        env = patch.dict('os.environ', {'OPENCODE_DB': ''})
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name) / 'workspace'
        self.work = self.root / 'task' / 'workdir'
        self.work.mkdir(parents=True)
        self.db = self.work / '.opencode-runtime.db'

    def native(self, **overrides):
        return run_record(work_dir=str(self.work), **overrides)

    def read(self, **overrides):
        return reader.read_run(self.native(**overrides), self.root)

    # --- verified segmentation -------------------------------------------------
    def test_verified_run_segments_message_and_tool(self):
        created, completed = START_MS + 1000, START_MS + 5000
        write_db(self.db,
                 [message('msg_1', 1, created, completed, usage=tokens(), first=created + 500, streamed=4000)],
                 [tool('msg_1', 0, created + 100, created + 600, completed)])
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['session'], {'reuse_observed': False, 'out_of_bounds_messages': 0})
        self.assertEqual(len(result['messages']), 1)
        span = result['messages'][0]
        self.assertEqual(span['model'], {'id': 'subq-savant-1.4-free', 'provider': 'opencode-go', 'variant': 'free'})
        self.assertEqual(span['tokens'], {'input': 10, 'output': 5, 'reasoning': 2,
                                          'cache_read': 3, 'cache_write': 1})
        self.assertEqual(span['ttft_seconds'], 0.5)
        self.assertEqual(span['duration_seconds'], 4.0)
        self.assertEqual(span['time']['streamed_ms'], 4000)
        tool_span = result['tools'][0]
        self.assertEqual(tool_span['category'], 'shell')
        self.assertEqual(tool_span['status'], 'completed')
        self.assertEqual(tool_span['parent_span_key'], span['span_key'])
        self.assertEqual(tool_span['wait_seconds'], 0.5)
        self.assertEqual(tool_span['duration_seconds'], 3.4)
        aggregate = result['aggregates']
        self.assertEqual(aggregate['message_count'], 1)
        self.assertEqual(aggregate['token_missing'], {key: 0 for key in ('input', 'output', 'reasoning', 'cache_read', 'cache_write')})
        self.assertTrue(aggregate['tokens_complete'])
        self.assertEqual(aggregate['cost_reported_sum'], 0.25)
        self.assertEqual(aggregate['tool_status_counts'], {'completed': 1})

    def test_zero_is_measured_and_missing_is_unknown(self):
        write_db(self.db, [
            message('msg_zero', 1, START_MS + 1000, START_MS + 2000, usage=tokens(0, 0, 0, 0, 0)),
            message('msg_partial', 2, START_MS + 3000, START_MS + 4000, usage={'input': 7}),
        ])
        result = self.read()
        self.assertEqual(result['state'], 'partial')
        self.assertIn('partial_message_tokens', result['reasons'])
        self.assertEqual(result['messages'][0]['tokens'], {'input': 0, 'output': 0, 'reasoning': 0,
                                                           'cache_read': 0, 'cache_write': 0})
        self.assertEqual(result['messages'][1]['tokens'], {'input': 7, 'output': None, 'reasoning': None,
                                                           'cache_read': None, 'cache_write': None})
        aggregate = result['aggregates']
        self.assertEqual(aggregate['tokens']['input'], 7)
        self.assertEqual(aggregate['tokens']['output'], 0)
        self.assertEqual(aggregate['token_measured']['input'], 2)
        self.assertEqual(aggregate['token_missing']['output'], 1)
        self.assertFalse(aggregate['tokens_complete'])

    # --- run bounds and session reuse -----------------------------------------
    def test_reused_session_messages_are_bounded_not_attributed(self):
        write_db(self.db, [
            message('msg_old', 1, START_MS - 10000, START_MS - 5000, usage=tokens()),
            message('msg_run', 2, START_MS + 1000, START_MS + 2000, usage=tokens()),
            message('msg_next', 3, END_MS + 1000, END_MS + 2000, usage=tokens()),
        ])
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['session'], {'reuse_observed': True, 'out_of_bounds_messages': 2})
        self.assertEqual([m['span_key'] for m in result['messages']], [reader._span_key(RUN_ID, 'llm', 'msg_run')])

    def test_overlapping_run_boundary_is_ambiguous(self):
        write_db(self.db, [message('msg_overlap', 1, START_MS - 1000, START_MS + 2000, usage=tokens())])
        result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('message_overlaps_run_boundary', result['reasons'])
        self.assertEqual(result['messages'], [])
        self.assertEqual(result['tools'], [])

    def test_tool_outside_run_bounds_is_ambiguous(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 3000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1500, START_MS + 2000, END_MS + 1000)])
        result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('tool_outside_run_bounds', result['reasons'])
        self.assertEqual(result['tools'], [])

    def test_duplicate_message_identity_is_ambiguous(self):
        write_db(self.db, [
            message('msg_dup', 1, START_MS + 1000, START_MS + 2000, usage=tokens()),
            message('msg_dup', 2, START_MS + 3000, START_MS + 4000, usage=tokens()),
        ])
        result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('duplicate_message_identity', result['reasons'])

    def test_shared_provider_call_id_across_messages_keeps_distinct_span_keys(self):
        # Provider call/part IDs are not proven globally unique: tool span
        # identity must include the native message identity.
        write_db(self.db,
                 [message('msg_a', 1, START_MS + 1000, START_MS + 3000, usage=tokens()),
                  message('msg_b', 2, START_MS + 4000, START_MS + 6000, usage=tokens())],
                 [tool('msg_a', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300,
                       part_id='call_shared', call_id='call_shared'),
                  tool('msg_b', 0, START_MS + 4100, START_MS + 4200, START_MS + 4300,
                       part_id='call_shared', call_id='call_shared')])
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(len(result['tools']), 2)
        self.assertEqual(len({span['span_key'] for span in result['tools']}), 2)
        self.assertEqual(len({span['parent_span_key'] for span in result['tools']}), 2)

    def test_within_message_duplicate_tool_identity_is_ambiguous(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 5000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300, part_id='prt_dup'),
                  tool('msg_1', 0, START_MS + 1500, START_MS + 1600, START_MS + 1700, part_id='prt_dup')])
        result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('duplicate_tool_identity', result['reasons'])
        self.assertEqual(result['tools'], [])

    def test_within_message_repeated_part_id_is_ambiguous(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 5000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300, part_id='prt_dup'),
                  tool('msg_1', 1, START_MS + 1500, START_MS + 1600, START_MS + 1700, part_id='prt_dup')])
        result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('duplicate_tool_identity', result['reasons'])

    def test_message_limit_is_fail_closed(self):
        write_db(self.db, [message('msg_%d' % i, i, START_MS + i * 1000, START_MS + i * 1000 + 500,
                                   usage=tokens()) for i in range(3)])
        with patch.object(reader, 'MAX_MESSAGES', 2):
            result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertIn('message_limit_exceeded', result['reasons'])
        self.assertEqual(result['messages'], [])

    # --- workspace and database safety ---------------------------------------
    def test_wrong_workspace_rejected(self):
        outside = Path(tempfile.mkdtemp(prefix='outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        (outside / 'workdir').mkdir()
        with self.assertRaisesRegex(reader.ReaderError, 'work_dir_outside_workspace_root'):
            reader.read_run(run_record(work_dir=str(outside / 'workdir')), self.root)

    def test_symlink_escape_rejected(self):
        outside = Path(tempfile.mkdtemp(prefix='outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        write_db(outside / '.opencode-runtime.db')
        link = self.root / 'escaped'
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(reader.ReaderError, 'work_dir_outside_workspace_root'):
            reader.read_run(run_record(work_dir=str(link)), self.root)

    def test_database_symlink_rejected(self):
        outside = Path(tempfile.mkdtemp(prefix='outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        write_db(outside / 'other.db')
        self.db.symlink_to(outside / 'other.db')
        with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_symlink'):
            self.read()

    def test_missing_work_dir_is_explicit(self):
        self.work.rmdir()
        result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['work_dir_missing'])

    def test_missing_database_is_explicit(self):
        result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['runtime_db_missing'])

    def test_oversized_database_rejected(self):
        self.db.write_bytes(b'x' * 2048)
        with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_oversized'):
            reader.read_run(self.native(), self.root, max_db_bytes=1024)

    def test_wrong_database_schema_rejected(self):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE kv (key TEXT, value TEXT)')
        con.commit()
        con.close()
        with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_wrong_schema'):
            self.read()

    def test_read_only_access_does_not_modify_database(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000, usage=tokens())])
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.read()
        after = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    # --- malformed or incomplete records -------------------------------------
    def test_malformed_tokens_are_rejected(self):
        write_db(self.db, [message('msg_bad', 1, START_MS + 1000, START_MS + 2000,
                                   usage={'input': -1, 'output': 2})])
        result = self.read()
        self.assertEqual(result['state'], 'partial')
        self.assertIn('malformed_message_tokens', result['reasons'])
        self.assertEqual(result['messages'], [])
        self.assertEqual(result['aggregates']['rejected_message_count'], 1)

    def test_malformed_time_is_rejected(self):
        write_db(self.db, [message('msg_bad', 1, START_MS + 2000, START_MS + 1000, usage=tokens())])
        result = self.read()
        self.assertEqual(result['state'], 'partial')
        self.assertIn('malformed_message_time', result['reasons'])
        self.assertEqual(result['messages'], [])

    def test_tool_failure_status_is_not_success(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 5000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1500, START_MS + 2000, START_MS + 3000, status='error')])
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['tools'][0]['status'], 'failed')
        self.assertEqual(result['aggregates']['tool_status_counts'], {'failed': 1})

    def test_identical_totals_with_distinct_mixtures_remain_distinct(self):
        write_db(self.db, [message('msg_a', 1, START_MS + 1000, START_MS + 3000, usage=tokens(),
                                   first=START_MS + 1500,
                                   model={'id': 'model-a', 'providerID': 'opencode-go', 'variant': 'free'})],
                 [tool('msg_a', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300, name='bash')])
        first = self.read()
        self.db.unlink()
        write_db(self.db, [message('msg_b', 1, START_MS + 1000, START_MS + 3000, usage=tokens(),
                                   first=START_MS + 2500,
                                   model={'id': 'model-b', 'providerID': 'opencode-go', 'variant': 'free'})],
                 [tool('msg_b', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300, name='read')])
        second = self.read()
        self.assertEqual(first['aggregates']['tokens'], second['aggregates']['tokens'])
        self.assertEqual(first['aggregates']['message_count'], second['aggregates']['message_count'])
        self.assertNotEqual(first['aggregates']['by_model'], second['aggregates']['by_model'])
        self.assertEqual(first['aggregates']['by_model'][0]['model']['id'], 'model-a')
        self.assertNotEqual(first['aggregates']['ttft_seconds_sum'],
                            second['aggregates']['ttft_seconds_sum'])
        self.assertEqual(sorted(first['aggregates']['by_tool_category']), ['shell'])
        self.assertEqual(sorted(second['aggregates']['by_tool_category']), ['retrieval'])

    def test_zero_latency_is_distinct_from_missing(self):
        write_db(self.db, [
            message('msg_zero', 1, START_MS + 1000, START_MS + 2000, usage=tokens(), first=START_MS + 1000),
            message('msg_missing', 2, START_MS + 3000, START_MS + 4000, usage={'input': 5}),
        ])
        result = self.read()
        aggregate = result['aggregates']
        self.assertEqual(aggregate['ttft_measured'], 1)
        self.assertEqual(aggregate['ttft_seconds_sum'], 0.0)
        self.assertEqual(result['messages'][0]['ttft_seconds'], 0.0)
        self.assertIsNone(result['messages'][1]['ttft_seconds'])
        model = aggregate['by_model'][0]
        self.assertEqual(model['message_count'], 2)
        self.assertEqual(model['token_missing']['output'], 1)

    def test_tool_segments_split_by_category_and_status(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 9000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1100, START_MS + 1200, START_MS + 1300, name='bash'),
                  tool('msg_1', 1, START_MS + 2100, START_MS + 2200, START_MS + 2300, name='read'),
                  tool('msg_1', 2, START_MS + 3100, START_MS + 3200, START_MS + 3300, name='read',
                       status='error', part_id='prt_err')])
        result = self.read()
        categories = result['aggregates']['by_tool_category']
        self.assertEqual(categories['shell']['count'], 1)
        self.assertEqual(categories['retrieval']['count'], 2)
        self.assertEqual(categories['retrieval']['status_counts'], {'completed': 1, 'failed': 1})
        statuses = result['aggregates']['by_tool_status']
        self.assertEqual(statuses['failed']['count'], 1)
        self.assertEqual(statuses['completed']['duration_measured'], 2)

    def test_session_absent_is_explicit(self):
        write_db(self.db, [message('msg_other', 1, START_MS + 1000, START_MS + 2000,
                                   usage=tokens(), session='ses_other123456')])
        result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['session_absent'])

    def test_global_database_matches_exact_session_and_work_dir(self):
        global_db = self.root / 'opencode.db'
        other_session = 'ses_other123456'
        write_db(global_db, [
            message('msg_target', 1, START_MS + 1000, START_MS + 2000, usage=tokens()),
            message('msg_other', 2, START_MS + 1000, START_MS + 2000, usage=tokens(),
                    session=other_session),
        ], directory=self.work,
           sessions=[(SESSION, str(self.work)), (other_session, str(self.root / 'other'))])
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            first, second = self.read(), self.read()
        self.assertEqual(first['state'], 'verified')
        self.assertEqual(first, second)
        self.assertEqual(first['aggregates']['message_count'], 1)
        self.assertEqual(first['messages'][0]['tokens']['input'], 10)
        serialized = json.dumps(first, sort_keys=True)
        self.assertNotIn(str(global_db), serialized)
        self.assertNotIn(str(self.work), serialized)
        self.assertNotIn(SECRET, serialized)

    def test_global_database_rejects_foreign_session_location(self):
        global_db = self.root / 'opencode.db'
        write_db(global_db, [message('msg_foreign', 1, START_MS + 1000, START_MS + 2000,
                                     usage=tokens())],
                 directory=self.root / 'other')
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['session_location_mismatch'])
        self.assertEqual(result['messages'], [])
        self.assertEqual(result['aggregates']['message_count'], 0)

    def test_global_database_rejects_unresolvable_session_location(self):
        global_db = self.root / 'opencode.db'
        write_db(global_db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000,
                                     usage=tokens())],
                 sessions=[(SESSION, '/\0')])
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['session_location_invalid'])
        self.assertEqual(result['messages'], [])

    def test_global_database_missing_session_mapping_is_explicit(self):
        global_db = self.root / 'opencode.db'
        write_db(global_db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000,
                                     usage=tokens())], sessions=[])
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['session_absent'])
        self.assertEqual(result['messages'], [])

    def test_global_database_ambiguous_session_mapping_fails_closed(self):
        global_db = self.root / 'opencode.db'
        write_db(global_db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000,
                                     usage=tokens())],
                 sessions=[(SESSION, str(self.work)), (SESSION, str(self.work))])
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            result = self.read()
        self.assertEqual(result['state'], 'ambiguous')
        self.assertEqual(result['reasons'], ['ambiguous_session_mapping'])
        self.assertEqual(result['messages'], [])
        self.assertEqual(result['aggregates']['message_count'], 0)

    def test_no_assistant_messages_is_explicit(self):
        write_db(self.db, [message('msg_user', 1, START_MS + 1000, START_MS + 2000, mtype='user')])
        result = self.read()
        self.assertEqual(result['state'], 'unavailable')
        self.assertEqual(result['reasons'], ['no_assistant_messages'])

    # --- native usage comparison ---------------------------------------------
    def test_native_usage_comparison_states(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000, usage=tokens())])
        entry = {'input_tokens': 10, 'output_tokens': 5, 'cache_read_tokens': 3, 'cache_write_tokens': 1}
        self.assertEqual(self.read(usage=[entry])['native_usage']['state'], 'match')
        mismatch = self.read(usage=[dict(entry, output_tokens=6)])['native_usage']
        self.assertEqual(mismatch['state'], 'mismatch')
        self.assertEqual(mismatch['deltas']['output'], -1)
        self.assertEqual(self.read(usage=[{'input_tokens': 10}])['native_usage']['state'], 'partial')
        self.assertEqual(self.read()['native_usage']['state'], 'unavailable')

    # --- idempotency and privacy ---------------------------------------------
    def test_repeat_export_is_idempotent(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000, usage=tokens())],
                 [tool('msg_1', 0, START_MS + 1200, START_MS + 1400, START_MS + 1600)])
        first, second = self.read(), self.read()
        self.assertEqual(first, second)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(first['messages'][0]['span_key'], second['messages'][0]['span_key'])

    def test_privacy_excludes_content_arguments_results_and_paths(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 5000, usage=tokens(),
                                   extra={'content': [{'type': 'text', 'text': SECRET}]})],
                 [tool('msg_1', 0, START_MS + 1500, START_MS + 2000, START_MS + 3000)])
        serialized = json.dumps(self.read(), sort_keys=True)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn(str(self.work), serialized)
        self.assertNotIn('bash', serialized)

        def walk(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    self.assertNotIn(key, FORBIDDEN_KEYS)
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(json.loads(serialized))

    # --- installed session_v2 schema and large global DB -----------------------
    def test_session_v2_version_2_5_1_payload_shape(self):
        created, completed = START_MS + 1000, START_MS + 5000
        write_db(self.db, [
            message('msg_1', 1, created, completed, usage=tokens(),
                    first=created + 500, streamed=4000,
                    extra={'agent': 'build', 'rawFinish': 'stop',
                           'content': [{'type': 'text', 'text': SECRET}]})],
            [tool('msg_1', 0, created + 100, created + 600, completed,
                  extra={'executed': True})],
            schema='session_v2', version='2.5.1')
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['messages'][0]['tokens']['input'], 10)
        self.assertEqual(result['tools'][0]['category'], 'shell')
        serialized = json.dumps(result, sort_keys=True)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn('"build"', serialized)
        self.assertNotIn(str(self.work), serialized)

    def test_session_v2_version_2_2_5_message_shape_without_tokens(self):
        created, completed = START_MS + 1000, START_MS + 4000
        # 2.2.5 error assistant records omit tokens/cost/firstToken.
        write_db(self.db, [
            message('msg_err', 1, created, completed, usage=None, cost=None,
                    extra={'agent': 'build', 'error': SECRET, 'finish': 'error',
                           'content': [{'type': 'text', 'text': SECRET}]})],
            schema='session_v2', version='2.2.5')
        result = self.read()
        self.assertEqual(result['state'], 'partial')
        self.assertIn('partial_message_tokens', result['reasons'])
        self.assertEqual(result['aggregates']['message_count'], 1)
        self.assertIsNone(result['messages'][0]['tokens']['input'])
        self.assertNotIn(SECRET, json.dumps(result, sort_keys=True))

    def test_session_v2_rejects_both_session_tables_as_ambiguous(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000, usage=tokens())],
                 schema='session_v2')
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE session (id TEXT, directory TEXT)')
        con.commit()
        con.close()
        with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_ambiguous_schema'):
            self.read()

    def test_session_v2_requires_verified_columns(self):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE session_v2 (id TEXT PRIMARY KEY, version TEXT)')
        con.execute('CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, '
                    'time_created INTEGER, time_updated INTEGER, data TEXT)')
        con.execute('CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, '
                    'time_created INTEGER, time_updated INTEGER, data TEXT)')
        con.commit()
        con.close()
        with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_wrong_schema'):
            self.read()

    def test_synthetic_database_above_512_mib_is_readable_by_default(self):
        write_db(self.db, [message('msg_1', 1, START_MS + 1000, START_MS + 2000, usage=tokens())],
                 schema='session_v2')
        os.truncate(self.db, 600 * 1024 * 1024)
        result = self.read()
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['aggregates']['tokens']['input'], 10)

    def test_concurrent_wal_reader_uses_committed_snapshot(self):
        write_db(self.db, [message('msg_committed', 1, START_MS + 1000, START_MS + 2000,
                                   usage=tokens())], schema='session_v2')
        con = sqlite3.connect(self.db)
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('BEGIN IMMEDIATE')
        created, completed = START_MS + 3000, START_MS + 4000
        con.execute('insert into session_message values (?,?,?,?,?,?,?)',
                    ('msg_uncommitted', SESSION, 'assistant', 2, created, completed,
                     json.dumps({'time': {'created': created, 'completed': completed},
                                 'tokens': tokens(), 'cost': 0.25, 'finish': 'stop',
                                 'model': {'id': 'm', 'providerID': 'p', 'variant': 'v'}})))
        try:
            result = self.read()
            self.assertEqual(result['state'], 'verified')
            self.assertEqual([m['span_key'] for m in result['messages']],
                             [reader._span_key(RUN_ID, 'llm', 'msg_committed')])
        finally:
            con.rollback()
            con.close()

    def test_read_timeout_fails_closed(self):
        write_db(self.db, [message('msg_%d' % i, i, START_MS + 1000, START_MS + 1500,
                                   usage=tokens()) for i in range(50)], schema='session_v2')
        with patch.object(reader, 'MAX_READ_SECONDS', 0.0):
            with self.assertRaisesRegex(reader.ReaderError, 'runtime_db_read_timeout'):
                self.read()

    # --- native run identity -------------------------------------------------
    def test_invalid_native_run_inputs_rejected(self):
        cases = [
            (dict(completed_at=None), 'native_run_incomplete'),
            (dict(started_at='2026-12-22T17:33:40'), 'native_run_bounds_unavailable'),
            (dict(result={'session_id': 'thread-1'}), 'invalid_native_session'),
            (dict(id='not-a-uuid'), 'invalid_native_run_id'),
        ]
        for overrides, reason in cases:
            with self.assertRaisesRegex(reader.ReaderError, reason):
                reader.read_run(run_record(work_dir=str(self.work), **overrides), self.root)


if __name__ == '__main__':
    unittest.main()
