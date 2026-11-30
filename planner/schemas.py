"""Pydantic schemas: connector inputs, the DailyContextSnapshot, agent outputs, plan results."""
from __future__ import annotations

import json
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .timeutil import free_windows, normalize_hhmm, to_hhmm, to_min

BlockKind = Literal["meeting", "focus", "task", "admin", "reply", "lunch", "break", "buffer", "exercise", "wrap_up"]
KINDS = ("meeting", "focus", "task", "admin", "reply", "lunch", "break", "buffer", "exercise", "wrap_up")
RECOVERY_KINDS = ("buffer", "break", "lunch", "exercise")
MOVEMENT_KINDS = ("break", "exercise")

_KIND_ALIASES = {
    "meal": "lunch", "eat": "lunch", "movement": "break", "walk": "break", "stretch": "break",
    "workout": "exercise", "rest": "buffer", "decompression": "buffer", "recovery": "buffer",
    "deep_work": "focus", "deepwork": "focus", "email": "admin", "emails": "admin", "messages": "admin",
    "response": "reply", "respond": "reply", "wrap-up": "wrap_up", "wrapup": "wrap_up",
}


# ---------------------------------------------------------------- connector payloads
class CalendarEvent(BaseModel):
    id: str
    title: str
    start: str
    end: str

    @field_validator("start", "end", mode="before")
    @classmethod
    def _t(cls, v):
        return normalize_hhmm(v)

    @property
    def start_min(self) -> int:
        return to_min(self.start)

    @property
    def end_min(self) -> int:
        return to_min(self.end)


class Task(BaseModel):
    id: str
    title: str
    priority: int = Field(2, ge=1, le=3)  # 1 = highest
    est_minutes: int = Field(30, ge=0)
    deadline: Optional[str] = None  # HH:MM today
    notes: str = ""

    @field_validator("deadline", mode="before")
    @classmethod
    def _d(cls, v):
        return normalize_hhmm(v) if v not in (None, "") else None

    @property
    def urgent(self) -> bool:
        return self.priority == 1 or self.deadline is not None


class Email(BaseModel):
    id: str
    sender: str
    subject: str
    snippet: str = ""
    timestamp: str  # ISO 8601
    important: bool = False


class Notification(BaseModel):
    id: str
    source: Literal["teams", "instagram"]
    sender: str
    urgency: Literal["low", "medium", "high"] = "low"
    timestamp: str  # ISO 8601
    summary: str


# ---------------------------------------------------------------- blocks
def _coerce_kind(v):
    v = str(v).strip().lower()
    v = _KIND_ALIASES.get(v, v)
    return v if v in KINDS else "task"


class ModelBlock(BaseModel):
    """What an LLM is asked to emit. Lenient on cosmetic issues, strict on structure."""
    start: str
    end: str
    title: str
    kind: BlockKind = "task"
    task_id: Optional[str] = None
    reason: str = ""

    @field_validator("start", "end", mode="before")
    @classmethod
    def _t(cls, v):
        return normalize_hhmm(v)

    @field_validator("kind", mode="before")
    @classmethod
    def _k(cls, v):
        return _coerce_kind(v)

    @field_validator("task_id", mode="before")
    @classmethod
    def _tid(cls, v):
        if v is None or str(v).strip().lower() in ("", "null", "none", "n/a"):
            return None
        return str(v)

    @property
    def start_min(self) -> int:
        return to_min(self.start)

    @property
    def end_min(self) -> int:
        return to_min(self.end)

    @property
    def duration(self) -> int:
        return self.end_min - self.start_min


class Block(ModelBlock):
    id: str = ""
    fixed: bool = False   # calendar meeting; immutable
    locked: bool = False  # already happened (replan history); immutable
    ref_id: Optional[str] = None
    persona: str = ""


# ---------------------------------------------------------------- agent outputs
class PersonaProposal(BaseModel):
    persona: str = ""
    proposed_blocks: List[ModelBlock] = Field(default_factory=list)
    priority_score: float = 5.0
    warnings: List[str] = Field(default_factory=list)
    non_negotiables: List[str] = Field(default_factory=list)

    @field_validator("priority_score", mode="before")
    @classmethod
    def _ps(cls, v):
        try:
            return max(0.0, min(10.0, float(v)))
        except (TypeError, ValueError):
            return 5.0


class Decision(BaseModel):
    topic: str
    chosen: str
    overruled: List[str] = Field(default_factory=list)
    rationale: str
    effect: str = ""


class OrchestratorOutput(BaseModel):
    blocks: List[ModelBlock] = Field(default_factory=list)
    decisions: List[Decision] = Field(default_factory=list)
    deferred_task_ids: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------- snapshot
class Preferences(BaseModel):
    day_start: str = "08:00"
    day_end: str = "18:00"
    lunch_start: str = "11:30"
    lunch_end: str = "14:00"
    lunch_min: int = 30
    buffer_min: int = 15
    meeting_run_threshold_min: int = 180
    movement_min: int = 10
    focus_block_min: int = 90
    min_block_min: int = 15
    max_blocks_per_persona: int = 5
    back_to_back_gap_min: int = 10


