"""Loopback-only HTTP API for the existing planner pipeline."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

import urllib.error
import urllib.request
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from planner.config import Settings
from planner.agents import Cancelled
from planner.llm import make_client
from planner.loader import load_day
from planner.pipeline import plan_day, replan
from planner.schemas import CalendarEvent, DailyContextSnapshot, Notification, PlanResult, Task
from planner.timeutil import normalize_hhmm, to_min

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).parent / "static"
UI_RESULTS = ROOT / "results" / "ui"
SETTINGS_FILE = Path(__file__).parent / "settings.json"
DAY_INPUTS_FILE = UI_RESULTS / "day_inputs.json"
app = FastAPI(title="Daily Planner", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
lock = threading.Lock()
jobs: dict[str, dict] = {}
plans: dict[str, dict] = {}
active_job: str | None = None
settings_data = {"backend": "mock", "model": "qwen2.5:7b-instruct", "seed": 42}
if SETTINGS_FILE.exists():
    try:
        settings_data.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        pass


def _save_plan(pid, snapshot, plan, data):
    plans[pid] = {"snapshot": snapshot, "plan": plan, "data": data}
    UI_RESULTS.mkdir(parents=True, exist_ok=True)
    (UI_RESULTS / f"{pid}.json").write_text(json.dumps({"result": data,
        "snapshot": snapshot.model_dump(mode="json"), "plan": plan.model_dump(mode="json")}, indent=2), encoding="utf-8")


class PlanRequest(BaseModel):
    day: str
    mode: str = "balanced"
    backend: str = "mock"
    model: str | None = None
    seed: int = 42


class ReplanRequest(BaseModel):
    plan_id: str
    now: str | None = None
    notification: dict | None = None
    mode: str = "balanced"
    request: str = ""
    completed_block_ids: list[str] = []
    completed_task_ids: list[str] = []
    meeting_actual_ends: dict[str, str] = {}


class AddTaskRequest(BaseModel):
    title: str
    est_minutes: int = 30
    priority: int = 2
    deadline: str | None = None


class AddMeetingRequest(BaseModel):
    title: str
    start: str
    end: str


class BenchmarkRequest(BaseModel):
    days: str = "pilot"
    backend: str = "mock"
    model: str | None = None


def _plain(obj):
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def _day_inputs():
    if not DAY_INPUTS_FILE.exists():
        return {}
    try:
        return json.loads(DAY_INPUTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_snapshot(day_id, mode="balanced"):
    snap = load_day(_day_dir(day_id), Settings(), mode)
    extra = _day_inputs().get(day_id, {})
    tasks = [Task.model_validate(x) for x in extra.get("tasks", [])]
    meetings = [CalendarEvent.model_validate(x) for x in extra.get("meetings", [])]
    return snap.model_copy(update={"tasks": snap.tasks + tasks, "calendar": snap.calendar + meetings})


def _save_day_input(day_id, kind, record):
    data = _day_inputs()
    data.setdefault(day_id, {"tasks": [], "meetings": []})[kind].append(record)
    UI_RESULTS.mkdir(parents=True, exist_ok=True)
    DAY_INPUTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data[day_id]


def _start_job(kind, fn):
    global active_job
    with lock:
        if active_job:
            raise HTTPException(409, "Another planner job is already running")
        jid = str(uuid.uuid4())
        job = {"id": jid, "state": "queued", "stage": "Queued", "progress": 0, "elapsed_s": 0,
               "created": time.monotonic(), "result": None, "error": None, "cancel_event": threading.Event()}
        jobs[jid] = job
        active_job = jid

    def run():
        global active_job
        job["state"] = "running"
        job["stage"] = kind.title()
        def on_event(stage, progress):
            job["stage"], job["progress"] = stage, progress
        try:
            result = fn(on_event, job["cancel_event"])
            job["result"] = result
            job["progress"] = 1
            job["state"] = "done"
            job["stage"] = "Done"
        except Exception as exc:  # expose a concise, actionable error to the local UI
            job["state"] = "cancelled" if isinstance(exc, Cancelled) else "failed"
            job["error"] = None if isinstance(exc, Cancelled) else (str(exc).splitlines()[0] or exc.__class__.__name__)
        finally:
            job["elapsed_s"] = round(time.monotonic() - job["created"], 2)
            with lock:
                active_job = None
    threading.Thread(target=run, daemon=True).start()
    return {"job_id": jid}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def status():
    s = Settings()
    models, ok = [], False
    try:
        req = urllib.request.Request(s.host.rstrip("/") + "/api/tags")
        with urllib.request.urlopen(req, timeout=1.5) as response:
            models = [m["name"] for m in json.loads(response.read()).get("models", [])]
        ok = True
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        pass
    return {"ollama_ok": ok, "models": models, "version": "0.1.0"}


@app.get("/api/days")
def days():
    result = []
    category_labels = {"meeting_crunch": "Meeting crunch", "mid_day_disruption": "Midday disruption",
                       "deadline": "Deadline", "normal": "Normal day"}
    for d in sorted((ROOT / "data" / "days").iterdir()):
        if d.is_dir() and (d / "meta.json").exists():
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            category = meta.get("category", "scenario")
            sample_num = d.name.rsplit("_", 1)[-1] if d.name.rsplit("_", 1)[-1].isdigit() else "1"
            description = meta.get("description", "")
            result.append({"id": d.name, "label": f"Sample {sample_num} · {description}",
                           "category": category, "category_label": category_labels.get(category, category.replace("_", " ").title()),
                           "description": description, "now": meta.get("now", "08:00")})
    demo = ROOT / "data" / "demo" / "demo_disruption"
    if (demo / "meta.json").exists():
        m = json.loads((demo / "meta.json").read_text(encoding="utf-8"))
        result.insert(0, {"id": "demo_disruption", "label": "Replanning demo", "category": "demo",
                          "category_label": "Demo", "description": m.get("description", "Disruption and replanning example"),
                          "now": m.get("now", "08:00")})
    return result


def _day_dir(day_id):
    candidate = ROOT / "data" / "days" / day_id
    if not candidate.is_dir():
        candidate = ROOT / "data" / "demo" / day_id
    if not candidate.is_dir() or not (candidate / "meta.json").exists():
        raise HTTPException(404, "Day not found")
    return candidate


@app.get("/api/days/{day_id}")
def day(day_id: str):
    snap = _load_snapshot(day_id)
    return {"date": snap.date, "now": snap.now, "meetings": _plain(snap.calendar),
            "tasks": _plain(snap.tasks), "emails": _plain(snap.emails),
            "notifications": _plain(snap.notifications)}


@app.post("/api/days/{day_id}/tasks")
def add_task(day_id: str, payload: AddTaskRequest):
    _day_dir(day_id)
    if not payload.title.strip():
        raise HTTPException(422, "Task title is required")
    if payload.est_minutes < 1:
        raise HTTPException(422, "Task duration must be at least 1 minute")
    if payload.priority not in (1, 2, 3):
        raise HTTPException(422, "Priority must be 1, 2, or 3")
    task = Task(id=f"ui-task-{uuid.uuid4().hex[:10]}", title=payload.title.strip(),
                est_minutes=payload.est_minutes, priority=payload.priority, deadline=payload.deadline)
    _save_day_input(day_id, "tasks", task.model_dump(mode="json"))
    return _plain(task)


@app.post("/api/days/{day_id}/meetings")
def add_meeting(day_id: str, payload: AddMeetingRequest):
    _day_dir(day_id)
    if not payload.title.strip():
        raise HTTPException(422, "Meeting title is required")
    meeting = CalendarEvent(id=f"ui-meeting-{uuid.uuid4().hex[:10]}", title=payload.title.strip(),
                            start=payload.start, end=payload.end)
    if meeting.end_min <= meeting.start_min:
        raise HTTPException(422, "Meeting end must be later than its start")
    _save_day_input(day_id, "meetings", meeting.model_dump(mode="json"))
    return _plain(meeting)


@app.get("/api/settings")
def get_settings():
    return settings_data


@app.put("/api/settings")
def put_settings(payload: dict):
    if payload.get("backend", settings_data["backend"]) not in ("mock", "ollama"):
        raise HTTPException(422, "Backend must be mock or ollama")
    settings_data.update({k: payload[k] for k in ("backend", "model", "seed") if k in payload})
    SETTINGS_FILE.write_text(json.dumps(settings_data, indent=2), encoding="utf-8")
    return settings_data


def _run_plan(req: PlanRequest, on_event=None, cancel_event=None):
    s = Settings()
    if req.model:
        s.model = req.model
    llm = make_client(req.backend, s)
    snap = _load_snapshot(req.day, req.mode)
    started = time.perf_counter()
    result = plan_day(snap, llm, s, req.seed, on_event=on_event, cancel_event=cancel_event)
    pid = str(uuid.uuid4())
    data = {"plan_id": pid, "snapshot": {"date": snap.date, "now": snap.now, "mode": req.mode,
                                             "day_start": snap.prefs.day_start, "day_end": snap.prefs.day_end},
            "blocks": _plain(result.blocks), "decisions": _plain(result.decisions),
            "issues_before": _plain(result.issues_before), "issues_after": _plain(result.issues_after),
            "repair_passes": result.repair_passes, "fallback_used": result.fallback_used,
            "warnings": result.warnings, "llm_calls": result.llm_calls,
            "runtime_s": round(time.perf_counter() - started, 2), "backend": req.backend,
            "backend_name": llm.name, "day_id": req.day, "mock": req.backend == "mock"}
    _save_plan(pid, snap, result, data)
    return data


@app.post("/api/plan")
def start_plan(req: PlanRequest):
    return _start_job("planning", lambda event, cancel: _run_plan(req, event, cancel))


@app.post("/api/replan")
def start_replan(req: ReplanRequest):
    if req.plan_id not in plans:
        saved = UI_RESULTS / f"{req.plan_id}.json"
        if not saved.exists():
            raise HTTPException(404, "Plan not found")
        try:
            envelope = json.loads(saved.read_text(encoding="utf-8"))
            plans[req.plan_id] = {"snapshot": DailyContextSnapshot.model_validate(envelope["snapshot"]),
                                  "plan": PlanResult.model_validate(envelope["plan"]),
                                  "data": envelope.get("result", envelope)}
        except (ValueError, KeyError, OSError) as exc:
            raise HTTPException(422, "Saved plan cannot be restored") from exc
    snap_for_replan = plans[req.plan_id]["snapshot"]
    try:
        req.now = normalize_hhmm(req.now or snap_for_replan.now)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Replan time must use HH:MM") from exc
    if not snap_for_replan.prefs.day_start <= req.now <= snap_for_replan.prefs.day_end:
        raise HTTPException(422, f"Replan time must be within {snap_for_replan.prefs.day_start}-{snap_for_replan.prefs.day_end}")
    known_blocks = {b.id for b in plans[req.plan_id]["plan"].blocks if not b.fixed}
    if not set(req.completed_block_ids) <= known_blocks:
        raise HTTPException(422, "A completed schedule block was not found in this plan")
    known_tasks = {task.id for task in plans[req.plan_id]["snapshot"].tasks}
    if not set(req.completed_task_ids) <= known_tasks:
        raise HTTPException(422, "A completed task was not found in this day")
    meetings = {ev.id: ev for ev in plans[req.plan_id]["snapshot"].calendar}
    for meeting_id, end in req.meeting_actual_ends.items():
        if meeting_id not in meetings:
            raise HTTPException(422, "A meeting was not found in this day")
        try:
            end = normalize_hhmm(end)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Meeting completion time must use HH:MM") from exc
        if to_min(end) <= meetings[meeting_id].start_min:
            raise HTTPException(422, "Meeting completion must be after its start")
        if to_min(end) > to_min(snap_for_replan.prefs.day_end):
            raise HTTPException(422, f"Meeting completion must be by {snap_for_replan.prefs.day_end}")
        req.meeting_actual_ends[meeting_id] = end
    def work(on_event=None, cancel_event=None):
        old = plans[req.plan_id]
        s = Settings()
        llm = make_client(settings_data["backend"], s)
        notes = [Notification.model_validate(req.notification)] if req.notification else []
        snap, plan, diff = replan(old["snapshot"], old["plan"], req.now, notes, llm, s,
                                  int(settings_data["seed"]), req.mode, on_event, cancel_event,
                                  request=req.request, completed_block_ids=req.completed_block_ids,
                                  completed_task_ids=req.completed_task_ids,
                                  meeting_actual_ends=req.meeting_actual_ends, assume_elapsed_complete=False)
        pid = str(uuid.uuid4())
        data = {"plan_id": pid, "snapshot": {"date": snap.date, "now": snap.now, "mode": snap.mode,
                                                "day_start": snap.prefs.day_start, "day_end": snap.prefs.day_end},
                "blocks": _plain(plan.blocks), "decisions": _plain(plan.decisions), "issues_before": _plain(plan.issues_before),
                "issues_after": _plain(plan.issues_after), "repair_passes": plan.repair_passes,
                "fallback_used": plan.fallback_used, "warnings": plan.warnings, "llm_calls": plan.llm_calls,
                "runtime_s": plan.total_runtime_s, "backend": settings_data["backend"], "mock": settings_data["backend"] == "mock",
                "user_request": snap.user_request,
                "day_id": old["data"]["day_id"], "diff": {k: [([_plain(a), _plain(b)] if isinstance(x, tuple) else _plain(x))
                    for x in values for a, b in [x]] if k == "moved" else [_plain(x) for x in values]
                    for k, values in diff.items() if k != "unchanged"}}
        _save_plan(pid, snap, plan, data)
        return data
    return _start_job("replanning", work)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job not found")
    job = jobs[job_id]
    job["elapsed_s"] = round(time.monotonic() - job["created"], 2)
    return {k: job[k] for k in ("id", "state", "stage", "progress", "elapsed_s", "result", "error")}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if jobs.get(job_id, {}).get("state") not in ("queued", "running"):
        raise HTTPException(409, "Job cannot be cancelled")
    jobs[job_id]["cancel_event"].set()
    jobs[job_id]["stage"] = "Cancelling"
    return {"state": "cancelling"}


@app.get("/api/results")
def results():
    candidates = sorted(UI_RESULTS.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True) if UI_RESULTS.exists() else []
    plans_found = []
    for path in candidates:
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
            value = envelope.get("result", envelope)
            snap = value.get("snapshot", {})
            saved_snapshot = envelope.get("snapshot", {})
            prefs = saved_snapshot.get("prefs", {})
            start, end = prefs.get("day_start", "08:00"), prefs.get("day_end", "18:00")
            if (value.get("plan_id") and isinstance(snap, dict) and start <= snap.get("now", "") <= end
                    and not any(b.get("fixed") and b.get("end", "") > end for b in value.get("blocks", []))):
                plans_found.append((path, value))
        except (OSError, ValueError, AttributeError):
            continue
    benchmark_files = list((ROOT / "results").glob("*_*/results.json"))
    benchmark_files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    saved_plan = plans_found[0][1] if plans_found else None
    return {"plan": saved_plan,
            "benchmark": json.loads(benchmark_files[0].read_text(encoding="utf-8")) if benchmark_files else None}


@app.post("/api/benchmark")
def start_benchmark(req: BenchmarkRequest):
    def work(on_event=None, cancel_event=None):
        import argparse
        from evaluation.run_benchmark import run
        args = argparse.ArgumentParser().parse_args([])
        args.backend, args.model = req.backend, req.model or Settings().model
        args.days, args.seeds, args.mode = [req.days], [42], "balanced"
        args.out, args.force, args.parallel, args.fault_rate = str(ROOT / "results"), False, False, 0.0
        return run(args, on_progress=on_event, cancel_event=cancel_event)
    return _start_job("benchmark", work)
