"""Minute-of-day arithmetic. All scheduling math is done here, never by the LLM."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple

_T = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*$")
Interval = Tuple[int, int]


def normalize_hhmm(value) -> str:
    m = _T.match(str(value))
    if not m:
        raise ValueError(f"invalid time {value!r}; expected HH:MM")
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"time out of range: {value!r}")
    return f"{h:02d}:{mi:02d}"


def to_min(value) -> int:
    h, m = normalize_hhmm(value).split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    minutes = max(0, min(int(minutes), 24 * 60 - 1))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def round_up(minutes: int, step: int = 5) -> int:
    return ((minutes + step - 1) // step) * step


def merge_intervals(intervals: Iterable[Interval]) -> List[Interval]:
    out: List[Interval] = []
    for s, e in sorted(intervals):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def free_windows(busy: Iterable[Interval], lo: int, hi: int, min_len: int = 1) -> List[Interval]:
    cur, out = lo, []
    for s, e in merge_intervals(busy):
        if e <= cur:
            continue
        if s >= hi:
            break
        if s > cur and s - cur >= min_len:
            out.append((cur, s))
        cur = max(cur, e)
    if hi - cur >= min_len:
        out.append((cur, hi))
    return out


def subtract(free: List[Interval], s: int, e: int) -> List[Interval]:
    """Remove [s, e) from a list of free intervals."""
    out: List[Interval] = []
    for a, b in free:
        if e <= a or s >= b:
            out.append((a, b))
            continue
        if a < s:
            out.append((a, s))
        if e < b:
            out.append((e, b))
    return out


def fits(free: List[Interval], s: int, e: int) -> bool:
    return any(a <= s and e <= b for a, b in free)


def first_fit(free: List[Interval], duration: int, after: int = 0, before: Optional[int] = None) -> Optional[int]:
    """Earliest start >= `after` such that [start, start+duration) lies in a free interval
    (and ends by `before` if given)."""
    for a, b in free:
        start = max(a, after)
        end = start + duration
        if end <= b and (before is None or end <= before):
            return start
    return None
