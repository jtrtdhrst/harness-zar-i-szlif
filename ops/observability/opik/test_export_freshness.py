#!/usr/bin/env python3
"""Freshness-first bounded dispatch regressions; no external services required."""
import datetime
import json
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


PROJECT = '01a1c0be-8b89-7135-9f01-bfb16d3334d8'


def run_item(run_id, completed):
    return {'id': run_id, 'end_time': at(completed),
            'metadata': {'source_run_id': run_id, 'run_status': 'completed',
                         'usage_token_counts': []}}


def trace_for(item, project=PROJECT):
    scores = export.objective_scores(item['metadata'])
    return {'project_id': project, 'metadata': dict(item['metadata']),
            'feedback_scores': [{'name': name, 'value': value} for name, value in scores.items()]}


def test_destination_state_separates_missing_stale_current_conflict():
    item = run_item('run-1', NOW - datetime.timedelta(minutes=1))
    assert export.destination_state(item, None, PROJECT) == 'missing'
    current = trace_for(item)
    assert export.destination_state(item, current, PROJECT) == 'current'
    stale_meta = trace_for(item)
    stale_meta['metadata'].pop('run_status')
    assert export.destination_state(item, stale_meta, PROJECT) == 'stale'
    no_scores = trace_for(item)
    no_scores['feedback_scores'] = []
    assert export.destination_state(item, no_scores, PROJECT) == 'stale'
    wrong_project = trace_for(item, project='01a1c0be-8b89-7135-9f01-bfb16d3334d9')
    assert export.destination_state(item, wrong_project, PROJECT) == 'conflict'
    wrong_run = trace_for(item)
    wrong_run['metadata']['source_run_id'] = 'run-2'
    assert export.destination_state(item, wrong_run, PROJECT) == 'conflict'
    try:
        export.destination_state(item, 'not-a-trace', PROJECT)
    except ValueError as exc:
        assert str(exc) == 'invalid_destination_record'
    else:
        raise AssertionError('accepted an invalid destination record')


def test_prioritized_fresh_orders_missing_then_stale_and_drops_current():
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(5)]
    states = {0: trace_for(items[0]), 1: trace_for(items[1]), 2: trace_for(items[2]),
              3: None, 4: trace_for(items[4])}
    for index in (1, 4):
        states[index]['metadata']['run_status'] = 'failed'
    ordered = export.prioritized_fresh_indices(items, [0, 1, 2, 3, 4], PROJECT, states.get, NOW)
    assert ordered == [3, 1, 4], ordered


def test_prioritized_fresh_bounds_destination_reads_on_burst():
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(500)]
    fresh = list(range(500))
    checked = set()
    for tick in range(50):
        when = NOW + datetime.timedelta(minutes=5 * tick)
        reads = []

        def lookup(index):
            reads.append(index)
            checked.add(index)
            return trace_for(items[index])

        result = export.prioritized_fresh_indices(items, fresh, PROJECT, lookup, when, check_limit=10)
        assert len(reads) == 10, (tick, len(reads))
        # Every read was current, so nothing is assumed missing.
        assert result == [], (tick, result[:5])
    assert checked == set(fresh), (len(checked), sorted(set(fresh) - checked)[:5])


def test_over_budget_burst_rotates_checks_and_never_repeats_current():
    # Exact counterexample: 1,000 items, 500 fresh, 207 current, 293 missing,
    # batch 8. A fixed first-200 window kept choosing 200..206 forever.
    total, limit, ticks = 1000, 8, 24
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(total)]
    fresh = list(range(500))
    store = {index: trace_for(items[index]) for index in range(207)}
    checked = set()
    covered_at = None
    exported_missing = []
    for tick in range(ticks):
        when = NOW + datetime.timedelta(minutes=5 * tick)

        def lookup(index):
            checked.add(index)
            return store.get(index)

        ordered = export.prioritized_fresh_indices(items, fresh, PROJECT, lookup, when)
        batch = export.prioritized_batch_indices(total, limit, when, ordered)
        prefix_size = min(max(1, limit - 1), len(ordered))
        prefix = batch[:prefix_size]
        assert all(index not in store for index in prefix), (tick, [i for i in prefix if i in store])
        for index in batch:
            if index in fresh and index not in store:
                exported_missing.append(index)
            store[index] = trace_for(items[index])
        if covered_at is None and set(fresh) <= checked:
            covered_at = tick
    # The bounded check rotation completes a full pass well before the
    # 120-minute (24-tick) freshness window expires.
    assert covered_at is not None and covered_at <= 5, covered_at
    assert len(exported_missing) == len(set(exported_missing)), 'a missing run was chosen twice'
    # Capacity is 24 ticks x 8 = 192, so the 293 missing runs cannot all fit in
    # one window; the fix must reach most slots with missing runs, not 24.
    assert 160 <= len(exported_missing) <= ticks * limit, len(exported_missing)
    assert set(range(207, 500)) - set(exported_missing), 'all missing runs completed is impossible at this capacity'


