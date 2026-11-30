"""Programmatically checkable metrics (hard violations, well-being protection, priority coverage)."""
from __future__ import annotations

from typing import Dict, List, Optional

from .schemas import MOVEMENT_KINDS, RECOVERY_KINDS, Block, DailyContextSnapshot
from .timeutil import first_fit, free_windows, to_min
from .validator import validate

MIN_COVER_BLOCK = 15
MIN_SPLIT_CHUNK = 20


def _dur(b: Block) -> int:
    return b.end_min - b.start_min


def lunch_check(snap: DailyContextSnapshot, blocks: List[Block]) -> Optional[bool]:
    p = snap.prefs
    ls, le = to_min(p.lunch_start), to_min(p.lunch_end)
    lo = max(snap.now_min, ls)
    busy = [(e.start_min, e.end_min) for e in snap.calendar] + [(b.start_min, b.end_min) for b in snap.locked_blocks]
    feasible = first_fit(free_windows(busy, lo, le), p.lunch_min) is not None
    if not feasible:
        return None  # not applicable: no way to satisfy it
    return any(b.kind == "lunch" and not b.fixed and _dur(b) >= p.lunch_min and b.start_min >= ls and b.end_min <= le
               for b in blocks)


def buffer_check(snap: DailyContextSnapshot, blocks: List[Block]) -> Optional[bool]:
    p = snap.prefs
    applicable, ok = 0, True
    for run in snap.meeting_runs():
        if run["minutes"] < p.meeting_run_threshold_min:
            continue
        end = run["end_min"]
        if end < snap.now_min or end + p.buffer_min > snap.day_end_min:
            continue
        applicable += 1
        hit = any(b.kind in RECOVERY_KINDS and not b.fixed and _dur(b) >= p.buffer_min
                  and end <= b.start_min <= end + p.buffer_min for b in blocks)
        ok = ok and hit
    return None if applicable == 0 else ok


def movement_check(snap: DailyContextSnapshot, blocks: List[Block]) -> Optional[bool]:
    p = snap.prefs
    if snap.day_end_min - max(snap.now_min, snap.day_start_min) < 180:
        return None
    return any(b.kind in MOVEMENT_KINDS and not b.fixed and not b.locked and _dur(b) >= p.movement_min for b in blocks)


def coverage(snap: DailyContextSnapshot, blocks: List[Block]) -> Optional[Dict]:
    urgent = [t for t in snap.tasks if t.urgent]
    if not urgent:
        return None
    covered = []
    for t in urgent:
        bl = sorted([b for b in blocks if b.task_id == t.id and not b.fixed and not b.locked], key=lambda b: b.start_min)
        total = sum(_dur(b) for b in bl)
        limit = to_min(t.deadline) if t.deadline else snap.day_end_min
        ok = (total >= t.est_minutes and all(_dur(b) >= MIN_COVER_BLOCK for b in bl)
              and (len(bl) <= 1 or all(_dur(b) >= MIN_SPLIT_CHUNK for b in bl)) and all(b.end_min <= limit for b in bl))
        covered.append(ok)
    return {"urgent": len(urgent), "covered": sum(covered), "rate": sum(covered) / len(urgent)}


def notification_response(snap: DailyContextSnapshot, blocks: List[Block]) -> Optional[bool]:
    if not any(n.urgency == "high" for n in snap.notifications):
        return None
    return any(b.kind == "reply" and not b.fixed and not b.locked and _dur(b) >= 10 for b in blocks)


def evaluate_plan(snap: DailyContextSnapshot, blocks: List[Block]) -> dict:
    issues = validate(snap, blocks)
    checks = {"lunch": lunch_check(snap, blocks), "buffer": buffer_check(snap, blocks),
              "movement": movement_check(snap, blocks), "notification": notification_response(snap, blocks)}
    applicable = [checks[k] for k in ("lunch", "buffer", "movement") if checks[k] is not None]
    cov = coverage(snap, blocks)
    return {
        "hard_violation": bool(issues),
        "n_violations": len(issues),
        "violation_codes": sorted({i.code for i in issues}),
        "wellbeing_checks": checks,
        "wellbeing_ok": (all(applicable) if applicable else None),
        "coverage": cov,
        "coverage_rate": cov["rate"] if cov else None,
        "n_blocks": len([b for b in blocks if not b.fixed]),
    }
