"""Deterministic MOCK backend: heuristic stand-ins for the persona / orchestrator / baseline / repair calls.

Purpose: exercise the whole pipeline (tests, CI, demos without a GPU) and demonstrate the validator/repair path via
optional fault injection. Mock results are NOT evidence for the project's claims: the benchmark must be run with the
real local model (`--backend ollama`).
"""
from __future__ import annotations

import json
import random
import re
import time
import zlib
from typing import Dict, List, Optional

from .config import MODE_WEIGHTS
from .llm import LLMClient, LLMResult
from .timeutil import first_fit, fits, round_up, subtract, to_hhmm, to_min

BASE_RANK = {"lunch": 14, "buffer": 12, "reply": 8, "focus": 5, "admin": 4, "break": 3, "exercise": 3, "wrap_up": 2}


def _section(user: str, marker: str) -> dict:
    i = user.index(marker + ":\n") + len(marker) + 2
    return json.loads(user[i:].split("\n", 1)[0])


def _blk(start: int, end: int, title: str, kind: str, task_id=None, reason="") -> dict:
    return {"start": to_hhmm(start), "end": to_hhmm(end), "title": title, "kind": kind, "task_id": task_id, "reason": reason}


def _free(snap: dict) -> List[tuple]:
    return [(to_min(w["start"]), to_min(w["end"])) for w in snap["free_windows"]]


def _chunks(free, dur, after, deadline=None):
    """Earliest single block if it fits, else chunks of >= 20 min filling the earliest windows (empty if impossible)."""
    start = first_fit(free, dur, after=after, before=deadline)
    if start is not None:
        return [(start, start + dur)]
    wins = []
    for a, b in free:
        s, e = max(a, after), (min(b, deadline) if deadline else b)
        if e - s >= 20:
            wins.append((s, e))
    if sum(e - s for s, e in wins) < dur:
        return []
    out, left = [], dur
    for s, e in wins:
        if left <= 0:
            break
        take = min(left, e - s)
        rem = left - take
        if 0 < rem < 20:
            take = left - 20
            if take < 20:
                continue
        out.append((s, s + take))
        left -= take
    return out if left <= 0 else []


def _requested_duration(request: str, default: int) -> int:
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(hours?|hrs?|minutes?|mins?)\b", request.lower())
    if match:
        value = float(match.group(1))
        duration = round(value * 60) if match.group(2).startswith(("hour", "hr")) else round(value)
        return max(15, min(240, duration))
    words = {"half an hour": 30, "half hour": 30, "one hour": 60, "an hour": 60,
             "two hours": 120, "one and a half hours": 90}
    return next((v for phrase, v in words.items() if phrase in request.lower()), default)


def _requested_time(request: str, default: int) -> int:
    text = request.lower().replace("-", " ")
    if "midday" in text or "mid day" in text or "noon" in text:
        return 12 * 60
    if "after lunch" in text:
        return 14 * 60
    if "morning" in text:
        return 10 * 60
    if "afternoon" in text:
        return 14 * 60
    if "evening" in text or "dinner" in text:
        return 17 * 60
    clock = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text)
    if clock:
        hour, minute, suffix = int(clock.group(1)), int(clock.group(2) or 0), clock.group(3)
        hour = hour % 12 + (12 if suffix == "pm" else 0)
        return hour * 60 + minute
    clock = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    return int(clock.group(1)) * 60 + int(clock.group(2)) if clock else default


def _nearest_fit(free, duration: int, after: int, target: int):
    candidates = []
    for start, end in free:
        first, last = max(start, after), end - duration
        if first <= last:
            chosen = min(max(target, first), last)
            candidates.append((abs(chosen - target), chosen))
    return min(candidates)[1] if candidates else None