def test_prioritized_fresh_fails_closed_on_conflict_and_invalid_input():
    item = run_item('run-1', NOW)
    conflict = trace_for(item)
    conflict['metadata']['source_run_id'] = 'run-2'
    try:
        export.prioritized_fresh_indices([item], [0], PROJECT, lambda index: conflict, NOW)
    except RuntimeError as exc:
        assert str(exc) == 'trace_id_conflict'
    else:
        raise AssertionError('accepted a destination identity conflict')
    for args in (dict(check_limit=0), dict(check_limit=True)):
        try:
            export.prioritized_fresh_indices([item], [0], PROJECT, lambda index: None, NOW, **args)
        except ValueError as exc:
            assert str(exc) == 'invalid_check_limit'
        else:
            raise AssertionError(f'accepted invalid check limit: {args!r}')


def test_fresh_selection_advances_across_ticks_with_unchanged_fresh_set():
    total, limit = 1060, 8
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(total)]
    fresh = list(range(70))
    store = {}
    exported = []
    for tick in range(10):
        when = NOW + datetime.timedelta(minutes=5 * tick)
        ordered = export.prioritized_fresh_indices(items, fresh, PROJECT, store.get, when)
        batch = export.prioritized_batch_indices(total, limit, when, ordered)
        assert len(batch) == limit == len(set(batch)), (tick, batch)
        prefix = batch[:min(max(1, limit - 1), len(ordered))]
        assert all(index not in store for index in prefix), (tick, prefix)
        for index in batch:
            if index in fresh and index not in store:
                exported.append(index)
            store[index] = trace_for(items[index])
    assert sorted(exported) == fresh, (len(exported), sorted(set(fresh) - set(exported)))


def test_burst_and_moving_backlog_do_not_starve_old_fresh():
    total, limit = 300, 8
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(total + 20)]
    fresh = list(range(40))
    store = {}
    exported = set()
    for tick in range(30):
        if tick == 3:
            fresh = list(range(total, total + 20)) + fresh  # burst shifts the backlog
            total += 20
        when = NOW + datetime.timedelta(minutes=5 * tick)
        ordered = export.prioritized_fresh_indices(items, fresh, PROJECT, store.get, when)
        batch = export.prioritized_batch_indices(total, limit, when, ordered)
        assert len(batch) <= limit == len(set(batch)), (tick, batch)
        for index in batch:
            store[index] = trace_for(items[index])
            if index in fresh:
                exported.add(index)
    expected = set(range(40)) | set(range(300, 320))
    assert expected <= exported, (len(exported), sorted(expected - exported))


def test_failed_fresh_export_is_retried_on_next_tick():
    items = [run_item('run-1', NOW - datetime.timedelta(minutes=1))]
    store = {}
    assert export.prioritized_fresh_indices(items, [0], PROJECT, store.get, NOW) == [0]
    # The first export failed, so the destination still has no trace.
    assert export.prioritized_fresh_indices(items, [0], PROJECT, store.get, NOW) == [0]


def test_restart_reuses_destination_state_without_memory():
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(3)]
    store = {0: trace_for(items[0])}
    first = export.prioritized_fresh_indices(items, [0, 1, 2], PROJECT, store.get, NOW)
    second = export.prioritized_fresh_indices(items, [0, 1, 2], PROJECT, store.get, NOW)
    assert first == second == [1, 2], (first, second)


