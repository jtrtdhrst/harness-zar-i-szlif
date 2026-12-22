#!/usr/bin/env python3
"""Freshness-first bounded dispatch regressions; no external services required."""
import datetime
import export

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 22, 16, 5, tzinfo=UTC)


def at(value):
    return value.isoformat().replace('+00:00', 'Z')


def item(completed):
    return {'end_time': at(completed)}


def test_fresh_runs_order_by_completion_not_list_position():
    items = [item(NOW - datetime.timedelta(minutes=1)),
             item(NOW - datetime.timedelta(minutes=30)),
             item(NOW - datetime.timedelta(minutes=5))]
    assert export.fresh_run_indices(items, NOW, 3600) == [0, 2, 1]


def test_fresh_window_excludes_old_invalid_naive_and_future():
    items = [item(NOW - datetime.timedelta(hours=3)),
             {'end_time': 'not-a-time'},
             {'end_time': '2026-12-22T16:00:00'},  # naive
             item(NOW + datetime.timedelta(minutes=5)),  # clock skew
             item(NOW - datetime.timedelta(minutes=2))]
    assert export.fresh_run_indices(items, NOW, 3600) == [4]
    assert export.fresh_run_indices(items, NOW, 4 * 3600) == [4, 0]


def test_fresh_runs_reject_invalid_window_and_naive_clock():
    for when, window in ((NOW.replace(tzinfo=None), 60), (NOW, 0), (NOW, -1), (NOW, True)):
        try:
            export.fresh_run_indices([], when, window)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid freshness input: {when!r} {window!r}')


def test_prioritized_batch_always_starts_with_newest_fresh():
    total, limit = 1060, 8
    fresh = [40, 3, 900]
    batch = export.prioritized_batch_indices(total, limit, NOW, fresh)
    assert batch[:3] == fresh
    assert len(batch) == limit == len(set(batch))


def test_prioritized_batch_reserves_at_least_one_backfill_slot():
    total, limit = 100, 4
    fresh = list(range(10))
    batch = export.prioritized_batch_indices(total, limit, NOW, fresh)
    assert batch[:3] == [0, 1, 2]
    assert len(batch) == 4
    assert batch[3] not in fresh


def test_prioritized_batch_without_fresh_matches_timer_rotation():
    for total in (0, 1, 3, 9, 17, 1060):
        for limit in (1, 4, 8, 40):
            assert export.prioritized_batch_indices(total, limit, NOW, []) == \
                export.timer_batch_indices(total, limit, NOW)


def test_prioritized_backfill_rotates_fairly_across_ticks():
    total, limit, fresh = 21, 5, [7]
    covered = set()
    for tick in range(5):
        when = NOW + datetime.timedelta(minutes=5 * tick)
        batch = export.prioritized_batch_indices(total, limit, when, fresh)
        assert batch[0] == 7
        assert len(batch) == limit == len(set(batch))
        covered.update(batch[1:])
    assert covered == set(range(total)) - set(fresh), (len(covered), sorted(set(range(total)) - set(fresh) - covered))


def test_prioritized_batch_bounds_small_sets():
    assert export.prioritized_batch_indices(0, 8, NOW, []) == []
    assert set(export.prioritized_batch_indices(3, 8, NOW, [])) == {0, 1, 2}
    assert export.prioritized_batch_indices(3, 8, NOW, [2, 2, 99, -1]) == [2, 0, 1]
    for args in ((-1, 4, NOW, []), (4, 0, NOW, []), (4, 2, NOW.replace(tzinfo=None), [])):
        try:
            export.prioritized_batch_indices(*args)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid rotation input: {args!r}')


def test_export_one_dispatches_fresh_run_before_rotation():
    workspace = export.WORKSPACES['test']
    issue = {'id': '01a20e40-20ac-7818-af55-dafd9af4cc83', 'identifier': 'ZARI-301',
             'workspace_id': workspace['workspace_id'], 'project_id': None, 'status': 'todo'}
    old = {'id': '01a22854-afd7-7e53-8387-097357b24601', 'agent_id': 'c1c8b457-e602-4eda-8ac7-67b994348878',
           'workspace_id': workspace['workspace_id'], 'status': 'completed',
           'started_at': '2026-12-22T10:00:00Z', 'completed_at': '2026-12-22T10:01:00Z'}
    newer = dict(old, id='01a22854-afd7-7e53-8387-097357b24602',
                 started_at='2026-12-22T11:00:00Z', completed_at='2026-12-22T11:01:00Z')
    fresh = dict(old, id='01a22854-afd7-7e53-8387-097357b24603',
                 started_at='2026-12-22T09:00:00Z', completed_at=at(datetime.datetime.now(UTC)))
    posted = []

    def cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [issue], 'has_more': False}
        if args[:2] == ('issue', 'runs'):
            return [old, newer, fresh]
        if args[:2] == ('project', 'list'):
            return []
        raise AssertionError(f'unexpected CLI call: {args!r}')

    def api(method, path, body=None):
        if method == 'GET' and path.startswith('/traces?'):
            return 200, {'total': 0, 'content': []}
        if method == 'GET' and path.startswith('/traces/'):
            return (200, {'project_id': '01a1c0be-8b89-7135-9f01-bfb16d3334d8',
                          'thread_id': issue['id']}) if posted else (404, {})
        if method == 'POST' and path == '/traces':
            posted.append(body)
            return 201, {}
        raise AssertionError(f'unexpected API call: {method} {path}')

    import unittest.mock as mock
    with mock.patch.object(export, 'cli', side_effect=cli), \
         mock.patch.object(export, 'api', side_effect=api), \
         mock.patch.object(export, 'ensure_project', return_value='01a1c0be-8b89-7135-9f01-bfb16d3334d8'), \
         mock.patch.object(export, 'sync_objective_scores'):
        export.export_one('test', 1, False, quality_items=0, offset=None)
    assert [p['id'] for p in posted] == [fresh['id']], posted


if __name__ == '__main__':
    test_fresh_runs_order_by_completion_not_list_position()
    test_fresh_window_excludes_old_invalid_naive_and_future()
    test_fresh_runs_reject_invalid_window_and_naive_clock()
    test_prioritized_batch_always_starts_with_newest_fresh()
    test_prioritized_batch_reserves_at_least_one_backfill_slot()
    test_prioritized_batch_without_fresh_matches_timer_rotation()
    test_prioritized_backfill_rotates_fairly_across_ticks()
    test_prioritized_batch_bounds_small_sets()
    test_export_one_dispatches_fresh_run_before_rotation()
    print('FRESHNESS_FIRST_BOUNDED_DISPATCH_TESTS PASS (9)')
