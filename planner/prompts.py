"""Prompt builders. Single-prompt baseline and council share the SAME constraint text (prompt parity)."""
from __future__ import annotations

import json
from typing import List

from .config import MODE_WEIGHTS, PERSONA_LABELS
from .schemas import DailyContextSnapshot, Issue, KINDS, PersonaProposal

KIND_LIST = ", ".join(k for k in KINDS if k != "meeting")

MANDATES = {
    "work": "Deliverables, deadlines and stakeholder responsiveness. Schedule urgent tasks in full before their deadlines, "
            "answer high-urgency Teams messages with a short 'reply' block, protect meeting prep.",
    "productivity": "Deep work and fewer context switches. Protect one focus block of the configured length in the "
                    "largest free window, and batch shallow emails/DMs into a single 'admin' block.",
    "mental_health": "Cognitive load and burnout prevention (scheduling heuristics only, no medical advice). After long runs "
                     "of back-to-back meetings, propose a 'buffer' recovery block right after the run. Respect the hard stop.",
    "physical_health": "Energy, meals and movement. Reserve a 'lunch' block in the lunch window and short 'break' or "
                       "'exercise' movement blocks. Avoid long sedentary stretches.",
}


def constraint_text(snapshot: DailyContextSnapshot) -> str:
    p = snapshot.prefs
    request_rule = ("USER SCHEDULING REQUEST (must be represented as a scheduled block when feasible): "
                    f"{snapshot.user_request}. Interpret the requested activity, duration, and preferred time of day. "
                    "Flexible tasks do not need a user-specified clock time; choose a suitable free slot. Honor phrases such as "
                    "midday, after lunch, afternoon, or a stated hour instead of defaulting to the start of the day. "
                    "If the requested time is unavailable, choose the nearest feasible slot and explain the change."
                    if snapshot.user_request else "")
    return f"""HARD RULES (a program checks these; violations are rejected):
1. Times are 24h "HH:MM" on the same day; end must be after start.
2. Every block lies inside {p.day_start}-{p.day_end}.
3. No block starts before NOW ({snapshot.now}).
4. Blocks never overlap each other, a meeting, or a locked block. Only use the free_windows given.
5. task_id is an id from tasks, or null.
6. Do NOT output meetings; they are added automatically.
WELL-BEING RULES (satisfy whenever possible):
7. Lunch: one block of kind "lunch" of at least {p.lunch_min} min, fully inside {p.lunch_start}-{p.lunch_end}, if still possible.
8. After a meeting run of {p.meeting_run_threshold_min}+ minutes, add a recovery block (kind "buffer") of at least {p.buffer_min} min starting within 15 min after the run ends.
9. Include at least one movement block (kind "break" or "exercise") of at least {p.movement_min} min if 3+ hours remain.
10. Schedule every urgent task (priority 1, or with a deadline) in full (its est_minutes) before its deadline; one block, or chunks of at least 20 min.
11. If any notification has urgency "high", add a "reply" block of 10-20 min.
Allowed kinds: {KIND_LIST}.
{request_rule}"""


PERSONA_JSON_EXAMPLE = ('{"proposed_blocks":[{"start":"09:00","end":"09:45","title":"...","kind":"task","task_id":"t1","reason":"..."}],'
                        '"priority_score":7,"warnings":[],"non_negotiables":["..."]}')


def persona_prompts(persona: str, snapshot: DailyContextSnapshot):
    label = PERSONA_LABELS[persona]
    system = (f"You are the {label} agent in a daily-planning council. Mandate: {MANDATES[persona]}\n\n"
              f"{constraint_text(snapshot)}\n\n"
              f"Propose at most {snapshot.prefs.max_blocks_per_persona} blocks that serve YOUR mandate. Other agents cover the rest; "
              f"the orchestrator resolves conflicts. Reply with ONLY JSON like: {PERSONA_JSON_EXAMPLE}\n"
              "priority_score (0-10) is how strongly you insist on your proposal today. non_negotiables are things you will not give up.")
    user = f"SNAPSHOT_JSON:\n{snapshot.model_json()}\n"
    return system, user


def orchestrator_prompts(snapshot: DailyContextSnapshot, proposals: List[PersonaProposal]):
    weights = MODE_WEIGHTS[snapshot.mode]
    system = ("You are the Orchestrator (arbitrator) of a daily-planning council. Four persona agents proposed blocks that may "
              "conflict. Merge them into ONE final schedule of non-meeting blocks.\n\n"
              f"{constraint_text(snapshot)}\n\n"
              f"Priority mode: {snapshot.mode}. Agent weights: {json.dumps(weights)}. Higher weight wins a conflict; a "
              "non_negotiable of a low-weight agent may still win if the harm of ignoring it is large. When you defer, move, shorten "
              "or drop something, say so in 'decisions' (topic, chosen, overruled agent names, rationale, effect) and list deferred "
              "task ids. Do not invent blocks that no agent proposed unless needed to satisfy a rule. Explicit user-requested "
              "activities are not optional: preserve them in the final schedule when feasible, at their requested duration and "
              "near their preferred time.\n"
              'Reply with ONLY JSON: {"blocks":[{"start","end","title","kind","task_id","reason"}],"decisions":[{"topic","chosen",'
              '"overruled":[],"rationale","effect"}],"deferred_task_ids":[]}')
    props = json.dumps([p.model_dump() for p in proposals], separators=(",", ":"))
    user = f"SNAPSHOT_JSON:\n{snapshot.model_json()}\nPROPOSALS_JSON:\n{props}\n"
    return system, user


def single_prompt_prompts(snapshot: DailyContextSnapshot):
    system = ("You are a daily planner. Produce one balanced, realistic time-blocked schedule of non-meeting blocks for the "
              "rest of the day.\n\n"
              f"{constraint_text(snapshot)}\n\n"
              'Reply with ONLY JSON: {"blocks":[{"start","end","title","kind","task_id","reason"}],"decisions":[],"deferred_task_ids":[]}')
    user = f"SNAPSHOT_JSON:\n{snapshot.model_json()}\n"
    return system, user


def repair_prompts(snapshot: DailyContextSnapshot, blocks_json: str, issues: List[Issue]):
    system = ("You repair a daily schedule. A program found HARD-rule violations. Fix ONLY those violations by moving, shortening "
              "or removing the blocks involved, using free_windows. Do NOT add new blocks, lunch, buffers or breaks, and do not "
              "change blocks that are not involved. Return the COMPLETE corrected list of non-meeting blocks.\n\n"
              f"{constraint_text(snapshot)}\n\n"
              'Reply with ONLY JSON: {"blocks":[{"start","end","title","kind","task_id","reason"}],"decisions":[],"deferred_task_ids":[]}')
    user = (f"SNAPSHOT_JSON:\n{snapshot.model_json()}\nCURRENT_BLOCKS_JSON:\n{blocks_json}\n"
            f"ISSUES_JSON:\n{json.dumps([i.model_dump() for i in issues], separators=(',', ':'))}\n")
    return system, user
