"""Plain-text rendering: readable schedule, Trade-Off Log, and before/after diff (large-font friendly for video)."""
from __future__ import annotations

from typing import List

from .config import PERSONA_LABELS
from .schemas import Block, DailyContextSnapshot, PlanResult
from .validator import issue_summary

MARK = {"meeting": "MEET", "focus": "FOCUS", "task": "TASK", "admin": "ADMIN", "reply": "REPLY", "lunch": "LUNCH",
        "break": "BREAK", "buffer": "BUFFER", "exercise": "MOVE", "wrap_up": "WRAP"}


def _label(name: str) -> str:
    return PERSONA_LABELS.get(name, name)


def format_schedule(snap: DailyContextSnapshot, plan: PlanResult) -> str:
    lines = [f"DAILY PLAN  {snap.date}   now={snap.now}   mode={plan.mode}", "-" * 64]
    for b in plan.blocks:
        tag = MARK.get(b.kind, b.kind.upper())
        note = "(fixed)" if b.fixed else "(done)" if b.locked else ""
        lines.append(f"{b.start}-{b.end}  {tag:<7} {b.title} {note}".rstrip())
    lines.append("-" * 64)
    lines.append(f"LLM calls: {plan.llm_calls}   runtime: {plan.total_runtime_s:.1f}s "
                 f"(generate {plan.generation_runtime_s:.1f}s + repair {plan.repair_runtime_s:.1f}s)   "
                 f"repair passes: {plan.repair_passes}   fallback: {'yes' if plan.fallback_used else 'no'}")
    return "\n".join(lines)


def format_tradeoffs(plan: PlanResult) -> str:
    lines = ["TRADE-OFF LOG", "-" * 64]
    n = 0
    for d in plan.decisions:
        n += 1
        lines.append(f"{n}. {d.topic}")
        lines.append(f"   chosen: {d.chosen}")
        if d.overruled:
            lines.append(f"   overruled: {', '.join(_label(o) for o in d.overruled)}")
        lines.append(f"   why: {d.rationale}")
        if d.effect:
            lines.append(f"   effect: {d.effect}")
    if not plan.decisions:
        lines.append("(no conflicts needed arbitration)")
    for p in plan.proposals:
        for w in p.warnings:
            lines.append(f"warning [{_label(p.persona)}]: {w}")
    if plan.issues_before:
        lines.append(f"VALIDATOR: found {issue_summary(plan.issues_before)}")
        for i in plan.issues_before[:6]:
            lines.append(f"   - {i.message}")
        for r in plan.repair_log:
            lines.append(f"   repair {r}")
        for f in plan.fallback_log:
            lines.append(f"   fallback: {f}")
        lines.append(f"   after repair: {issue_summary(plan.issues_after)}")
    else:
        lines.append("VALIDATOR: schedule passed all hard-constraint checks on the first try")
    for w in plan.warnings:
        lines.append(f"WARNING: {w}")
    return "\n".join(lines)


def format_diff(diff: dict) -> str:
    lines = ["SCHEDULE DIFF (still-changeable part of the day)", "-" * 64]
    for o, n in diff["moved"]:
        lines.append(f"MOVED    {o.title}: {o.start}-{o.end}  ->  {n.start}-{n.end}")
    for b in diff["added"]:
        lines.append(f"ADDED    {b.title} ({b.kind}) {b.start}-{b.end}")
    for b in diff["removed"]:
        lines.append(f"REMOVED  {b.title} ({b.kind}) was {b.start}-{b.end}")
    if len(lines) == 2:
        lines.append("(no changes)")
    return "\n".join(lines)


def format_full(snap: DailyContextSnapshot, plan: PlanResult) -> str:
    return "\n\n".join([format_schedule(snap, plan), format_tradeoffs(plan)])
