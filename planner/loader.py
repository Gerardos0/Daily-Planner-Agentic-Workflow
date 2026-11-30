"""Load a fixture day directory (calendar.json|ics, tasks.json, emails.json, notifications.json, meta.json)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .config import Settings
from .connectors.base import SimulatedTimeout, gather
from .connectors.fixtures import (CompositeConnector, IcsCalendarConnector, JsonListConnector, JsonlFeedConnector)
from .schemas import CalendarEvent, DailyContextSnapshot, Email, Notification, Task
from .snapshot import build_snapshot
from .timeutil import to_min


def load_meta(day_dir: Path) -> dict:
    return json.loads((Path(day_dir) / "meta.json").read_text(encoding="utf-8"))


def load_day(day_dir, settings: Optional[Settings] = None, mode: str = "balanced",
             simulate_timeout: Optional[str] = None, live_feed: Optional[Path] = None,
             now_override: Optional[str] = None) -> DailyContextSnapshot:
    settings = settings or Settings()
    d = Path(day_dir)
    meta = load_meta(d)
    now = now_override or meta["now"]

    if (d / "calendar.ics").exists():
        cal = IcsCalendarConnector(d / "calendar.ics")
    else:
        cal = JsonListConnector("calendar", d / "calendar.json", CalendarEvent)
    notif_parts = [JsonListConnector("notifications", d / "notifications.json", Notification)]
    if live_feed:
        notif_parts.append(JsonlFeedConnector("notifications", Path(live_feed), Notification))
    connectors = {
        "calendar": cal,
        "tasks": JsonListConnector("tasks", d / "tasks.json", Task),
        "email": JsonListConnector("email", d / "emails.json", Email),
        "notifications": CompositeConnector("notifications", notif_parts),
    }
    if simulate_timeout:
        key = {"gmail": "email", "teams": "notifications", "instagram": "notifications"}.get(simulate_timeout, simulate_timeout)
        if key not in connectors:
            raise ValueError(f"unknown connector {simulate_timeout!r}; choose from {list(connectors)}")
        connectors[key] = SimulatedTimeout(connectors[key])
    gathered, warnings = gather(connectors, meta["date"], to_min(now), settings.connector_timeout_s)
    return build_snapshot(meta["date"], now, gathered, warnings, mode=mode, day_id=meta.get("id", d.name))