class DailyContextSnapshot(BaseModel):
    day_id: str = ""
    date: str
    now: str
    mode: str = "balanced"
    prefs: Preferences = Field(default_factory=Preferences)
    calendar: List[CalendarEvent] = Field(default_factory=list)
    tasks: List[Task] = Field(default_factory=list)
    emails: List[Email] = Field(default_factory=list)
    notifications: List[Notification] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    user_request: str = ""
    locked_blocks: List[Block] = Field(default_factory=list)

    @property
    def now_min(self) -> int:
        return to_min(self.now)

    @property
    def day_start_min(self) -> int:
        return to_min(self.prefs.day_start)

    @property
    def day_end_min(self) -> int:
        return to_min(self.prefs.day_end)

    def meeting_runs(self) -> list:
        """Consecutive meetings (gap <= back_to_back_gap_min) merged into runs."""
        evs = sorted(self.calendar, key=lambda e: e.start_min)
        runs: list = []
        for e in evs:
            if runs and e.start_min - runs[-1]["end_min"] <= self.prefs.back_to_back_gap_min:
                runs[-1]["end_min"] = max(runs[-1]["end_min"], e.end_min)
                runs[-1]["n"] += 1
            else:
                runs.append({"start_min": e.start_min, "end_min": e.end_min, "n": 1})
        for r in runs:
            r["minutes"] = r["end_min"] - r["start_min"]
        return runs

    def busy_intervals(self) -> list:
        iv = [(e.start_min, e.end_min) for e in self.calendar]
        iv += [(b.start_min, b.end_min) for b in self.locked_blocks]
        return iv

    def free_windows(self, min_len: int = 10) -> list:
        lo = max(self.now_min, self.day_start_min)
        return free_windows(self.busy_intervals(), lo, self.day_end_min, min_len)

    def model_view(self) -> dict:
        """Compact dict handed to the LLMs. Time math is pre-computed here."""
        p = self.prefs
        return {
            "date": self.date,
            "now": self.now,
            "mode": self.mode,
            "user_request": self.user_request,
            "day_window": [p.day_start, p.day_end],
            "prefs": {"lunch_window": [p.lunch_start, p.lunch_end], "lunch_min": p.lunch_min,
                      "buffer_min": p.buffer_min, "run_threshold_min": p.meeting_run_threshold_min,
                      "movement_min": p.movement_min, "focus_min": p.focus_block_min,
                      "max_blocks": p.max_blocks_per_persona},
            "meetings": [{"id": e.id, "title": e.title, "start": e.start, "end": e.end} for e in self.calendar],
            "meeting_runs": [{"start": to_hhmm(r["start_min"]), "end": to_hhmm(r["end_min"]), "minutes": r["minutes"]}
                             for r in self.meeting_runs()],
            "locked": [{"start": b.start, "end": b.end, "title": b.title} for b in self.locked_blocks],
            "free_windows": [{"start": to_hhmm(s), "end": to_hhmm(e), "minutes": e - s} for s, e in self.free_windows()],
            "tasks": [{"id": t.id, "title": t.title, "priority": t.priority, "est_minutes": t.est_minutes,
                       "deadline": t.deadline} for t in self.tasks],
            "emails": [{"id": m.id, "from": m.sender, "subject": m.subject, "snippet": m.snippet,
                        "important": m.important} for m in self.emails],
            "notifications": [{"id": n.id, "source": n.source, "from": n.sender, "urgency": n.urgency,
                               "at": n.timestamp[-8:-3] if len(n.timestamp) >= 16 else n.timestamp,
                               "summary": n.summary} for n in self.notifications],
            "warnings": self.warnings,
        }

    def model_json(self) -> str:
        return json.dumps(self.model_view(), separators=(",", ":"))


# ---------------------------------------------------------------- results
class Issue(BaseModel):
    code: str
    message: str
    block_ids: List[str] = Field(default_factory=list)


class RawPlan(BaseModel):
    """Output of a generation stage (single prompt or council) before validation/repair."""
    label: str = ""
    mode: str = "balanced"
    blocks: List[ModelBlock] = Field(default_factory=list)
    decisions: List[Decision] = Field(default_factory=list)
    proposals: List[PersonaProposal] = Field(default_factory=list)
    deferred_task_ids: List[str] = Field(default_factory=list)
    parse_failed: bool = False
    llm_calls: int = 0
    runtime_s: float = 0.0
    warnings: List[str] = Field(default_factory=list)
    call_log: List[dict] = Field(default_factory=list)


class PlanResult(BaseModel):
    mode: str = "balanced"
    blocks: List[Block] = Field(default_factory=list)
    decisions: List[Decision] = Field(default_factory=list)
    proposals: List[PersonaProposal] = Field(default_factory=list)
    issues_before: List[Issue] = Field(default_factory=list)
    issues_after: List[Issue] = Field(default_factory=list)
    repair_passes: int = 0
    fallback_used: bool = False
    fallback_log: List[str] = Field(default_factory=list)
    repair_log: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    llm_calls: int = 0
    generation_runtime_s: float = 0.0
    repair_runtime_s: float = 0.0

    @property
    def total_runtime_s(self) -> float:
        return self.generation_runtime_s + self.repair_runtime_s


def parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts)
