#!/usr/bin/env python3
"""Regressions for OpenCode reader wiring and bounded native handoff evidence.

Disposable SQLite/native fixtures only; no production database or Opik service
is touched.  Secret-looking content proves it never reaches exported metadata.
"""
import datetime
import json
import sqlite3
from contextlib import redirect_stdout
from io import StringIO
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import export

WORKSPACE_ID = '28378cc8-2c3a-4f8e-af1c-63e308407b17'
PROJECT_ID = '0911683e-d00e-4802-b807-e4ccea2a439d'
OPIK_ID = '01a1c0be-8b89-7135-9f01-bfb16d3334d8'
ISSUE_ID = '01a20e40-20ac-7818-af55-dafd9af4cc83'
RUN_ID = '01a22854-afd7-7e53-8387-097357b246df'
AGENT_ID = 'c1c8b457-e602-4eda-8ac7-67b994348878'
SESSION = 'ses_abc123def456'
EVENT_ID = '01a29ea8-b642-768a-831c-ff6bced5defb'
SECRET = 'SUPER_SECRET_PROMPT_AND_TOOL_OUTPUT'
START, END = '2026-11-29T17:22:49Z', '2026-11-29T17:24:50Z'
START_MS = int(datetime.datetime.fromisoformat(START.replace('Z', '+00:00')).timestamp() * 1000)


def tokens(input=10, output=5, reasoning=2, cache_read=3, cache_write=1):
    return {'input': input, 'output': output, 'reasoning': reasoning,
            'cache': {'read': cache_read, 'write': cache_write}}


def write_runtime_db(path, session=SESSION, created=START_MS + 1000, completed=START_MS + 5000,
                     directory=None, schema='session'):
    con = sqlite3.connect(path)
    if schema == 'session_v2':
        con.execute('CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT NOT NULL, '
                    'version TEXT NOT NULL)')
        con.execute('insert into session_v2 values (?,?,?)', (session, str(directory or path.parent), '2.5.1'))
    else:
        con.execute('CREATE TABLE session (id TEXT, directory TEXT)')
        con.execute('insert into session values (?,?)', (session, str(directory or path.parent)))
    con.execute('CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, '
                'time_created INTEGER, time_updated INTEGER, data TEXT)')
    con.execute('CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, '
                'call_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)')
    message = {'time': {'created': created, 'completed': completed, 'firstToken': created + 500},
               'model': {'id': 'subq-savant-1.4-free', 'providerID': 'opencode-go', 'variant': 'free'},
               'cost': 0.25, 'finish': 'stop', 'tokens': tokens(),
               'content': [{'type': 'text', 'text': SECRET}]}
    con.execute('insert into session_message values (?,?,?,?,?,?,?)',
                ('msg_1', session, 'assistant', 1, created, completed, json.dumps(message)))
    part = {'type': 'tool', 'id': 'prt_1', 'name': 'bash',
            'state': {'status': 'completed', 'input': {'command': SECRET}, 'content': [{'text': SECRET}]},
            'time': {'created': created + 100, 'ran': created + 200, 'completed': created + 300}}
    con.execute('insert into session_part values (?,?,?,?,?,?,?,?)',
                ('msg_1', session, 0, 'tool', 'call_1', created + 100, created + 300, json.dumps(part)))
    con.commit()
    con.close()


def native_run(**overrides):
    run = {'id': RUN_ID, 'agent_id': AGENT_ID, 'issue_id': ISSUE_ID, 'workspace_id': WORKSPACE_ID,
           'runtime_id': None, 'status': 'completed', 'started_at': START, 'completed_at': END,
           'usage': [], 'result': {'session_id': SESSION}}
    run.update(overrides)
    return run


def handoff_event(**overrides):
    event = {'id': EVENT_ID, 'action': 'status_changed', 'actor_type': 'agent', 'actor_id': AGENT_ID,
             'created_at': '2026-11-29T17:24:00Z',
             'details': {'from': 'in_progress', 'to': 'in_review', 'handoff_run': 'true',
                         'handoff_to_id': AGENT_ID, 'handoff_to_type': 'agent',
                         'handoff_workflow': 'Harness — Implement → Release → Live QA',
                         'handoff_note': SECRET}}
    event.update(overrides)
    return event


class TempWorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='opencode-export-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'workspace'
        self.root.mkdir()
        self.work = self.root / 'task' / 'workdir'
        self.work.mkdir(parents=True)
        self.db = self.work / '.opencode-runtime.db'

    def run_record(self, **overrides):
        return native_run(work_dir=str(self.work), **overrides)


