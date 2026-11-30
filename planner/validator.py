"""Deterministic schedule validator, deterministic fallback, and emergency greedy planner.

The validator is strictly a *checker* of HARD constraints. The fallback only drops, trims, or shifts existing
blocks; it never invents lunch/buffer blocks, so it cannot inflate well-being scores. The greedy planner is
used only when the model's output is unparseable (no blocks at all).
"""
from __future__ import annotations

from typing import List, Tuple

from .schemas import Block, DailyContextSnapshot, Issue, ModelBlock
from .timeutil import first_fit, overlaps, subtract, to_hhmm

MIN_USEFUL = 15


def _flex(b: Block) -> bool:
    return not (b.fixed or b.locked)


def validate(snapshot: DailyContextSnapshot, blocks: List[Block]) -> List[Issue]:
    issues: List[Issue] = []
    task_ids = {t.id for t in snapshot.tasks}
    locked_task_ids = {b.task_id for b in snapshot.locked_blocks if b.task_id}
    lo, hi, now = snapshot.day_start_min, snapshot.day_end_min, snapshot.now_min

    flex = [b for b in blocks if _flex(b)]
    for b in flex:
        if b.end_min <= b.start_min:
            issues.append(Issue(code="invalid_time_range", message=f"'{b.title}' ends ({b.end}) at or before it starts ({b.start}).", block_ids=[b.id]))
            continue
        if b.start_min < lo or b.end_min > hi:
            issues.append(Issue(code="outside_day_window", message=f"'{b.title}' {b.start}-{b.end} is outside {snapshot.prefs.day_start}-{snapshot.prefs.day_end}.", block_ids=[b.id]))
        if b.start_min < now:
            issues.append(Issue(code="past_block", message=f"'{b.title}' starts at {b.start}, before now ({snapshot.now}).", block_ids=[b.id]))
        if b.task_id and b.task_id not in task_ids and b.task_id not in locked_task_ids:
            issues.append(Issue(code="unknown_task", message=f"'{b.title}' references unknown task_id '{b.task_id}'.", block_ids=[b.id]))

    for i, a in enumerate(blocks):
        for b in blocks[i + 1:]:
            if not overlaps(a.start_min, a.end_min, b.start_min, b.end_min) or a.end_min <= a.start_min or b.end_min <= b.start_min:
                continue
            if not (_flex(a) or _flex(b)):
                continue  # meeting vs meeting / history: not our violation
            fixed_involved = a.fixed or b.fixed or a.locked or b.locked
            code = "calendar_collision" if fixed_involved else "overlap"
            issues.append(Issue(code=code, message=f"'{a.title}' ({a.start}-{a.end}) overlaps '{b.title}' ({b.start}-{b.end}).", block_ids=[a.id, b.id]))
    return issues


def issue_summary(issues: List[Issue]) -> str:
    if not issues:
        return "no violations"
    counts: dict = {}
    for i in issues:
        counts[i.code] = counts.get(i.code, 0) + 1
    return ", ".join(f"{v}x {k}" for k, v in sorted(counts.items()))


def deterministic_fallback(snapshot: DailyContextSnapshot, blocks: List[Block]) -> Tuple[List[Block], List[str]]:
    """Subtractive / shifting repair. Keeps meetings and locked history; never adds new blocks."""
    log: List[str] = []
    fixed = [b for b in blocks if not _flex(b)]
    floor = max(snapshot.now_min, snapshot.day_start_min)
    free = [(floor, snapshot.day_end_min)]
    for b in fixed:
        free = subtract(free, b.start_min, b.end_min)
    task_ids = {t.id for t in snapshot.tasks} | {b.task_id for b in snapshot.locked_blocks if b.task_id}
    kept: List[Block] = []
    for b in sorted([x for x in blocks if _flex(x)], key=lambda x: (x.start_min, x.end_min)):
        dur = b.end_min - b.start_min
        if dur <= 0:
            log.append(f"dropped '{b.title}': invalid time range")
            continue
        nb = b.model_copy()
        if nb.task_id and nb.task_id not in task_ids:
            log.append(f"cleared unknown task_id on '{b.title}'")
            nb.task_id = None
        want = max(b.start_min, floor)
        start = first_fit(free, dur, after=want)
        if start is not None:
            if start != b.start_min:
                log.append(f"shifted '{b.title}' {b.start}->{to_hhmm(start)}")
        else:
            best = None
            for a, c in free:
                s = max(a, want)
                if c - s >= MIN_USEFUL and (best is None or c - s > best[1] - best[0]):
                    best = (s, c)
            if best is None:
                log.append(f"dropped '{b.title}': no free time left")
                continue
            start, dur = best[0], min(dur, best[1] - best[0])
            log.append(f"trimmed '{b.title}' to {to_hhmm(start)}-{to_hhmm(start + dur)}")
        nb.start, nb.end = to_hhmm(start), to_hhmm(start + dur)
        free = subtract(free, start, start + dur)
        kept.append(nb)
    out = fixed + kept
    out.sort(key=lambda x: (x.start_min, x.end_min))
    for i, b in enumerate(out, 1):
        b.id = f"b{i:02d}"
    return out, log


def greedy_plan(snapshot: DailyContextSnapshot) -> List[ModelBlock]:
    """Emergency plan when the model produced nothing usable: tasks first-fit by priority/deadline. No well-being logic."""
    free = snapshot.free_windows()
    out: List[ModelBlock] = []
    for t in sorted(snapshot.tasks, key=lambda t: (t.priority, t.deadline or "99:99")):
        dur = t.est_minutes
        s = first_fit(free, dur)
        if s is None:
            continue
        out.append(ModelBlock(start=to_hhmm(s), end=to_hhmm(s + dur), title=t.title, kind="task", task_id=t.id,
                              reason="emergency deterministic plan"))
        free = subtract(free, s, s + dur)
    return out
