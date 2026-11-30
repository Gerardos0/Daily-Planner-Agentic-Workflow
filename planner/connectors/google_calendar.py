"""STRETCH: read-only Google Calendar connector (same interface as the fixture connectors).

Requires `pip install google-api-python-client google-auth` and an authorized-user token file created with the
calendar.readonly scope. Not used by the benchmark (fixtures are the reproducible path). Experimental.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from ..schemas import CalendarEvent
from .base import Connector

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


class GoogleCalendarConnector(Connector):
    name = "calendar"

    def __init__(self, token_path: str = "secrets/token.json", calendar_id: str = "primary"):
        self.token_path, self.calendar_id = token_path, calendar_id

    def fetch(self, date: str, now_min: int) -> list:
        from google.oauth2.credentials import Credentials  # type: ignore
        from googleapiclient.discovery import build  # type: ignore

        creds = Credentials.from_authorized_user_file(self.token_path, SCOPES)
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        day = datetime.fromisoformat(date)
        tmin = datetime.combine(day.date(), time.min).astimezone()
        tmax = tmin + timedelta(days=1)
        resp = svc.events().list(calendarId=self.calendar_id, timeMin=tmin.isoformat(), timeMax=tmax.isoformat(),
                                 singleEvents=True, orderBy="startTime").execute()
        out = []
        for ev in resp.get("items", []):
            s, e = ev.get("start", {}).get("dateTime"), ev.get("end", {}).get("dateTime")
            if not s or not e:  # skip all-day events
                continue
            s_loc, e_loc = datetime.fromisoformat(s).astimezone(), datetime.fromisoformat(e).astimezone()
            out.append(CalendarEvent(id=ev.get("id", "gcal"), title=ev.get("summary", "Busy"),
                                     start=s_loc.strftime("%H:%M"), end=e_loc.strftime("%H:%M")))
        return out
