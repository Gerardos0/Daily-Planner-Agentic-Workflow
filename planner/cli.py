"""Command line interface.  Run from the project root:  python -m planner.cli --help"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .agents import generate_council
from .assemble import assemble
from .config import MODE_WEIGHTS, Settings
from .connectors.notifications import make_server, normalize_notification, push_notification
from .llm import make_client
from .loader import load_day
from .pipeline import finalize, plan_day, replan
from .render import format_diff, format_full, format_schedule, format_tradeoffs
from .schemas import DailyContextSnapshot, Notification, PlanResult
from .timeutil import to_hhmm, to_min
from .validator import issue_summary, validate

ROOT = Path(__file__).resolve().parent.parent


def _settings(a) -> Settings:
    s = Settings()
    if getattr(a, "model", None):
        s.model = a.model
    if getattr(a, "host", None):
        s.host = a.host
    s.parallel_personas = bool(getattr(a, "parallel", False))
    return s


def _client(a, s: Settings):
    if a.backend == "mock":
        fr = a.fault_rate
        return make_client("mock", s, fault_rates={"single_prompt": fr, "orchestrator": fr, "repair": fr / 3})
    return make_client("ollama", s)


def _common(p):
    p.add_argument("--backend", choices=["ollama", "mock"], default="ollama", help="ollama = local model (real); mock = heuristic stand-in")
    p.add_argument("--model", help="Ollama model tag (default env PLANNER_MODEL or qwen2.5:7b-instruct)")
    p.add_argument("--host", help="Ollama host (default http://localhost:11434)")
    p.add_argument("--mode", choices=list(MODE_WEIGHTS), default="balanced")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--parallel", action="store_true", help="issue persona calls concurrently (needs OLLAMA_NUM_PARALLEL>1 to help)")
    p.add_argument("--fault-rate", type=float, default=0.0, help="mock backend only: probability of injecting a scheduling error")


def _save_state(path: Path, snap: DailyContextSnapshot, plan: PlanResult):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"snapshot": snap.model_dump(), "plan": plan.model_dump()}, indent=2))


def _load_state(path: Path):
    d = json.loads(Path(path).read_text())
    return DailyContextSnapshot.model_validate(d["snapshot"]), PlanResult.model_validate(d["plan"])


def _notifs_from(args) -> list:
    out = []
    if args.notifications:
        data = json.loads(Path(args.notifications).read_text())
        data = data if isinstance(data, list) else [data]
        for i, p in enumerate(data):
            out.append(Notification.model_validate(p) if {"source", "urgency", "timestamp"} <= set(p) else normalize_notification(p, idx=i))
    if args.notify_json:
        out.append(normalize_notification(json.loads(args.notify_json)))
    return out


# ------------------------------------------------------------------ commands
def cmd_plan(a):
    s, llm = _settings(a), None
    llm = _client(a, s)
    snap = load_day(a.day, s, a.mode, a.simulate_timeout, a.live_feed, a.now)
    t0 = time.perf_counter()
    plan = plan_day(snap, llm, s, a.seed, use_repair=not a.no_repair)
    print(format_full(snap, plan))
    print(f"\nwall-clock total: {time.perf_counter() - t0:.1f}s  backend={llm.name}")
    if a.out:
        _save_state(Path(a.out), snap, plan)
        print(f"state saved to {a.out}")


def cmd_replan(a):
    s = _settings(a)
    llm = _client(a, s)
    snap, plan = _load_state(a.state)
    notifs = _notifs_from(a)
    t0 = time.perf_counter()
    snap2, plan2, diff = replan(snap, plan, a.now, notifs, llm, s, a.seed, a.mode)
    print(format_full(snap2, plan2))
    print("\n" + format_diff(diff))
    print(f"\nreplan wall-clock: {time.perf_counter() - t0:.1f}s")
    if a.out:
        _save_state(Path(a.out), snap2, plan2)


def _pause(a, msg):
    if getattr(a, "pause", False):
        input(f"\n[{msg}] press Enter to continue...")


def demo_disruption(a):
    s = _settings(a)
    llm = _client(a, s)
    day = ROOT / "data" / "demo" / "demo_disruption"
    print("=" * 64 + f"\nSTEP 1: morning plan ({a.mode} mode)\n" + "=" * 64)
    snap = load_day(day, s, a.mode)
    t0 = time.perf_counter()
    plan = plan_day(snap, llm, s, a.seed)
    print(format_full(snap, plan))
    print(f"\nmorning plan wall-clock: {time.perf_counter() - t0:.1f}s")
    _pause(a, "next: the 14:10 Teams disruption arrives")
    note = Notification.model_validate(json.loads((ROOT / "data" / "demo" / "disruption_notification.json").read_text()))
    print("\n" + "=" * 64 + f"\nSTEP 2: 14:10 urgent Teams @mention from {note.sender}\n  \"{note.summary}\"\n" + "=" * 64)
    t0 = time.perf_counter()
    snap2, plan2, diff = replan(snap, plan, "14:10", [note], llm, s, a.seed, a.mode)
    print(format_schedule(snap2, plan2))
    print("\n" + format_tradeoffs(plan2))
    print("\n" + format_diff(diff))
    print(f"\nreplan wall-clock: {time.perf_counter() - t0:.1f}s")
    if a.out:
        _save_state(Path(a.out), snap2, plan2)


def demo_failure_a(a):
    """Failure case A: the model proposes an invalid schedule; the validator catches it and repair fixes it."""
    s = _settings(a)
    llm = _client(a, s)
    snap = load_day(a.day, s, a.mode)
    raw = generate_council(snap, llm, s, a.seed)
    if a.inject_fault:
        mine = [b for b in raw.blocks if b.kind != "lunch"] or raw.blocks
        meet = snap.calendar[0]
        victim = mine[0]
        dur = victim.duration
        victim.start, victim.end = to_hhmm(meet.start_min + 5), to_hhmm(meet.start_min + 5 + dur)
        print(f"[FORCED FAULT INJECTION for the demo] moved '{victim.title}' onto meeting '{meet.title}'.\n")
    plan = finalize(snap, raw, llm, s, a.seed, use_repair=True)
    if not plan.issues_before:
        print("The model's raw schedule was valid on this run (no failure to show). Re-run with --inject-fault or another day/seed.\n")
    print(f"RAW MODEL OUTPUT -> validator: {issue_summary(plan.issues_before)}")
    for i in plan.issues_before:
        print(f"  - [{i.code}] {i.message}")
    for r in plan.repair_log:
        print(f"REPAIR {r}")
    for f in plan.fallback_log:
        print(f"FALLBACK {f}")
    print(f"AFTER REPAIR: {issue_summary(plan.issues_after)}\n")
    print(format_schedule(snap, plan))


def demo_failure_b(a):
    """Failure case B: a connector times out; the plan degrades gracefully with a visible warning."""
    s = _settings(a)
    llm = _client(a, s)
    snap = load_day(a.day, s, a.mode, simulate_timeout=a.simulate_timeout)
    plan = plan_day(snap, llm, s, a.seed)
    print(format_full(snap, plan))
    print(f"\nPlan was produced despite: {snap.warnings}")


def cmd_demo(a):
    {"disruption": demo_disruption, "failure-a": demo_failure_a, "failure-b": demo_failure_b}[a.scenario](a)


def cmd_benchmark(a):
    from evaluation.run_benchmark import main as bench_main
    bench_main(a.rest)


def cmd_notify(a):
    feed = Path(a.feed)
    if a.action == "serve":
        srv = make_server(feed, a.host_bind, a.port)
        print(f"Notification adapter listening on http://{a.host_bind}:{a.port}  (POST /notify, GET /notifications)\nfeed file: {feed}")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")
    else:
        payload = json.loads(a.json) if a.json else {"source": a.source, "sender": a.sender, "summary": a.summary, "timestamp": a.timestamp}
        payload = {k: v for k, v in payload.items() if v is not None}
        n = push_notification(feed, payload)
        print("queued:", n.model_dump_json())


def cmd_gen_fixtures(a):
    from evaluation.generate_fixtures import main as gen
    gen()


def cmd_ui(a):
    import threading
    import webbrowser
    import uvicorn
    from ui.server import app
    url = f"http://127.0.0.1:{a.port}"
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="info")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "benchmark":  # forward all flags untouched to the benchmark's own parser
        from evaluation.run_benchmark import main as bench_main
        return bench_main(argv[1:])
    ap = argparse.ArgumentParser(prog="planner", description="Multi-Agent Daily Planner (local, privacy-first)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="plan one fixture day"); _common(p)
    p.add_argument("--day", required=True, help="fixture dir, e.g. data/days/crunch_1")
    p.add_argument("--now", help="override the day's 'now' (HH:MM)")
    p.add_argument("--out", help="save snapshot+plan JSON (input for replan)")
    p.add_argument("--no-repair", action="store_true", help="skip validator repair (shows raw model quality)")
    p.add_argument("--simulate-timeout", help="connector to time out: calendar|tasks|email|notifications|teams|gmail")
    p.add_argument("--live-feed", help="JSONL feed written by the notification adapter")
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("replan", help="mid-day replan from a saved state"); _common(p)
    p.add_argument("--state", required=True)
    p.add_argument("--now", required=True, help="new current time HH:MM")
    p.add_argument("--notifications", help="JSON file with one or more notifications")
    p.add_argument("--notify-json", help="inline JSON for a single notification")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_replan)

    p = sub.add_parser("demo", help="scripted demo scenarios for the video"); _common(p)
    p.add_argument("scenario", choices=["disruption", "failure-a", "failure-b"])
    p.add_argument("--day", default=str(ROOT / "data" / "days" / "crunch_1"))
    p.add_argument("--inject-fault", action="store_true", help="failure-a: force a scheduling error (labelled as forced)")
    p.add_argument("--simulate-timeout", default="email")
    p.add_argument("--pause", action="store_true", help="wait for Enter between steps (for live narration)")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("benchmark", help="run the A-D benchmark (see evaluation/run_benchmark.py --help)")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_benchmark)

    p = sub.add_parser("notify", help="Teams/Instagram notification adapter (simulated/bridged feed)")
    p.add_argument("action", choices=["serve", "push"])
    p.add_argument("--feed", default=str(ROOT / "data" / "live" / "notifications.jsonl"))
    p.add_argument("--host-bind", default="127.0.0.1"); p.add_argument("--port", type=int, default=8765)
    p.add_argument("--source", choices=["teams", "instagram"], default="teams")
    p.add_argument("--sender", default="Someone"); p.add_argument("--summary", default="")
    p.add_argument("--timestamp"); p.add_argument("--json", help="raw payload JSON")
    p.set_defaults(fn=cmd_notify)

    p = sub.add_parser("gen-fixtures", help="regenerate data/days and data/demo")
    p.set_defaults(fn=cmd_gen_fixtures)

    p = sub.add_parser("ui", help="start the local web UI")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true")
    p.set_defaults(fn=cmd_ui)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
