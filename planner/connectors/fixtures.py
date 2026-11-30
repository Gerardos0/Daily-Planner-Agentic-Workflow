"""Fixture-file connectors (core path): JSON / ICS / JSONL. Fully reproducible, no credentials."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Type

from pydantic import BaseModel

from ..schemas import CalendarEvent, Email, Notification, Task
from .base import Connector


class JsonListConnector(Connector):
    def __init__(self, name: str, path: Path, model: Type[BaseModel]):
        self.name, self.path, self.model = name, Path(path), model

    def fetch(self, date: str, now_min: int) -> list:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return [self.model.model_validate(item) for item in data]


class JsonlFeedConnector(Connector):
    """Reads newline-delimited JSON (the live notification feed written by the adapter)."""

    def __init__(self, name: str, path: Path, model: Type[BaseModel]):
        self.name, self.path, self.model = name, Path(path), model

    def fetch(self, date: str, now_min: int) -> list:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(self.model.model_validate(json.loads(line)))
        return out


class CompositeConnector(Connector):
    def __init__(self, name: str, parts: List[Connector]):
        self.name, self.parts = name, parts

    def fetch(self, date, now_min):
        out: list = []
        for p in self.parts:
            out.extend(p.fetch(date, now_min))
        return out


def parse_ics(text: str, date: str) -> List[CalendarEvent]:
    """Minimal VEVENT parser (DTSTART/DTEND/SUMMARY/UID) for a single day."""
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold
    want = date.replace("-", "")
    events, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            s, e = cur.get("DTSTART", ""), cur.get("DTEND", "")
            if s[:8] == want and len(s) >= 13 and len(e) >= 13:
                events.append(CalendarEvent(id=cur.get("UID", f"ics{len(events)}"), title=cur.get("SUMMARY", "Meeting"),
                                            start=f"{s[9:11]}:{s[11:13]}", end=f"{e[9:11]}:{e[11:13]}"))
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            cur[key.split(";")[0]] = val
    return events


class IcsCalendarConnector(Connector):
    name = "calendar"

    def __init__(self, path: Path):
        self.path = Path(path)

    def fetch(self, date, now_min):
        return parse_ics(self.path.read_text(encoding="utf-8"), date)
