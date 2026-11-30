"""Generate the 12 benchmark days (+ the scripted demo day). Hand-specified, deterministic, feasibility-checked.

Ground-truth constraints are implicit and programmatic (see planner/metrics.py): lunch window, post-meeting buffers,
movement, urgent-task coverage, urgent-notification response. Labels are fixed by this file BEFORE any condition runs.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from planner.timeutil import first_fit, free_windows, to_min  # noqa: E402

DATE = "2026-12-01"


def ts(now: str, minutes_ago: int) -> str:
    h, m = divmod(max(0, to_min(now) - minutes_ago), 60)
    return f"{DATE}T{h:02d}:{m:02d}:00"


def day(id, category, now, desc, meetings, tasks, emails=(), notifs=()):
    cal = [{"id": f"m{i}", "title": t, "start": s, "end": e} for i, (s, e, t) in enumerate(meetings, 1)]
    tk = [{"id": f"t{i}", "title": t, "priority": p, "est_minutes": d, "deadline": dl, "notes": ""}
          for i, (t, p, d, dl) in enumerate(tasks, 1)]
    em = [{"id": f"e{i}", "sender": s, "subject": sub, "snippet": sn, "timestamp": ts(now, ago), "important": imp}
          for i, (s, sub, sn, ago, imp) in enumerate(emails, 1)]
    nt = [{"id": f"n{i}", "source": src, "sender": s, "urgency": u, "timestamp": ts(now, ago), "summary": sm}
          for i, (src, s, u, ago, sm) in enumerate(notifs, 1)]
    return {"meta": {"id": id, "category": category, "date": DATE, "now": now, "description": desc},
            "calendar": cal, "tasks": tk, "emails": em, "notifications": nt}


EM = [("Dr. Rivera", "Quick question on chapter 3", "Can you send the revised figures when you get a chance?", 300, True),
      ("Registrar", "Form reminder", "Your enrollment form is due next week.", 700, False),
      ("Lab list", "Seminar Friday", "Pizza provided. RSVP by Thursday.", 900, False),
      ("Teammate Sam", "Draft comments", "Left a few comments in the shared draft.", 120, True)]
NT_LOW = [("instagram", "campus_events", "low", 90, "New story from campus_events"),
          ("teams", "Group chat", "low", 150, "Lunch plans anyone?")]

DAYS = [
    day("normal_1", "normal", "08:30", "Light day, two meetings.",
        [("09:30", "10:00", "Team standup"), ("13:00", "14:00", "Advisor meeting")],
        [("Draft literature review section", 2, 90, None), ("Grade 10 quizzes", 3, 60, None),
         ("Fill out registrar forms", 3, 20, None), ("Prepare slides for Thursday", 2, 60, None)], EM, NT_LOW),
    day("normal_2", "normal", "08:00", "Two meetings, balanced tasks.",
        [("10:00", "11:00", "Project sync"), ("14:30", "15:30", "Reading group")],
        [("Write methods section", 2, 90, None), ("Respond to reviewer comments", 2, 45, None),
         ("Update project board", 3, 20, None), ("Plan next week", 3, 30, None)], EM[:3], NT_LOW),
    day("normal_3", "normal", "08:45", "One soft deadline, light meetings.",
        [("11:00", "11:30", "Quick sync"), ("15:00", "16:00", "Workshop")],
        [("Finish assignment 4", 2, 90, "17:00"), ("Read two papers", 3, 60, None), ("Clean dataset", 2, 45, None)], EM, NT_LOW),
    day("crunch_1", "meeting_crunch", "08:00", "Three back-to-back meetings (3h run) then an afternoon block.",
        [("09:00", "10:00", "Sprint review"), ("10:00", "11:00", "Design sync"), ("11:00", "12:00", "Client call"),
         ("13:00", "14:30", "Capstone workshop"), ("14:30", "15:30", "Retro")],
        [("Send client summary", 1, 45, "17:00"), ("Review pull requests", 2, 45, None), ("Update roadmap", 3, 30, None),
         ("Expense report", 3, 20, None)], EM, NT_LOW),
    day("crunch_2", "meeting_crunch", "08:30", "Two long meeting runs separated by lunch.",
        [("09:00", "10:30", "Planning"), ("10:30", "11:30", "Budget review"), ("11:30", "12:30", "Vendor call"),
         ("13:30", "15:00", "Steering committee"), ("15:00", "16:30", "Workshop")],
        [("Prepare board update", 1, 45, "18:00"), ("Reply to vendor", 2, 20, None), ("Triage backlog", 3, 30, None)], EM, NT_LOW),
    day("crunch_3", "meeting_crunch", "09:00", "Seven hours of meetings, tiny gaps.",
        [("09:30", "10:30", "Kickoff"), ("10:30", "12:00", "Training"), ("12:00", "13:00", "Team lunch meeting"),
         ("14:00", "15:00", "Customer demo"), ("15:00", "16:30", "Roadmap workshop"), ("16:30", "17:30", "All-hands")],
        [("Send demo follow-up", 1, 30, "18:00"), ("Check on build", 3, 15, None)], EM[:2], NT_LOW),
    day("disruption_1", "mid_day_disruption", "14:10", "Urgent Teams @mention at 14:08 after a heavy morning.",
        [("09:30", "10:30", "Standup + planning"), ("10:30", "11:30", "Design review"), ("14:30", "15:30", "Advisor sync"),
         ("16:00", "17:00", "Team review")],
        [("Revise project timeline for client", 1, 45, "17:30"), ("Write status update", 2, 30, None), ("Review notes", 3, 20, None)],
        EM[:2], [("teams", "Client PM", "high", 2, "@you urgent: client needs the revised timeline today, can you confirm?"),
                 ("instagram", "campus_events", "low", 60, "New post"), ("teams", "Group chat", "low", 90, "Thanks all")]),
    day("disruption_2", "mid_day_disruption", "13:45", "Production bug mention right before a long afternoon block.",
        [("09:00", "10:00", "Sprint review"), ("10:00", "11:00", "Planning"), ("11:00", "12:00", "Client call"),
         ("14:00", "15:00", "Release sync"), ("15:00", "16:00", "Postmortem")],
        [("Investigate flaky test", 1, 45, "18:00"), ("Reply to release thread", 2, 20, None)], EM[:2],
        [("teams", "Release manager", "high", 5, "@you blocking release: prod bug needs a decision now"),
         ("instagram", "friend", "low", 40, "sent you a reel")]),
    day("disruption_3", "mid_day_disruption", "15:20", "Late-afternoon urgent ask with little time left.",
        [("09:30", "11:30", "Workshop"), ("13:00", "14:00", "Lab meeting"), ("15:45", "16:45", "Team review")],
        [("Finalize slide deck", 1, 40, "18:00"), ("Send meeting notes", 3, 20, None)], EM[:1],
        [("teams", "Prof. Lee", "high", 3, "@you urgent: need the dataset link today ASAP"),
         ("instagram", "campus_events", "low", 30, "New story")]),
    day("deadline_1", "deadline", "08:30", "Two hard deadlines in one day.",
        [("10:00", "10:30", "Standup"), ("14:00", "15:00", "Advisor meeting")],
        [("Submit conference report", 1, 120, "12:00"), ("Finish grant budget", 1, 90, "16:30"), ("Email advisor", 3, 15, None)],
        EM, NT_LOW),
    day("deadline_2", "deadline", "09:00", "Large writing deadline plus a review.",
        [("11:00", "12:00", "Seminar"), ("15:00", "16:00", "Office hours")],
        [("Write exam draft", 1, 150, "17:00"), ("Review thesis chapter", 1, 60, "14:00"), ("Clean inbox", 3, 20, None)], EM, NT_LOW),
    day("deadline_3", "deadline", "08:00", "Paper camera-ready plus rebuttal.",
        [("09:30", "10:30", "Group meeting"), ("10:30", "11:30", "1:1"), ("13:30", "14:30", "Panel")],
        [("Camera-ready paper", 1, 120, "15:00"), ("Draft rebuttal", 1, 90, "17:00"), ("Email advisor", 2, 15, None)], EM, NT_LOW),
]

DEMO = day("demo_disruption", "demo", "08:00", "Scripted video scenario: heavy meeting day, urgent Teams mention arrives at 14:10.",
           [("09:30", "10:30", "Sprint review"), ("10:30", "11:30", "Design sync"), ("11:30", "12:30", "Client call"),
            ("13:00", "15:00", "Capstone workshop")],
           [("Revise timeline for client", 1, 45, "17:30"), ("Write capstone README", 2, 60, None),
            ("Review pull requests", 2, 45, None), ("Update expense sheet", 3, 20, None)], EM, NT_LOW)
DEMO_NOTIFICATION = {"id": "live1", "source": "teams", "sender": "Client PM", "urgency": "high",
                     "timestamp": f"{DATE}T14:10:00", "summary": "@you urgent: client needs the revised timeline today, can you confirm?"}


def _check_feasible(d):
    m = d["meta"]
    now = to_min(m["now"])
    busy = [(to_min(e["start"]), to_min(e["end"])) for e in d["calendar"]]
    free = free_windows(busy, max(now, 480), 1080)
    need = sum(t["est_minutes"] for t in d["tasks"] if t["priority"] == 1 or t["deadline"])
    total_free = sum(b - a for a, b in free)
    assert total_free >= need + 60, f"{m['id']}: only {total_free} free min for {need} urgent min"
    ls = max(now, to_min("11:30"))
    if now <= to_min("14:00") - 30:
        assert first_fit(free_windows(busy, ls, to_min("14:00")), 30) is not None, f"{m['id']}: no lunch gap"


def write_day(d, base: Path):
    out = base / d["meta"]["id"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "meta.json").write_text(json.dumps(d["meta"], indent=2))
    for k, fn in (("calendar", "calendar.json"), ("tasks", "tasks.json"), ("emails", "emails.json"), ("notifications", "notifications.json")):
        (out / fn).write_text(json.dumps(d[k], indent=2))


def main():
    for d in DAYS + [DEMO]:
        _check_feasible(d)
    for d in DAYS:
        write_day(d, ROOT / "data" / "days")
    write_day(DEMO, ROOT / "data" / "demo")
    (ROOT / "data" / "demo" / "disruption_notification.json").write_text(json.dumps(DEMO_NOTIFICATION, indent=2))
    print(f"wrote {len(DAYS)} benchmark days to data/days and the demo day to data/demo")


if __name__ == "__main__":
    main()
