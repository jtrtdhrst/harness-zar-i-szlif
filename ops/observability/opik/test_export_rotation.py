#!/usr/bin/env python3
"""Bounded backfill rotation regressions; no external services required."""
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
import datetime
import math
import export
from export import rotation_offset

def test_rotation_covers_every_item():
    total, limit = 17, 5
    seen = set()
    for slot in range(total - limit + 1):
        offset = rotation_offset(total, limit, slot)
        seen.update(range(offset, min(total, offset + limit)))
    assert seen == set(range(total))

def test_rotation_bounds_small_or_empty_sets():
    assert rotation_offset(0, 40, 999) == 0
    assert rotation_offset(3, 40, 999) == 0
    assert rotation_offset(6, 4, 2) == 2

def test_rotation_rejects_invalid_inputs():
    for args in ((-1, 4, 0), (4, 0, 0), (4, 2, -1), (True, 2, 0)):
        try:
            rotation_offset(*args)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid rotation input: {args!r}')

def test_timer_batch_advances_and_covers_backlog():
    # Exercise arbitrary timer phase and require complete bounded batches to
    # cover every eligible item within three days of five-minute invocations.
    base = datetime.datetime(2026, 11, 30, 18, 2, 30, tzinfo=datetime.timezone.utc)
    for total in (9, 2054, 2081):
        limit = 8
        required = math.ceil(total / limit)
        covered = set()
        for i in range(required):
            batch = export.timer_batch_indices(total, limit, base + datetime.timedelta(minutes=5*i))
            covered.update(batch)
        assert set(range(total)).issubset(covered), (total, len(covered))
        starts = []
        seen = set()
        for i in range(864):
            when = base + datetime.timedelta(minutes=5*i)
            start = export.timer_rotation_offset(total, limit, when)
            starts.append(start)
            batch = export.timer_batch_indices(total, limit, when)
            assert len(batch) <= limit
            assert len(batch) == len(set(batch))
            seen.update(batch)
        assert export.timer_rotation_offset(total, limit, base + datetime.timedelta(minutes=2)) == starts[0]
        assert export.timer_rotation_offset(total, limit, base + datetime.timedelta(minutes=5)) != starts[0]
        assert seen == set(range(total)), (total, len(seen), sorted(set(range(total))-seen))
    try:
        export.timer_rotation_offset(total, limit, base.replace(tzinfo=None))
    except ValueError:
        pass
    else:
        raise AssertionError('naive timer clock accepted')

def test_timer_batch_prioritizes_fresh_prefix_and_rotates_backfill():
    base = datetime.datetime(2026, 12, 3, 15, 0, tzinfo=datetime.timezone.utc)
    first = export.timer_backfill_indices(1200, 8, base, 32)
    second = export.timer_backfill_indices(1200, 8, base + datetime.timedelta(minutes=5), 32)
    assert len(first) == len(set(first)) == 8
    assert len(second) == len(set(second)) == 8
    assert set(first).isdisjoint(second)
    assert min(first) >= 32 and min(second) >= 32
    covered=set()
    for cycle in range(math.ceil((1200-32)/8)):
        covered.update(export.timer_backfill_indices(1200,8,base+datetime.timedelta(minutes=5*cycle),32))
    assert covered==set(range(32,1200))

def test_fresh_completion_bursts_fit_two_cycles_with_bounded_probes():
    now = datetime.datetime(2026, 12, 3, 16, 5, tzinfo=datetime.timezone.utc)
    for burst in (5, 8, 10, 16):
        items = [dict(id=f'run-{i}', end_time=f'2026-12-03T16:{burst-i:02d}:00Z',
                      start_time='2026-12-03T00:00:00Z') for i in range(burst)]
        items.sort(key=lambda item:item['end_time'], reverse=True)
        exported=set();writes=[]
        for cycle in range(2):
            probes=[]
            def lookup(trace_id):
                probes.append(trace_id)
                return (200, {'id':trace_id}) if trace_id in exported else (404,{})
            fresh,cached=export.select_fresh_indices(items,8,now+datetime.timedelta(minutes=5*cycle),lookup)
            assert len(probes)<=32
            assert len(fresh)<=8
            assert all(cached[trace_id][0]==404 for trace_id in fresh)
            assert not exported.intersection(fresh)
            exported.update(fresh);writes.append(fresh)
        assert len(exported)==burst, (burst,exported)
        assert all(len(batch)<=8 for batch in writes)

def test_fresh_selection_orders_by_completion_not_start():
    items=[
      dict(id='long-old-start',start_time='2026-12-01T00:00:00Z',end_time='2026-12-03T16:04:00Z'),
      dict(id='recent-start-old-end',start_time='2026-12-03T16:03:00Z',end_time='2026-12-03T15:00:00Z'),
    ]
    items.sort(key=lambda item:item['end_time'],reverse=True)
    fresh,_=export.select_fresh_indices(items,8,datetime.datetime(2026,12,3,16,5,tzinfo=datetime.timezone.utc),lambda _: (404,{}))
    assert fresh==['long-old-start','recent-start-old-end']

def test_fresh_selection_handles_no_new_runs_wrap_and_probe_errors():
    now=datetime.datetime(2026,12,3,16,5,tzinfo=datetime.timezone.utc)
    items=[dict(id=f'old-{i}',end_time='2026-12-01T00:00:00Z') for i in range(40)]
    fresh,cached=export.select_fresh_indices(items,8,now,lambda _: (200,{}))
    assert fresh==[] and len(cached)==32
    before=export.timer_backfill_indices(1200,8,now,32)
    wrap_time=now+datetime.timedelta(minutes=5*144)
    after=export.timer_backfill_indices(1200,8,wrap_time,32)
    assert len(before)==len(after)==8
    try:
        export.select_fresh_indices(items,8,now,lambda _: (503,{}))
    except RuntimeError as exc:
        assert str(exc)=='fresh_trace_probe_http_503'
    else:
        raise AssertionError('failed trace probe was accepted')

def test_main_dry_run_skips_trace_probes():
    workspace = export.WORKSPACES['test']
    def fake_cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [], 'has_more': False}
        raise AssertionError(f'unexpected CLI call: {args!r}')
    with patch.object(export.sys, 'argv', ['export.py', '--profile', 'test', '--max-items', '1', '--dry-run']), \
         patch.object(export, 'cli', side_effect=fake_cli), \
         patch.object(export, 'api', side_effect=AssertionError('dry run made an Opik API call')), \
         redirect_stdout(StringIO()):
        export.main()

def test_main_rejects_explicit_negative_offset():
    with patch.object(export.sys, 'argv', ['export.py', '--profile', 'test', '--offset', '-1']):
        try:
            export.main()
        except RuntimeError as exc:
            assert str(exc) == 'invalid_offset'
        else:
            raise AssertionError('explicit negative offset was accepted')

if __name__ == '__main__':
    test_rotation_covers_every_item()
    test_rotation_bounds_small_or_empty_sets()
    test_rotation_rejects_invalid_inputs()
    test_timer_batch_advances_and_covers_backlog()
    test_timer_batch_prioritizes_fresh_prefix_and_rotates_backfill()
    test_fresh_completion_bursts_fit_two_cycles_with_bounded_probes()
    test_fresh_selection_orders_by_completion_not_start()
    test_fresh_selection_handles_no_new_runs_wrap_and_probe_errors()
    test_main_dry_run_skips_trace_probes()
    test_main_rejects_explicit_negative_offset()
    print('BOUNDED_BACKFILL_ROTATION_TESTS PASS (10)')