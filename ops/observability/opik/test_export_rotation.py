#!/usr/bin/env python3
"""Bounded backfill rotation regressions; no external services required."""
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

if __name__ == '__main__':
    test_rotation_covers_every_item()
    test_rotation_bounds_small_or_empty_sets()
    test_rotation_rejects_invalid_inputs()
    print('BOUNDED_BACKFILL_ROTATION_TESTS PASS (3)')