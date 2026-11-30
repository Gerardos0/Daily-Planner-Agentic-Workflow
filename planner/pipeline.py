"""End-to-end orchestration: generate -> validate -> repair (LLM, then deterministic fallback) -> PlanResult.
Also the mid-day replan and the schedule diff."""
from __future__ import annotations

import time
from typing import List, Optional, Tuple

from .agents import Cancelled, _checkpoint, generate_council, generate_single_prompt, llm_repair
from .assemble import assemble, flexible
from .config import Settings
from .llm import LLMClient
from .schemas import (Block, DailyContextSnapshot, Issue, Notification, PlanResult, RawPlan)
from .timeutil import to_hhmm
from .validator import deterministic_fallback, greedy_plan, issue_summary, validate


def finalize(snapshot: DailyContextSnapshot, raw: RawPlan, llm: Optional[LLMClient], settings: Settings,
             seed: Optional[int] = None, use_repair: bool = True, use_llm_repair: bool = True,
             on_event=None, cancel_event=None) -> PlanResult:
    """Validate a raw plan. If use_repair, run up to N LLM repair passes, then the deterministic fallback.
    With use_repair=False this only measures (conditions A and C)."""
    _checkpoint(cancel_event, on_event, "Checking", .72)
    t0 = time.perf_counter()
    res = PlanResult(mode=raw.mode, decisions=list(raw.decisions), proposals=list(raw.proposals),
                     warnings=list(snapshot.warnings) + list(raw.warnings), llm_calls=raw.llm_calls,
                     generation_runtime_s=raw.runtime_s)
    model_blocks = list(raw.blocks)
    blocks = assemble(snapshot, model_blocks)
    issues = validate(snapshot, blocks)
    if raw.parse_failed:
        issues.insert(0, Issue(code="format_error", message="model output could not be parsed as the required JSON."))
    res.issues_before = list(issues)

    if not use_repair:
        res.blocks, res.issues_after = blocks, issues
        return res

    if raw.parse_failed:
        model_blocks = greedy_plan(snapshot)
        blocks = assemble(snapshot, model_blocks)
        res.fallback_used = True
        res.fallback_log.append("model output unparseable; built emergency deterministic task plan (no well-being logic)")
        issues = validate(snapshot, blocks)
    elif use_llm_repair and llm is not None:
        while issues and res.repair_passes < settings.max_repair_passes:
            _checkpoint(cancel_event, on_event, "Repairing", .8 + .1 * res.repair_passes)
            res.repair_passes += 1
            fixed, log = llm_repair(snapshot, blocks, issues, llm, settings, seed)
            res.llm_calls += len(log)
            if fixed is None:
                res.repair_log.append(f"pass {res.repair_passes}: repair reply unusable; ({issue_summary(issues)} remain)")
                continue
            blocks = assemble(snapshot, fixed)
            new_issues = validate(snapshot, blocks)
            res.repair_log.append(f"pass {res.repair_passes}: {issue_summary(issues)} -> {issue_summary(new_issues)}")
            issues = new_issues

    if issues:
        blocks, log = deterministic_fallback(snapshot, blocks)
        res.fallback_used = True
        res.fallback_log += log
        issues = validate(snapshot, blocks)
    res.blocks, res.issues_after = blocks, issues
    res.repair_runtime_s = time.perf_counter() - t0
    return res


def plan_day(snapshot: DailyContextSnapshot, llm: LLMClient, settings: Settings, seed: Optional[int] = None,
             use_repair: bool = True, on_event=None, cancel_event=None) -> PlanResult:
    raw = generate_council(snapshot, llm, settings, seed, on_event=on_event, cancel_event=cancel_event)
    return finalize(snapshot, raw, llm, settings, seed, use_repair=use_repair,
                    on_event=on_event, cancel_event=cancel_event)


def baseline_plan(snapshot: DailyContextSnapshot, llm: LLMClient, settings: Settings, seed: Optional[int] = None,
                  use_repair: bool = False) -> PlanResult:
    raw = generate_single_prompt(snapshot, llm, settings, seed)
    return finalize(snapshot, raw, llm, settings, seed, use_repair=use_repair)


