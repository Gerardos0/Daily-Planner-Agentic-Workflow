"""A-D benchmark: single prompt vs council, each with and without validator/repair, on the 12 fixture days.

Paired design (saves ~40% of LLM calls and makes comparisons paired):
    A = raw single-prompt output                 B = A after validate-and-repair
    C = raw council + orchestrator output        D = C after validate-and-repair
Each (day, seed) runs the LLM stages A and C once; B and D reuse those raw outputs.

Usage (from project root):
    python -m planner.cli benchmark --backend ollama --days all --seeds 42 43 44
    python -m planner.cli benchmark --backend ollama --days pilot
    python -m planner.cli benchmark --backend mock --fault-rate 0.4      # plumbing check only, NOT evidence
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics as st
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from planner.agents import generate_council, generate_single_prompt  # noqa: E402
from planner.config import MODE_WEIGHTS, Settings  # noqa: E402
from planner.llm import make_client  # noqa: E402
from planner.loader import load_day  # noqa: E402
from planner.metrics import evaluate_plan  # noqa: E402
from planner.pipeline import finalize  # noqa: E402
from planner.schemas import RawPlan  # noqa: E402

PILOT = ["crunch_1", "disruption_1", "deadline_1"]
CONDS = {"A": "single prompt", "B": "single prompt + validator/repair", "C": "council (no validator)", "D": "full system"}


def _raw_path(out: Path, day: str, seed: int, which: str) -> Path:
    return out / "raw" / f"{day}__s{seed}__{which}.json"


def _get_raw(out, day, seed, which, snap, llm, s, force):
    p = _raw_path(out, day, seed, which)
    if p.exists() and not force:
        return RawPlan.model_validate_json(p.read_text())
    raw = generate_single_prompt(snap, llm, s, seed) if which == "A" else generate_council(snap, llm, s, seed)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(raw.model_dump_json(indent=1))
    return raw


def run(args, on_progress=None, cancel_event=None) -> dict:
    s = Settings()
    if args.model:
        s.model = args.model
    s.parallel_personas = args.parallel
    s.seeds = tuple(args.seeds)
    if args.backend == "mock":
        fr = args.fault_rate
        llm = make_client("mock", s, fault_rates={"single_prompt": fr, "orchestrator": fr * 0.5, "repair": fr / 4})
    else:
        llm = make_client("ollama", s)
    days_dir = ROOT / "data" / "days"
    all_days = sorted(p.name for p in days_dir.iterdir() if p.is_dir())
    days = all_days if args.days == ["all"] else PILOT if args.days == ["pilot"] else args.days
    out = Path(args.out) / f"{args.backend}_{args.mode}"
    rows = []
    t_start = time.perf_counter()
    total = len(days) * len(s.seeds)
    done = 0
    for day in days:
        snap = load_day(days_dir / day, s, args.mode)
        cat = json.loads((days_dir / day / "meta.json").read_text())["category"]
        for seed in s.seeds:
            if cancel_event is not None and cancel_event.is_set():
                from planner.agents import Cancelled
                raise Cancelled("Benchmark cancelled")
            raw_a = _get_raw(out, day, seed, "A", snap, llm, s, args.force)
            raw_c = _get_raw(out, day, seed, "C", snap, llm, s, args.force)
            variants = {
                "A": finalize(snap, raw_a, llm, s, seed, use_repair=False),
                "B": finalize(snap, raw_a, llm, s, seed, use_repair=True),
                "C": finalize(snap, raw_c, llm, s, seed, use_repair=False),
                "D": finalize(snap, raw_c, llm, s, seed, use_repair=True),
            }
            for cond, plan in variants.items():
                m = evaluate_plan(snap, plan.blocks)
                pre_issues = len(plan.issues_before)
                rows.append({
                    "day": day, "category": cat, "seed": seed, "cond": cond,
                    "hard_violation": m["hard_violation"], "n_violations": m["n_violations"],
                    "pre_repair_violation": pre_issues > 0, "pre_repair_n": pre_issues,
                    "repair_passes": plan.repair_passes, "fallback_used": plan.fallback_used,
                    "lunch": m["wellbeing_checks"]["lunch"], "buffer": m["wellbeing_checks"]["buffer"],
                    "movement": m["wellbeing_checks"]["movement"], "notification": m["wellbeing_checks"]["notification"],
                    "wellbeing_ok": m["wellbeing_ok"], "coverage_rate": m["coverage_rate"],
                    "runtime_s": round(plan.total_runtime_s, 3), "llm_calls": plan.llm_calls,
                })
            print(f"  done {day} seed {seed}", flush=True)
            done += 1
            if on_progress is not None:
                on_progress("Benchmark", done / total if total else 1)
    meta = {"backend": args.backend, "model": s.model if args.backend == "ollama" else "mock", "mode": args.mode,
            "seeds": list(s.seeds), "temperature": s.temperature, "days": days, "wall_clock_s": round(time.perf_counter() - t_start, 1),
            "fault_rate": args.fault_rate if args.backend == "mock" else None}
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": meta, "rows": rows}, indent=1))
    with (out / "per_run.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (out / "summary.md").write_text(summarize(meta, rows))
    print(f"\nwrote {out}/results.json, per_run.csv, summary.md")
    return {"meta": meta, "rows": rows}


# ---------------------------------------------------------------- aggregation
def _rate(rows, key):
    vals = [r[key] for r in rows if r[key] is not None]
    return (sum(1 for v in vals if v) / len(vals)) if vals else None


def _mean(rows, key):
    vals = [r[key] for r in rows if r[key] is not None]
    return (sum(vals) / len(vals)) if vals else None


def _over_seeds(rows, fn):
    """Aggregate per seed (over days), then report mean and [min-max] across seeds."""
    per = []
    for sd in sorted({r["seed"] for r in rows}):
        v = fn([r for r in rows if r["seed"] == sd])
        if v is not None:
            per.append(v)
    if not per:
        return "n/a"
    return f"{st.mean(per):.2f} [{min(per):.2f}-{max(per):.2f}]"


def _pct(fn):
    return lambda rows: (lambda v: None if v is None else 100 * v)(fn(rows))


def summarize(meta, rows) -> str:
    L = [f"# Benchmark summary", "",
         f"- backend: `{meta['backend']}`  model: `{meta['model']}`  mode: `{meta['mode']}`  temperature: {meta['temperature']}  seeds: {meta['seeds']}",
         f"- days: {len(meta['days'])}  total runs: {len(rows)}  wall-clock: {meta['wall_clock_s']}s"]
    if meta["backend"] == "mock":
        L += ["", "> **MOCK BACKEND: plumbing check only. These numbers are NOT evidence for the project's claims.**"]
    L += ["", "Cells are `mean [min-max]` across seeds (each seed value is the mean/rate over days).", ""]
    metrics = [
        ("Hard-violation rate, final (%)", _pct(lambda r: _rate(r, "hard_violation"))),
        ("Hard-violation rate, PRE-repair (%)", _pct(lambda r: _rate(r, "pre_repair_violation"))),
        ("Avg violations per plan, pre-repair", lambda r: _mean(r, "pre_repair_n")),
        ("Avg LLM repair passes", lambda r: _mean(r, "repair_passes")),
        ("Fallback used (%)", _pct(lambda r: _rate(r, "fallback_used"))),
        ("Well-being protection, all applicable checks (%)", _pct(lambda r: _rate(r, "wellbeing_ok"))),
        ("  lunch protected (%)", _pct(lambda r: _rate(r, "lunch"))),
        ("  post-meeting buffer (%)", _pct(lambda r: _rate(r, "buffer"))),
        ("  movement break (%)", _pct(lambda r: _rate(r, "movement"))),
        ("Urgent notification answered (%)", _pct(lambda r: _rate(r, "notification"))),
        ("High-priority task coverage (%)", _pct(lambda r: _mean(r, "coverage_rate"))),
        ("End-to-end runtime (s)", lambda r: _mean(r, "runtime_s")),
        ("LLM calls per plan", lambda r: _mean(r, "llm_calls")),
    ]
    L.append("| Metric | A single | B single+repair | C council | D full |")
    L.append("|---|---|---|---|---|")
    for name, fn in metrics:
        cells = [_over_seeds([r for r in rows if r["cond"] == c], fn) for c in "ABCD"]
        L.append(f"| {name} | " + " | ".join(cells) + " |")
    L += ["", "Runtime for B = A generation + repair; D = C generation + repair (paired design).", "",
          "## Per-day paired view (mean over seeds)", "",
          "| Day | cat | viol A->B | viol C->D | wellbeing A / B / C / D | coverage A / B / C / D |", "|---|---|---|---|---|---|"]
    for day in meta["days"]:
        dr = [r for r in rows if r["day"] == day]
        if not dr:
            continue

        def get(c, k, f=_mean):
            v = f([r for r in dr if r["cond"] == c], k)
            return "n/a" if v is None else f"{v:.2f}"
        cat = dr[0]["category"]
        L.append(f"| {day} | {cat} | {get('A', 'pre_repair_n')}->{get('B', 'n_violations')} | {get('C', 'pre_repair_n')}->{get('D', 'n_violations')} | "
                 + " / ".join(get(c, 'wellbeing_ok', _rate) for c in "ABCD") + " | "
                 + " / ".join(get(c, 'coverage_rate') for c in "ABCD") + " |")
    L += ["", "Notes: well-being cells are the share of runs (over seeds) passing every applicable check; `n/a` = no applicable check "
          "that day. With 12 days x 3 runs the sample is small and runs are not independent: read ranges and per-day pairs, "
          "not significance."]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["ollama", "mock"], default="ollama")
    ap.add_argument("--model")
    ap.add_argument("--days", nargs="+", default=["all"], help="all | pilot | day ids")
    ap.add_argument("--seeds", nargs="+", type=int, default=[42, 43, 44])
    ap.add_argument("--mode", choices=list(MODE_WEIGHTS), default="balanced")
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--force", action="store_true", help="ignore cached raw outputs")
    ap.add_argument("--parallel", action="store_true")
    ap.add_argument("--fault-rate", type=float, default=0.0, help="mock only")
    args = ap.parse_args(argv)
    run(args)


if __name__ == "__main__":
    main()