class MockLLM(LLMClient):
    name = "mock"

    def __init__(self, fault_rates: Optional[Dict[str, float]] = None, latency_s: float = 0.0):
        self.fault_rates = {"single_prompt": 0.0, "orchestrator": 0.0, "repair": 0.0, **(fault_rates or {})}
        self.latency_s = latency_s

    # ---------------------------------------------------------------- API
    def generate(self, role, system, user, schema, seed=None):
        t0 = time.perf_counter()
        snap = _section(user, "SNAPSHOT_JSON")
        rng = random.Random(zlib.crc32(user.encode()) ^ (seed or 0))
        if role.startswith("persona:"):
            out = self._persona(role.split(":", 1)[1], snap)
        elif role == "orchestrator":
            out = self._orchestrate(snap, _section(user, "PROPOSALS_JSON"))
            out = self._maybe_fault(out, snap, "orchestrator", rng)
        elif role == "single_prompt":
            out = self._naive(snap)
            out = self._maybe_fault(out, snap, "single_prompt", rng)
        elif role == "repair":
            out = self._repair(snap, _section(user, "CURRENT_BLOCKS_JSON"))
            out = self._maybe_fault(out, snap, "repair", rng)
        else:
            raise ValueError(f"mock cannot handle role {role}")
        text = json.dumps(out)
        if self.latency_s:
            time.sleep(self.latency_s)
        return LLMResult(text=text, seconds=time.perf_counter() - t0 + self.latency_s, prompt_tokens=len(user) // 4,
                         completion_tokens=len(text) // 4)

    # ---------------------------------------------------------------- faults
    def _maybe_fault(self, out: dict, snap: dict, role: str, rng: random.Random) -> dict:
        blocks = out.get("blocks", [])
        if not blocks or rng.random() >= self.fault_rates.get(role, 0.0):
            return out
        b = rng.choice(blocks)
        dur = to_min(b["end"]) - to_min(b["start"])
        options = []
        if snap["meetings"]:
            options.append("overlap_meeting")
        if to_min(snap["now"]) > to_min(snap["day_window"][0]) + 30:
            options.append("past")
        others = [x for x in blocks if x is not b]
        if others:
            options.append("overlap_block")
        kind = rng.choice(options) if options else None
        if kind is None:
            return out
        if kind == "overlap_meeting":
            s = to_min(rng.choice(snap["meetings"])["start"]) + 5
        elif kind == "past":
            s = to_min(snap["now"]) - 30
        else:
            s = to_min(rng.choice(others)["start"]) + 5
        b["start"], b["end"] = to_hhmm(s), to_hhmm(s + dur)
        return out

    # ---------------------------------------------------------------- personas
    def _persona(self, persona: str, snap: dict) -> dict:
        now, p = to_min(snap["now"]), snap["prefs"]
        free = _free(snap)
        blocks, warnings, nonneg, score = [], [], [], 5.0
        mx = p["max_blocks"]

        if persona == "work":
            local = list(free)
            hi = [n for n in snap["notifications"] if n["urgency"] == "high"]
            if hi:
                s = first_fit(local, 15, after=now)
                if s is not None:
                    blocks.append(_blk(s, s + 15, f"Reply to {hi[0]['from']} ({hi[0]['source']})", "reply", None, "high-urgency mention needs a prompt answer"))
                    local = subtract(local, s, s + 15)
                    score, nonneg = 8.0, ["answer urgent mention today"]
            for t in sorted(snap["tasks"], key=lambda t: (t["priority"], t["deadline"] or "99:99")):
                if len(blocks) >= mx:
                    break
                dl = to_min(t["deadline"]) if t["deadline"] else None
                for s, e in _chunks(local, t["est_minutes"], now, dl):
                    blocks.append(_blk(s, e, t["title"], "task", t["id"], f"priority {t['priority']}" + (f", due {t['deadline']}" if t["deadline"] else "")))
                    local = subtract(local, s, e)
                if t["deadline"]:
                    nonneg.append(f"{t['title']} before {t['deadline']}")
                    score = max(score, 7.0)

        elif persona == "productivity":
            local = list(free)
            big = max(local, key=lambda w: w[1] - w[0], default=None)
            if big and big[1] - big[0] >= p["focus_min"]:
                blocks.append(_blk(big[0], big[0] + p["focus_min"], "Deep work block", "focus", None, "largest free window"))
                local = subtract(local, big[0], big[0] + p["focus_min"])
            s = first_fit(local, 30, after=max(now, 15 * 60)) or first_fit(local, 30, after=now)
            if s is not None and (snap["emails"] or snap["notifications"]):
                blocks.append(_blk(s, s + 30, "Batch emails and messages", "admin", None, "one admin block limits context switching"))

        elif persona == "mental_health":
            score = 4.0
            request = snap.get("user_request", "").lower()
            requested_activity = None
            if any(word in request for word in ("nap", "sleep", "rest", "lie down")):
                requested_activity = ("Nap", "buffer", 30, 12 * 60)
            elif "dinner" in request:
                requested_activity = ("Dinner", "buffer", 60, 17 * 60)
            elif "lunch" in request or "meal" in request:
                requested_activity = ("Meal", "buffer", 45, 12 * 60)
            if requested_activity:
                title, kind, default_duration, default_time = requested_activity
                duration = _requested_duration(request, default_duration)
                preferred = _requested_time(request, default_time)
                activity_start = _nearest_fit(free, duration, now, preferred)
                if activity_start is not None:
                    blocks.append(_blk(activity_start, activity_start + duration, title, kind, None,
                                       "scheduled to honor the user's requested activity, duration, and time"))
                    free = subtract(free, activity_start, activity_start + duration)
            runs = [(to_min(r["start"]), to_min(r["end"]), r["minutes"]) for r in snap["meeting_runs"]]
            for m in snap["meetings"]:
                me, ms = to_min(m["end"]), to_min(m["start"])
                if me < now or me - ms < 90 and not any(r[1] == me and r[2] >= p["run_threshold_min"] for r in runs):
                    continue
                if first_fit(free, p["buffer_min"], after=me, before=me + p["buffer_min"]) is not None:
                    blocks.append(_blk(me, me + p["buffer_min"], "Decompression buffer", "buffer", None, f"after {me - ms} min meeting/run"))
            for r in runs:
                if r[2] >= p["run_threshold_min"]:
                    warnings.append(f"{r[2]} min of back-to-back meetings ending {to_hhmm(r[1])}")
                    score = 8.0
            blocks = blocks[:mx]
            nonneg = [f"hard stop at {snap['day_window'][1]}", "recovery after long meeting runs"]

        elif persona == "physical_health":
            ls, le = to_min(snap["prefs"]["lunch_window"][0]), to_min(snap["prefs"]["lunch_window"][1])
            lo = max(now, ls)
            for dur in (45, p["lunch_min"]):
                s = first_fit(free, dur, after=lo, before=le)
                if s is not None:
                    blocks.append(_blk(s, s + dur, "Lunch", "lunch", None, "protect the meal window"))
                    free = subtract(free, s, s + dur)
                    break
            else:
                if now <= le - p["lunch_min"]:
                    warnings.append("no lunch slot available in the lunch window")
            if to_min(snap["day_window"][1]) - now >= 180:
                s = first_fit(free, 15, after=max(now, 15 * 60)) or first_fit(free, 15, after=now)
                if s is not None:
                    blocks.append(_blk(s, s + 15, "Movement break", "break", None, "avoid long sedentary stretch"))
            nonneg = ["lunch in window"]

        return {"persona": persona, "proposed_blocks": blocks[:mx], "priority_score": score, "warnings": warnings,
                "non_negotiables": nonneg}

    # ---------------------------------------------------------------- orchestrator
    def _orchestrate(self, snap: dict, proposals: List[dict]) -> dict:
        weights = MODE_WEIGHTS[snap["mode"]]
        prio = {t["id"]: t["priority"] for t in snap["tasks"]}
        items = []
        for pr in proposals:
            for b in pr["proposed_blocks"]:
                if b["kind"] == "task":
                    base = {1: 8, 2: 6, 3: 4}.get(prio.get(b["task_id"], 2), 5)
                else:
                    base = BASE_RANK.get(b["kind"], 4)
                items.append({"persona": pr["persona"], "b": b, "rank": weights[pr["persona"]] * base})
        items.sort(key=lambda x: (-x["rank"], to_min(x["b"]["start"])))
        avail, placed, decisions, deferred, out = _free(snap), [], [], [], []
        now = to_min(snap["now"])
        for it in items:
            b = it["b"]
            s, e = to_min(b["start"]), to_min(b["end"])
            dur = e - s
            if b["kind"] == "buffer":
                cover = next((x for x in placed if x[0]["b"]["kind"] in ("lunch", "buffer", "break", "exercise")
                              and s <= x[1] <= s + 15 and x[2] - x[1] >= 15), None)
                if cover:
                    decisions.append({"topic": f"recovery buffer at {b['start']} vs '{cover[0]['b']['title']}'",
                                      "chosen": f"'{cover[0]['b']['title']}' doubles as the recovery block",
                                      "overruled": [it["persona"]],
                                      "rationale": "a recovery block already starts within 15 min of the meeting run; a second buffer would waste time",
                                      "effect": f"extra buffer at {b['start']} dropped"})
                    continue
            if fits(avail, s, e):
                out.append(dict(b))
                avail = subtract(avail, s, e)
                placed.append((it, s, e))
                continue
            blocker = next((x for x in placed if x[1] < e and s < x[2]), None)
            ns = first_fit(avail, dur, after=max(s, now))
            if ns is None:
                if b.get("task_id"):
                    deferred.append(b["task_id"])
                decisions.append({"topic": f"'{b['title']}' has no room today", "chosen": "drop/defer",
                                  "overruled": [it["persona"]], "rationale": "no free window long enough after higher-ranked items",
                                  "effect": f"'{b['title']}' deferred"})
                continue
            nb = dict(b, start=to_hhmm(ns), end=to_hhmm(ns + dur))
            out.append(nb)
            avail = subtract(avail, ns, ns + dur)
            placed.append((it, ns, ns + dur))
            if blocker:
                bi = blocker[0]
                decisions.append({
                    "topic": f"{it['persona']} '{b['title']}' vs {bi['persona']} '{bi['b']['title']}' at {b['start']}",
                    "chosen": f"{bi['persona']}: '{bi['b']['title']}' keeps {to_hhmm(blocker[1])}-{to_hhmm(blocker[2])}",
                    "overruled": [it["persona"]],
                    "rationale": (f"{snap['mode']} mode weights: {bi['persona']} x{weights[bi['persona']]} outranks "
                                  f"{it['persona']} x{weights[it['persona']]} for these blocks"),
                    "effect": f"'{b['title']}' moved {b['start']}->{to_hhmm(ns)}"})
        return {"blocks": out, "decisions": decisions, "deferred_task_ids": deferred}

    # ---------------------------------------------------------------- baseline + repair
    def _naive(self, snap: dict) -> dict:
        """Single-prompt stand-in: tasks first-fit by priority, no lunch / buffers / movement."""
        free, out, now = _free(snap), [], to_min(snap["now"])
        for t in sorted(snap["tasks"], key=lambda t: (t["priority"], t["deadline"] or "99:99")):
            s = first_fit(free, t["est_minutes"], after=round_up(now))
            if s is not None:
                out.append(_blk(s, s + t["est_minutes"], t["title"], "task", t["id"], "by priority"))
                free = subtract(free, s, s + t["est_minutes"])
        return {"blocks": out, "decisions": [], "deferred_task_ids": []}

    def _repair(self, snap: dict, cur: List[dict]) -> dict:
        free, out = _free(snap), []
        for b in sorted(cur, key=lambda b: to_min(b["start"])):
            s, e = to_min(b["start"]), to_min(b["end"])
            dur = e - s
            if dur > 0 and fits(free, s, e):
                ns = s
            else:
                ns = first_fit(free, dur, after=to_min(snap["now"])) if dur > 0 else None
            if ns is None:
                continue
            out.append(dict(b, start=to_hhmm(ns), end=to_hhmm(ns + dur)))
            free = subtract(free, ns, ns + dur)
        return {"blocks": out, "decisions": [], "deferred_task_ids": []}