def test_export_one_uses_destination_state_to_reach_unexported_fresh():
    workspace = export.WORKSPACES['test']
    issue = {'id': '01a20e40-20ac-7818-af55-dafd9af4cc83', 'identifier': 'ZARI-301',
             'workspace_id': workspace['workspace_id'], 'project_id': None, 'status': 'todo'}
    base = {'agent_id': 'c1c8b457-e602-4eda-8ac7-67b994348878',
            'workspace_id': workspace['workspace_id'], 'status': 'completed'}
    old = dict(base, id='01a22854-afd7-7e53-8387-097357b24601',
               started_at='2026-12-22T09:00:00Z', completed_at='2026-12-22T09:01:00Z')
    exported_fresh = dict(base, id='01a22854-afd7-7e53-8387-097357b24602',
                          started_at='2026-12-22T11:00:00Z', completed_at=at(datetime.datetime.now(UTC)))
    missing_fresh = dict(base, id='01a22854-afd7-7e53-8387-097357b24603',
                         started_at='2026-12-22T10:00:00Z', completed_at=at(datetime.datetime.now(UTC) - datetime.timedelta(minutes=1)))
    posted = []

    def cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [issue], 'has_more': False}
        if args[:2] == ('issue', 'runs'):
            return [exported_fresh, missing_fresh, old]
        if args[:2] == ('project', 'list'):
            return []
        raise AssertionError(f'unexpected CLI call: {args!r}')

    def api(method, path, body=None):
        if method == 'GET' and path.startswith('/traces?'):
            # The exact fresh index contains the already exported run.
            return 200, {'total': 1, 'content': [{'id': exported_fresh['id'], 'project_id': PROJECT}]}
        if method == 'GET' and path == '/traces/' + exported_fresh['id']:
            return 200, {'project_id': PROJECT, 'metadata': {'source_run_id': exported_fresh['id']}}
        if method == 'GET' and path == '/traces/' + missing_fresh['id']:
            return (200, {'project_id': PROJECT, 'thread_id': issue['id']}) if posted else (404, {})
        if method == 'POST' and path == '/traces':
            posted.append(body)
            return 201, {}
        raise AssertionError(f'unexpected API call: {method} {path}')

    import unittest.mock as mock
    with mock.patch.object(export, 'cli', side_effect=cli), \
         mock.patch.object(export, 'api', side_effect=api), \
         mock.patch.object(export, 'ensure_project', return_value=PROJECT), \
         mock.patch.object(export, 'sync_objective_scores'):
        export.export_one('test', 1, False, quality_items=0, offset=None)
    assert [p['id'] for p in posted] == [missing_fresh['id']], posted


def run_uuid(value):
    import uuid
    return str(uuid.UUID(f'01a22854-afd7-7e53-8387-{value:012d}'))


def test_fresh_index_pages_bounded_and_reports_completeness():
    import unittest.mock as mock
    seen = []

    def api(method, path, body=None):
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(path).query)
        seen.append(query)
        page = int(query['page'][0])
        start = (page - 1) * 100
        count = max(0, min(100, 250 - start))
        return 200, {'total': 250,
                     'content': [{'id': run_uuid(start + i), 'project_id': PROJECT} for i in range(count)]}

    with mock.patch.object(export, 'api', side_effect=api):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert complete and len(ids) == 250, (complete, len(ids))
    assert [query['page'][0] for query in seen] == ['1', '2', '3'], len(seen)
    assert seen[0]['project_id'] == [PROJECT] and seen[0]['size'] == ['100']
    filters = json.loads(seen[0]['filters'][0])
    assert filters == [{'field': 'end_time', 'type': 'date_time', 'operator': '>=',
                        'value': at(NOW - datetime.timedelta(seconds=7200))}], filters

    def too_many(method, path, body=None):
        from urllib.parse import parse_qs, urlsplit
        page = int(parse_qs(urlsplit(path).query)['page'][0])
        return 200, {'total': 5000,
                     'content': [{'id': run_uuid(page * 100 + i), 'project_id': PROJECT} for i in range(100)]}

    with mock.patch.object(export, 'api', side_effect=too_many):
        ids, complete = export.fresh_index(PROJECT, NOW, 7200)
    assert not complete and len(ids) == 1000, (complete, len(ids))
    with mock.patch.object(export, 'api', return_value=(503, {})):
        assert export.fresh_index(PROJECT, NOW, 7200) == (set(), False)
    with mock.patch.object(export, 'api', return_value=(200, {'total': 1, 'content': [
            {'id': run_uuid(1), 'project_id': '01a1c0be-8b89-7135-9f01-bfb16d3334d9'}]})):
        assert export.fresh_index(PROJECT, NOW, 7200) == (set(), False)
    for args in ((NOW.replace(tzinfo=None), 7200), (NOW, 0)):
        try:
            export.fresh_index(PROJECT, *args)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid index input: {args!r}')


