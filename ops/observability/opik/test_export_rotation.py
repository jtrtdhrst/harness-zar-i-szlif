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
        required = total + 864
        covered = set()
        for i in range(required):
            batch = export.timer_batch_indices(total, limit, base + datetime.timedelta(minutes=5*i))
            assert batch[:4] == list(range(min(total, 4)))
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
        assert len(seen) > 0
    try:
        export.timer_rotation_offset(total, limit, base.replace(tzinfo=None))
    except ValueError:
        pass
    else:
        raise AssertionError('naive timer clock accepted')

def test_timer_batch_prioritizes_fresh_prefix_and_rotates_backfill():
    base = datetime.datetime(2026, 12, 3, 15, 0, tzinfo=datetime.timezone.utc)
    first = export.timer_batch_indices(1200, 8, base)
    second = export.timer_batch_indices(1200, 8, base + datetime.timedelta(minutes=5))
    assert first[:4] == second[:4] == [0, 1, 2, 3]
    assert len(first) == len(set(first)) == 8
    assert len(second) == len(set(second)) == 8
    assert set(first[4:]).isdisjoint(second[4:])
    assert min(first[4:]) >= 4 and min(second[4:]) >= 4

def test_main_default_offset_reaches_rotation_without_network():
    workspace = export.WORKSPACES['test']
    calls = []
    real_batch = export.timer_batch_indices
    def observed_batch(total, limit, when):
        calls.append((total, limit))
        return real_batch(total, limit, when)
    def fake_cli(_workspace, *args):
        if args[:2] == ('workspace', 'list'):
            return [{'id': workspace['workspace_id']}]
        if args[:2] == ('issue', 'list'):
            return {'issues': [], 'has_more': False}
        raise AssertionError(f'unexpected CLI call: {args!r}')
    with patch.object(export.sys, 'argv', ['export.py', '--profile', 'test', '--max-items', '1', '--dry-run']), \
         patch.object(export, 'cli', side_effect=fake_cli), \
         patch.object(export, 'timer_batch_indices', side_effect=observed_batch), \
         redirect_stdout(StringIO()):
        export.main()
    assert calls == [(0, 1)]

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
    test_main_default_offset_reaches_rotation_without_network()
    test_main_rejects_explicit_negative_offset()
    print('BOUNDED_BACKFILL_ROTATION_TESTS PASS (7)')