class OpencodeEvidenceTest(TempWorkspaceTest):
    def test_non_opencode_run_has_no_reader_metadata(self):
        run = native_run(work_dir=str(self.work), result={'session_id': 'local-' + 'a' * 64})
        self.assertEqual(export.opencode_evidence(run, self.root), {})

    def test_missing_database_is_explicit_and_private(self):
        meta = export.opencode_evidence(self.run_record(), self.root)
        self.assertEqual(meta['opencode_reader_state'], 'unavailable')
        self.assertEqual(meta['opencode_reader_reasons'], ['runtime_db_missing'])
        self.assertNotIn(str(self.work), json.dumps(meta))

    def test_outside_workspace_is_rejected_without_path(self):
        other = Path(tempfile.mkdtemp(prefix='outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(other, ignore_errors=True))
        meta = export.opencode_evidence(native_run(work_dir=str(other), result={'session_id': SESSION}), self.root)
        self.assertEqual(meta['opencode_reader_state'], 'unavailable')
        self.assertEqual(meta['opencode_reader_reasons'], ['work_dir_outside_workspace_root'])
        self.assertNotIn(str(other), json.dumps(meta))

    def test_verified_segments_are_allowlisted_aggregates(self):
        write_runtime_db(self.db)
        meta = export.opencode_evidence(self.run_record(), self.root)
        self.assertEqual(meta['opencode_reader_state'], 'verified')
        self.assertEqual(meta['opencode_aggregates']['message_count'], 1)
        self.assertEqual(meta['opencode_aggregates']['tool_count'], 1)
        self.assertEqual(meta['opencode_aggregates']['tokens']['input'], 10)
        self.assertEqual(meta['opencode_native_usage']['state'], 'unavailable')
        self.assertEqual(meta['opencode_child_spans'], 'not_emitted_no_verified_idempotent_api')
        serialized = json.dumps(meta)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn(str(self.work), serialized)
        self.assertNotIn('"bash"', serialized)

    def test_global_database_is_used_by_exporter_for_matching_work_dir(self):
        global_db = self.root.parent / 'opencode.db'
        write_runtime_db(global_db, directory=self.work)
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            first = export.opencode_evidence(self.run_record(), self.root)
            second = export.opencode_evidence(self.run_record(), self.root)
        self.assertEqual(first, second)
        self.assertEqual(first['opencode_reader_state'], 'verified')
        self.assertEqual(first['opencode_aggregates']['message_count'], 1)
        serialized = json.dumps(first)
        self.assertNotIn(str(global_db), serialized)
        self.assertNotIn(str(self.work), serialized)
        self.assertNotIn(SECRET, serialized)


    def test_global_session_v2_database_is_read_by_exporter(self):
        global_db = self.root.parent / 'opencode-v2.db'
        write_runtime_db(global_db, directory=self.work, schema='session_v2')
        with patch.dict('os.environ', {'OPENCODE_DB': str(global_db)}):
            meta = export.opencode_evidence(self.run_record(), self.root)
        self.assertEqual(meta['opencode_reader_state'], 'verified')
        self.assertEqual(meta['opencode_aggregates']['message_count'], 1)
        self.assertEqual(meta['opencode_enrichment_version'], 2)
        self.assertNotIn(SECRET, json.dumps(meta))
        self.assertNotIn(str(self.work), json.dumps(meta))


class HandoffEvidenceTest(unittest.TestCase):
    def run_fixture(self, run_id, started, completed, agent=AGENT_ID):
        return {'id': run_id, 'agent_id': agent, 'issue_id': ISSUE_ID,
                'started_at': started, 'completed_at': completed}

    def test_unique_run_window_is_verified(self):
        evidence = export.handoff_evidence([handoff_event()], [self.run_fixture(RUN_ID, START, END)], RUN_ID)
        self.assertEqual(evidence, {'state': 'verified', 'from_status': 'in_progress',
                                    'to_status': 'in_review', 'event_id': EVENT_ID,
                                    'basis': 'timeline_status_changed_unique_run_window'})

    def test_multiple_stages_attribute_each_event_to_its_run(self):
        first = '01a22854-afd7-7e53-8387-097357b246d1'
        second = '01a22854-afd7-7e53-8387-097357b246d2'
        runs = [self.run_fixture(first, '2026-11-29T17:20:00Z', '2026-11-29T17:22:00Z'),
                self.run_fixture(second, '2026-11-29T17:23:00Z', '2026-11-29T17:25:00Z')]
        events = [handoff_event(created_at='2026-11-29T17:21:00Z', details={'from': 'in_progress', 'to': 'in_review', 'handoff_run': 'true'}),
                  handoff_event(id='01a29ea8-b642-768a-831c-ff6bced5defc', created_at='2026-11-29T17:24:00Z',
                                details={'from': 'in_review', 'to': 'awaiting_deployment', 'handoff_run': 'true'})]
        self.assertEqual(export.handoff_evidence(events, runs, first)['to_status'], 'in_review')
        self.assertEqual(export.handoff_evidence(events, runs, second)['to_status'], 'awaiting_deployment')

    def test_overlapping_run_windows_stay_unknown(self):
        other = '01a22854-afd7-7e53-8387-097357b246d3'
        runs = [self.run_fixture(RUN_ID, START, END), self.run_fixture(other, START, END)]
        evidence = export.handoff_evidence([handoff_event()], runs, RUN_ID)
        self.assertEqual(evidence, {'state': 'unknown', 'reason': 'no_unique_handoff_event'})

    def test_manual_status_change_is_not_handoff(self):
        manual = handoff_event(actor_type='member', details={'from': 'blocked', 'to': 'in_progress'})
        evidence = export.handoff_evidence([manual], [self.run_fixture(RUN_ID, START, END)], RUN_ID)
        self.assertEqual(evidence, {'state': 'unknown', 'reason': 'no_unique_handoff_event'})

    def test_absent_handoff_stays_unknown(self):
        evidence = export.handoff_evidence([], [self.run_fixture(RUN_ID, START, END)], RUN_ID)
        self.assertEqual(evidence, {'state': 'unknown', 'reason': 'no_unique_handoff_event'})

    def test_two_events_in_one_run_are_ambiguous(self):
        events = [handoff_event(),
                  handoff_event(id='01a29ea8-b642-768a-831c-ff6bced5defc', created_at='2026-11-29T17:24:10Z',
                                details={'from': 'in_review', 'to': 'awaiting_deployment', 'handoff_run': 'true'})]
        evidence = export.handoff_evidence(events, [self.run_fixture(RUN_ID, START, END)], RUN_ID)
        self.assertEqual(evidence, {'state': 'unknown', 'reason': 'ambiguous_multiple_handoff_events'})

    def test_unfinished_run_is_not_a_window(self):
        evidence = export.handoff_evidence([handoff_event()], [self.run_fixture(RUN_ID, START, None)], RUN_ID)
        self.assertEqual(evidence, {'state': 'unknown', 'reason': 'no_unique_handoff_event'})

    def test_metadata_never_contains_handoff_notes(self):
        evidence = export.handoff_evidence([handoff_event()], [self.run_fixture(RUN_ID, START, END)], RUN_ID)
        meta = export.handoff_metadata(evidence)
        self.assertNotIn('handoff_note', json.dumps(meta))
        self.assertNotIn(SECRET, json.dumps(meta))


class ExportIntegrationTest(TempWorkspaceTest):
    def payload(self, run):
        issue = {'id': ISSUE_ID, 'identifier': 'ZARI-301', 'workspace_id': WORKSPACE_ID,
                 'project_id': PROJECT_ID, 'status': 'in_review', 'stage': None}
        return export.run_payload(run, issue, export.WORKSPACES['zar'])

    def old_trace(self, metadata):
        expected = sorted(set(export.objective_scores(metadata)) | set(export.admission_scores(metadata)))
        return {'project_id': OPIK_ID, 'metadata': dict(metadata, source_run_id=RUN_ID),
                'feedback_scores': [{'name': name, 'value': 0.0} for name in expected]}

    def test_run_payload_version_makes_unenriched_trace_stale(self):
        # The real selection path compares pre-enrichment run_payload metadata:
        # the version must already be there or an old trace looks current.
        run = self.run_record()
        item = self.payload(run)
        self.assertEqual(item['metadata']['sdk_session_kind'], 'multica_opencode')
        self.assertEqual(item['metadata']['opencode_enrichment_version'], 2)
        old_meta = {key: value for key, value in item['metadata'].items() if not key.startswith('opencode_')}
        self.assertEqual(export.destination_state(item, self.old_trace(old_meta), OPIK_ID), 'stale')
        enriched_meta = dict(old_meta)
        enriched_meta.update(export.opencode_evidence(run, self.root))
        self.assertEqual(export.destination_state(item, self.old_trace(enriched_meta), OPIK_ID), 'current')

    def test_missing_source_backfills_once_without_claiming_verified(self):
        run = self.run_record()  # no runtime database
        item = self.payload(run)
        evidence = export.opencode_evidence(run, self.root)
        self.assertEqual(evidence['opencode_reader_state'], 'unavailable')
        enriched_meta = {key: value for key, value in item['metadata'].items() if not key.startswith('opencode_')}
        enriched_meta.update(evidence)
        self.assertEqual(export.destination_state(item, self.old_trace(enriched_meta), OPIK_ID), 'current')
        self.assertNotEqual(enriched_meta['opencode_reader_state'], 'verified')

    def test_non_opencode_run_has_no_enrichment_version(self):
        run = self.run_record(result={'session_id': 'local-' + 'a' * 64})
        self.assertNotIn('opencode_enrichment_version', self.payload(run)['metadata'])

    def source(self):
        issue = {'id': ISSUE_ID, 'identifier': 'ZARI-301', 'workspace_id': WORKSPACE_ID,
                 'project_id': PROJECT_ID, 'status': 'in_review', 'stage': None}
        return issue, self.run_record()

    def test_selected_run_exports_reader_and_handoff_metadata(self):
        write_runtime_db(self.db)
        issue, run = self.source()
        timeline = [handoff_event()]
        timeline_calls = []
        saved = []

        def cli(_workspace, *args):
            if args[:2] == ('workspace', 'list'):
                return [{'id': WORKSPACE_ID}]
            if args[:2] == ('issue', 'list'):
                return {'issues': [issue], 'has_more': False}
            if args[:2] == ('issue', 'runs'):
                return [run]
            if args[:2] == ('project', 'list'):
                return [{'id': PROJECT_ID, 'title': 'Harness', 'workspace_id': WORKSPACE_ID}]
            if args[:2] == ('issue', 'timeline'):
                timeline_calls.append(args)
                return timeline
            raise AssertionError(args)

        def api(method, path, body=None):
            if method == 'GET' and path.startswith('/traces?'):
                return 200, {'total': 0, 'content': []}
            if method == 'GET' and path == '/traces/' + RUN_ID:
                return 404, {}
            if method == 'POST' and path == '/traces':
                saved.append(body)
                return 201, {}
            if method == 'GET' and path == '/traces/' + RUN_ID:
                return 200, {}
            raise AssertionError((method, path))

        def readback(method, path, body=None):
            if method == 'GET' and path.startswith('/traces?'):
                return 200, {'total': 0, 'content': []}
            if method == 'GET' and path == '/traces/' + RUN_ID:
                if saved:
                    return 200, {'id': RUN_ID, 'project_id': OPIK_ID, 'thread_id': ISSUE_ID,
                                'metadata': saved[0]['metadata']}
                return 404, {}
            if method == 'POST' and path == '/traces':
                saved.append(body)
                return 201, {}
            raise AssertionError((method, path))

        with patch.object(export, 'cli', side_effect=cli), \
             patch.object(export, 'api', side_effect=readback), \
             patch.object(export, 'ensure_project', return_value=OPIK_ID), \
             patch.object(export, 'sync_objective_scores'):
            with redirect_stdout(StringIO()):
                self.assertEqual(export.export_one('zar', 1, False, offset=0, workspace_root=str(self.root)), 1)
        self.assertEqual(len(timeline_calls), 1)
        meta = saved[0]['metadata']
        self.assertEqual(meta['opencode_reader_state'], 'verified')
        self.assertEqual(meta['opencode_enrichment_version'], 2)
        self.assertEqual(meta['opencode_aggregates']['message_count'], 1)
        self.assertEqual(meta['source_run_handoff_state'], 'verified')
        self.assertEqual(meta['source_run_handoff_from_status'], 'in_progress')
        self.assertEqual(meta['source_run_handoff_to_status'], 'in_review')
        self.assertEqual(meta['source_run_handoff_event_id'], EVENT_ID)
        self.assertEqual(meta['source_run_handoff_basis'], 'timeline_status_changed_unique_run_window')
        serialized = json.dumps(saved[0])
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn(str(self.work), serialized)
        self.assertNotIn('handoff_note', serialized)


if __name__ == '__main__':
    unittest.main()
