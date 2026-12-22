#!/usr/bin/env python3
"""Bounded Opik response regressions: no truncated parse, exact page offsets."""
import datetime
import json
import unittest.mock as mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import export

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 22, 16, 5, tzinfo=UTC)
PROJECT = '01a1c0be-8b89-7135-9f01-bfb16d3334d8'


class FakeResponse:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status

    def read(self, amount=-1):
        return self.body if amount is None or amount < 0 else self.body[:amount]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def call_api(body, status=200):
    with mock.patch.object(export.urllib.request, 'urlopen',
                           return_value=FakeResponse(body, status)):
        return export.api('GET', '/traces')


def padded_json(size):
    body = json.dumps({'pad': 'x' * (size - len(json.dumps({'pad': ''})))}).encode()
    assert len(body) == size
    return body


def test_valid_json_at_the_bound_is_parsed():
    body = padded_json(export.MAX_RESPONSE_BYTES)
    assert call_api(body) == (200, json.loads(body))


def test_valid_json_over_the_bound_is_rejected_not_truncated():
    body = padded_json(export.MAX_RESPONSE_BYTES + 1)
    try:
        call_api(body)
    except export.ResponseTooLarge as exc:
        assert str(exc) == 'opik_response_too_large'
    else:
        raise AssertionError('parsed a response beyond the bounded read')


def test_malformed_and_invalid_utf8_are_explicit():
    for body in (b'{"a":', b'{"a":"\xff"}', b'not json'):
        try:
            call_api(body)
        except export.ResponseMalformed as exc:
            assert str(exc) == 'opik_response_malformed'
        else:
            raise AssertionError(f'accepted malformed body: {body!r}')


def test_empty_body_and_http_error_keep_existing_contract():
    assert call_api(b'') == (200, {})
    error = HTTPError('http://127.0.0.1/traces', 503, 'unavailable', None, None)
    with mock.patch.object(export.urllib.request, 'urlopen', side_effect=error):
        assert export.api('GET', '/traces') == (503, {})


def test_malformed_cli_output_is_not_reported_as_api_truncation():
    completed = mock.Mock(returncode=0, stdout='not json')
    with mock.patch.object(export.subprocess, 'run', return_value=completed):
        try:
            export.cli(export.WORKSPACES['test'], 'workspace', 'list')
        except RuntimeError as exc:
            assert str(exc) == 'multica_cli_invalid_json'
        else:
            raise AssertionError('accepted malformed CLI JSON')


def run_uuid(value):
    import uuid
    return str(uuid.UUID(f'01a22854-afd7-7e53-8387-{value:012d}'))


def page_api(total, overflow):
    """Fake Opik list endpoint; overflow(size,start) decides an oversized page."""
    calls = []

    def api(method, path, body=None):
        query = parse_qs(urlsplit(path).query)
        size, page = int(query['size'][0]), int(query['page'][0])
        start = (page - 1) * size
        calls.append((size, page))
        if overflow(size, start):
            raise export.ResponseTooLarge('opik_response_too_large')
        count = max(0, min(size, total - start))
        return 200, {'total': total,
                     'content': [{'id': run_uuid(start + i), 'project_id': PROJECT}
                                 for i in range(count)]}
    return api, calls


def test_fresh_index_halves_page_size_and_keeps_exact_offsets():
    api, calls = page_api(300, lambda size, start: size > 60)
    with mock.patch.object(export, 'api', side_effect=api):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert complete and ids == {run_uuid(i) for i in range(300)}, (complete, len(ids))
    # First oversized page, then six exact 50-record pages from offset 0.
    assert calls == [(100, 1)] + [(50, page) for page in range(1, 7)], calls


def test_fresh_index_resumes_from_fetched_offset_after_midway_overflow():
    api, calls = page_api(300, lambda size, start: size > 50 and start >= 100)
    with mock.patch.object(export, 'api', side_effect=api):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert complete and ids == {run_uuid(i) for i in range(300)}, (complete, len(ids))
    # Page 1 (size 100) was kept; the overflowing page 2 restarts at record 100
    # as page 3 of size 50, so nothing is re-read or skipped.
    assert calls == [(100, 1), (100, 2), (50, 3), (50, 4), (50, 5), (50, 6)], calls


def test_fresh_index_odd_halving_never_inflates_completeness():
    # Independent review counterexample: 25 -> 12 restarts before the cursor
    # (175 -> page 15 starts at 168), so summed page lengths would claim
    # complete after 180 distinct ids. The cursor must only count coverage.
    overflow = {(100, 100), (50, 150), (25, 175)}
    api, calls = page_api(187, lambda size, start: (size, start) in overflow)
    with mock.patch.object(export, 'api', side_effect=api):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert complete and ids == {run_uuid(i) for i in range(187)}, (complete, len(ids))
    assert calls == [(100, 1), (100, 2), (50, 3), (50, 4), (25, 7), (25, 8),
                     (12, 15), (12, 16)], calls