def test_indexed_missing_is_exact_only_when_index_complete():
    fresh = [4, 2, 7]
    present = {2, 7}
    assert export.prioritize_indexed_missing(fresh, present, True, lambda index: index) == [4]
    assert export.prioritize_indexed_missing(fresh, present, False, lambda index: index) == []
    assert export.prioritize_indexed_missing([], present, True, lambda index: index) == []


def test_hundred_missing_of_five_hundred_completes_with_exact_index():
    # Documented tradeoff: rotation alone can leave a residual for a clustered
    # 100-missing burst of 500 fresh runs at 120 minutes. The bounded exact
    # index removes the selection-order dependence and completes it in <=15 ticks.
    total, limit, ticks = 1000, 8, 24
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(total)]
    fresh = list(range(500))

    def simulate(missing, complete):
        store = {index: trace_for(items[index]) for index in range(500) if index not in missing}
        done_at = None
        for tick in range(ticks):
            when = NOW + datetime.timedelta(minutes=5 * tick)
            indexed = export.prioritize_indexed_missing(fresh, set(store), complete, lambda index: index)
            ordered = indexed if indexed else \
                export.prioritized_fresh_indices(items, fresh, PROJECT, store.get, when)
            batch = export.prioritized_batch_indices(total, limit, when, ordered)
            for index in batch:
                store[index] = trace_for(items[index])
            if done_at is None and missing <= set(store):
                done_at = tick
        return done_at, missing - set(store)

    clustered = set(range(400, 500))
    interleaved = set(range(0, 500, 5))
    done_at, left = simulate(clustered, True)
    assert done_at is not None and done_at <= 15 and not left, (done_at, len(left))
    assert not simulate(interleaved, True)[1]
    assert simulate(clustered, False)[1], 'rotation-only residual must stay documented, not hidden'


def test_burst_with_exact_index_measures_capacity_and_remaining():
    # 293 missing runs cannot fit in 24 ticks of 8 (capacity 192); record the
    # measured distinct exports and the remaining work instead of claiming more.
    total, limit, ticks = 1000, 8, 24
    items = [run_item(f'run-{i}', NOW - datetime.timedelta(minutes=i)) for i in range(total)]
    fresh = list(range(500))
    store = {index: trace_for(items[index]) for index in range(207)}
    exported = []
    for tick in range(ticks):
        when = NOW + datetime.timedelta(minutes=5 * tick)
        indexed = export.prioritize_indexed_missing(fresh, set(store), True, lambda index: index)
        batch = export.prioritized_batch_indices(total, limit, when, indexed)
        for index in batch:
            if index in fresh and index not in store:
                exported.append(index)
            store[index] = trace_for(items[index])
    capacity = ticks * limit
    remaining = set(range(207, 500)) - set(exported)
    assert len(exported) == len(set(exported)), 'a missing run was chosen twice'
    assert len(exported) >= 7 * ticks, len(exported)
    assert len(exported) + len(remaining) == 293
    assert len(exported) <= capacity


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
    test_destination_state_separates_missing_stale_current_conflict()
    test_prioritized_fresh_orders_missing_then_stale_and_drops_current()
    test_prioritized_fresh_bounds_destination_reads_on_burst()
    test_over_budget_burst_rotates_checks_and_never_repeats_current()
    test_fresh_index_pages_bounded_and_reports_completeness()
    test_indexed_missing_is_exact_only_when_index_complete()
    test_hundred_missing_of_five_hundred_completes_with_exact_index()
    test_burst_with_exact_index_measures_capacity_and_remaining()
    test_prioritized_fresh_fails_closed_on_conflict_and_invalid_input()
    test_fresh_selection_advances_across_ticks_with_unchanged_fresh_set()
    test_burst_and_moving_backlog_do_not_starve_old_fresh()
    test_failed_fresh_export_is_retried_on_next_tick()
    test_restart_reuses_destination_state_without_memory()
    test_export_one_uses_destination_state_to_reach_unexported_fresh()
    print('FRESHNESS_FIRST_BOUNDED_DISPATCH_TESTS PASS (23)')