# ------------------------------------------------------------------ replan + diff
def make_replan_snapshot(prev: DailyContextSnapshot, prev_plan: PlanResult, new_now: str,
                         new_notifications: List[Notification], mode: Optional[str] = None,
                         completed_block_ids=None, meeting_actual_ends=None, request: str = "",
                         assume_elapsed_complete: bool = True, completed_task_ids=None) -> DailyContextSnapshot:
    """Lock everything that already happened, shrink tasks by work already done, add the new notifications."""
    from .timeutil import to_min
    now = to_min(new_now)
    completed_block_ids = set(completed_block_ids or [])
    completed_task_ids = set(completed_task_ids or [])
    meeting_actual_ends = meeting_actual_ends or {}
    locked: List[Block] = []
    for b in prev_plan.blocks:
        if b.fixed:
            continue
        if b.id in completed_block_ids:
            duration = next((t.est_minutes for t in prev.tasks if b.task_id and t.id == b.task_id), max(0, b.duration))
            start = max(0, now - duration)
            locked.append(b.model_copy(update={"start": to_hhmm(start), "end": new_now, "locked": True}))
        elif b.task_id in completed_task_ids:
            continue
        elif b.locked:
            locked.append(b.model_copy(update={"locked": True}))
        elif b.end_min <= now:
            if assume_elapsed_complete:
                locked.append(b.model_copy(update={"locked": True}))
        elif b.start_min < now:  # in progress: keep the part that already happened
            locked.append(b.model_copy(update={"end": to_hhmm(now), "locked": True}))
    done = {}
    for b in locked:
        if b.task_id:
            done[b.task_id] = done.get(b.task_id, 0) + (b.end_min - b.start_min)
    tasks = []
    for t in prev.tasks:
        if t.id in completed_task_ids:
            continue
        left = t.est_minutes - done.get(t.id, 0)
        if left > 0:
            tasks.append(t.model_copy(update={"est_minutes": left}))
    have = {n.id for n in prev.notifications}
    notifs = list(prev.notifications) + [n for n in new_notifications if n.id not in have]
    calendar = [ev.model_copy(update={"end": meeting_actual_ends[ev.id]}) if ev.id in meeting_actual_ends else ev
                for ev in prev.calendar]
    warnings = list(prev.warnings)
    return prev.model_copy(update={"now": new_now, "tasks": tasks, "notifications": notifs, "locked_blocks": locked,
                                   "calendar": calendar, "warnings": warnings, "mode": mode or prev.mode,
                                   "user_request": request.strip() or prev.user_request})


def replan(prev: DailyContextSnapshot, prev_plan: PlanResult, new_now: str, new_notifications: List[Notification],
           llm: LLMClient, settings: Settings, seed: Optional[int] = None, mode: Optional[str] = None,
           on_event=None, cancel_event=None, request: str = "", completed_block_ids=None, meeting_actual_ends=None,
           assume_elapsed_complete: bool = True, completed_task_ids=None
           ) -> Tuple[DailyContextSnapshot, PlanResult, dict]:
    snap2 = make_replan_snapshot(prev, prev_plan, new_now, new_notifications, mode, completed_block_ids,
                                 meeting_actual_ends, request, assume_elapsed_complete, completed_task_ids)
    plan2 = plan_day(snap2, llm, settings, seed, on_event=on_event, cancel_event=cancel_event)
    return snap2, plan2, diff_plans(prev_plan.blocks, plan2.blocks, snap2.now_min)


def _key(b: Block):
    return (b.kind, b.task_id or b.title.lower())


def diff_plans(old: List[Block], new: List[Block], now_min: int = 0) -> dict:
    """Compare the still-changeable (future, non-meeting, non-locked) parts of two plans."""
    def future(blocks):
        return [b for b in blocks if not (b.fixed or b.locked) and b.end_min > now_min]

    old_f, new_f = future(old), future(new)
    pool = {}
    for b in old_f:
        pool.setdefault(_key(b), []).append(b)
    added, moved, same = [], [], []
    for b in new_f:
        cands = pool.get(_key(b), [])
        if not cands:
            added.append(b)
            continue
        o = cands.pop(0)
        (same if (o.start, o.end) == (b.start, b.end) else moved).append((o, b))
    removed = [b for lst in pool.values() for b in lst]
    return {"added": added, "removed": removed, "moved": moved, "unchanged": same}