def test_fresh_index_recovers_from_a_real_over_bound_page_through_api():
    # The persisted host condition: a size=100 page is valid JSON over 400,000
    # bytes. Only urlopen is faked, so the real api() read bound and the real
    # fresh_index pagination are exercised end to end.
    total = 250
    requested = []

    def urlopen(request, timeout=None):
        query = parse_qs(urlsplit(request.full_url).query)
        size, page = int(query['size'][0]), int(query['page'][0])
        requested.append((size, page))
        start = (page - 1) * size
        records = [{'id': run_uuid(i), 'project_id': PROJECT,
                    'metadata': {'pad': 'v' * 4000}}
                   for i in range(start, min(total, start + size))]
        body = json.dumps({'total': total, 'content': records}).encode()
        if (size, page) == (100, 1):
            assert len(body) > export.MAX_RESPONSE_BYTES, len(body)
        return FakeResponse(body)

    with mock.patch.object(export.urllib.request, 'urlopen', side_effect=urlopen):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert complete and ids == {run_uuid(i) for i in range(total)}, (complete, len(ids))
    assert requested == [(100, 1)] + [(50, page) for page in range(1, 6)], requested


def test_fresh_index_persistent_overflow_is_incomplete_and_bounded():
    calls = []

    def api(method, path, body=None):
        query = parse_qs(urlsplit(path).query)
        calls.append(int(query['size'][0]))
        raise export.ResponseTooLarge('opik_response_too_large')

    with mock.patch.object(export, 'api', side_effect=api):
        assert export.fresh_index(PROJECT, NOW, 7200) == (set(), False)
    # 100 -> 50 -> 25 -> 12 -> 6 -> 3 -> 1, then stop: at most the page cap
    # plus one halving per shrink, never an unbounded retry.
    assert calls == [100, 50, 25, 12, 6, 3, 1], calls
    assert len(calls) <= export.FRESH_INDEX_PAGE_LIMIT + 7


def test_fresh_index_malformed_page_is_incomplete():
    with mock.patch.object(export, 'api',
                           side_effect=export.ResponseMalformed('opik_response_malformed')):
        assert export.fresh_index(PROJECT, NOW, 7200) == (set(), False)


def test_destination_overflow_fails_closed():
    def lookup(index):
        raise export.ResponseTooLarge('opik_response_too_large')
    try:
        export.prioritized_fresh_indices([{}], [0], PROJECT, lookup, NOW)
    except export.ResponseTooLarge:
        pass
    else:
        raise AssertionError('oversized destination read was treated as missing or current')


def test_export_one_falls_back_to_per_run_reads_when_index_overflows():
    workspace = export.WORKSPACES['test']
    issue = {'id': '01a20e40-20ac-7818-af55-dafd9af4cc83', 'identifier': 'ZARI-301',
             'workspace_id': workspace['workspace_id'], 'project_id': None, 'status': 'todo'}
    fresh = {'id': '01a22854-afd7-7e53-8387-097357b24603',
             'agent_id': 'c1c8b457-e602-4eda-8ac7-67b994348878',
             'workspace_id': workspace['workspace_id'], 'status': 'completed',
             'started_at': '2026-12-22T11:00:00Z',
             'completed_at': datetime.datetime.now(UTC).isoformat().replace('+00:00', 'Z')}
    posted = []

    def cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [issue], 'has_more': False}
        if args[:2] == ('issue', 'runs'):
            return [fresh]
        if args[:2] == ('project', 'list'):
            return []
        raise AssertionError(f'unexpected CLI call: {args!r}')

    def api(method, path, body=None):
        if method == 'GET' and path.startswith('/traces?'):
            if 'page=' in path:  # the fresh index; the SDK lookup stays readable
                raise export.ResponseTooLarge('opik_response_too_large')
            return 200, {'total': 0, 'content': []}
        if method == 'GET' and path.startswith('/traces/'):
            return (200, {'project_id': PROJECT, 'thread_id': issue['id']}) if posted else (404, {})
        if method == 'POST' and path == '/traces':
            posted.append(body)
            return 201, {}
        raise AssertionError(f'unexpected API call: {method} {path}')

    with mock.patch.object(export, 'cli', side_effect=cli), \
         mock.patch.object(export, 'api', side_effect=api), \
         mock.patch.object(export, 'ensure_project', return_value=PROJECT), \
         mock.patch.object(export, 'sync_objective_scores'):
        export.export_one('test', 1, False, quality_items=0, offset=None)
    assert [p['id'] for p in posted] == [fresh['id']], posted


if __name__ == '__main__':
    test_valid_json_at_the_bound_is_parsed()
    test_valid_json_over_the_bound_is_rejected_not_truncated()
    test_malformed_and_invalid_utf8_are_explicit()
    test_empty_body_and_http_error_keep_existing_contract()
    test_malformed_cli_output_is_not_reported_as_api_truncation()
    test_fresh_index_halves_page_size_and_keeps_exact_offsets()
    test_fresh_index_resumes_from_fetched_offset_after_midway_overflow()
    test_fresh_index_odd_halving_never_inflates_completeness()
    test_fresh_index_recovers_from_a_real_over_bound_page_through_api()
    test_fresh_index_persistent_overflow_is_incomplete_and_bounded()
    test_fresh_index_malformed_page_is_incomplete()
    test_destination_overflow_fails_closed()
    test_export_one_falls_back_to_per_run_reads_when_index_overflows()
    print('BOUNDED_OPIK_RESPONSE_TESTS PASS (13)')
