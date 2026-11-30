"""Deterministic preprocessing: filter, rank, truncate, and compress raw inputs into a DailyContextSnapshot."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from .schemas import Block, DailyContextSnapshot, Preferences, parse_iso
from .timeutil import to_min

URG_RANK = {"high": 3, "medium": 2, "low": 1}
MAX_EMAILS, MAX_NOTIFS = 15, 10


def build_snapshot(date: str, now: str, gathered: Dict[str, list], warnings: List[str], mode: str = "balanced",
                   prefs: Optional[Preferences] = None, day_id: str = "",
                   locked_blocks: Optional[List[Block]] = None) -> DailyContextSnapshot:
    prefs = prefs or Preferences()
    now_dt = datetime.fromisoformat(f"{date}T{now}:00")

    emails = []
    for m in gathered.get("email", []):
        try:
            age = now_dt - parse_iso(m.timestamp)
        except ValueError:
            continue
        if timedelta(0) <= age <= timedelta(hours=24):
            emails.append((m, age))
    emails.sort(key=lambda x: (not x[0].important, x[1]))
    emails_out = []
    for m, _ in emails[:MAX_EMAILS]:
        emails_out.append(m.model_copy(update={"snippet": m.snippet[:120], "subject": m.subject[:80]}))

    notifs = []
    for n in gathered.get("notifications", []):
        try:
            age = now_dt - parse_iso(n.timestamp)
        except ValueError:
            continue
        if timedelta(0) <= age <= timedelta(hours=8):
            notifs.append((n, age))
    notifs.sort(key=lambda x: (-URG_RANK[x[0].urgency], x[1]))
    notifs_out = [n.model_copy(update={"summary": n.summary[:140]}) for n, _ in notifs[:MAX_NOTIFS]]

    tasks = [t for t in gathered.get("tasks", []) if t.est_minutes > 0]
    tasks.sort(key=lambda t: (t.priority, t.deadline or "99:99"))

    cal = sorted(gathered.get("calendar", []), key=lambda e: e.start_min)
    return DailyContextSnapshot(day_id=day_id, date=date, now=now, mode=mode, prefs=prefs, calendar=cal, tasks=tasks,
                                emails=emails_out, notifications=notifs_out, warnings=list(warnings),
                                locked_blocks=locked_blocks or [])
