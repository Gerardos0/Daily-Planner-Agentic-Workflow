"""Persona agents, orchestrator, single-prompt baseline, and LLM repair. Each is an independent LLM call."""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

from .assemble import to_model_blocks
from .config import PERSONAS, Settings
from .llm import LLMClient, call_model
from .prompts import orchestrator_prompts, persona_prompts, repair_prompts, single_prompt_prompts
from .schemas import (Block, DailyContextSnapshot, Issue, OrchestratorOutput, PersonaProposal, RawPlan)


class Cancelled(Exception):
    """Raised between model calls when a local planning job is cancelled."""


def _checkpoint(cancel_event, on_event, stage, progress):
    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled("Job cancelled")
    if on_event is not None:
        on_event(stage, progress)


def run_persona(llm: LLMClient, persona: str, snapshot: DailyContextSnapshot, settings: Settings, seed: Optional[int],
                cancel_event=None, on_event=None, progress=0.0):
    _checkpoint(cancel_event, on_event, persona.replace("_", " ").title(), progress)
    system, user = persona_prompts(persona, snapshot)
    obj, err, log = call_model(llm, f"persona:{persona}", system, user, PersonaProposal, seed, settings.format_retries)
    if obj is None:
        obj = PersonaProposal(persona=persona, warnings=[f"{persona} agent failed: {err}"])
    obj.persona = persona
    obj.proposed_blocks = obj.proposed_blocks[: snapshot.prefs.max_blocks_per_persona]
    return obj, log, err


def generate_council(snapshot: DailyContextSnapshot, llm: LLMClient, settings: Settings, seed: Optional[int] = None,
                     on_event=None, cancel_event=None) -> RawPlan:
    """Condition C raw output: 4 independent persona calls + 1 orchestrator call."""
    t0 = time.perf_counter()
    proposals: List[PersonaProposal] = []
    call_log: list = []
    warnings: List[str] = []

    def one(item):
        i, p = item
        return run_persona(llm, p, snapshot, settings, seed, cancel_event, on_event, i / 6)

    if settings.parallel_personas:
        with ThreadPoolExecutor(max_workers=len(PERSONAS)) as ex:
            results = list(ex.map(one, enumerate(PERSONAS)))
    else:
        results = [one((i, p)) for i, p in enumerate(PERSONAS)]
    for prop, log, err in results:
        proposals.append(prop)
        call_log += log
        if err:
            warnings.append(f"{prop.persona} agent output unusable ({err}); council continued without it.")

    _checkpoint(cancel_event, on_event, "Orchestrator", 4 / 6)
    system, user = orchestrator_prompts(snapshot, proposals)
    out, err, log = call_model(llm, "orchestrator", system, user, OrchestratorOutput, seed, settings.format_retries)
    call_log += log
    parse_failed = out is None
    if parse_failed:
        warnings.append(f"orchestrator output unusable ({err}).")
        out = OrchestratorOutput()
    return RawPlan(label="council", mode=snapshot.mode, blocks=out.blocks, decisions=out.decisions, proposals=proposals,
                   deferred_task_ids=out.deferred_task_ids, parse_failed=parse_failed, llm_calls=len(call_log),
                   runtime_s=time.perf_counter() - t0, warnings=warnings, call_log=call_log)


def generate_single_prompt(snapshot: DailyContextSnapshot, llm: LLMClient, settings: Settings, seed: Optional[int] = None) -> RawPlan:
    """Condition A raw output: one prompt with the same snapshot and the same constraint text."""
    t0 = time.perf_counter()
    system, user = single_prompt_prompts(snapshot)
    out, err, log = call_model(llm, "single_prompt", system, user, OrchestratorOutput, seed, settings.format_retries)
    warnings = []
    if out is None:
        warnings.append(f"single-prompt output unusable ({err}).")
        out = OrchestratorOutput()
    return RawPlan(label="single_prompt", mode=snapshot.mode, blocks=out.blocks, decisions=out.decisions, parse_failed=out.blocks == [] and err is not None,
                   llm_calls=len(log), runtime_s=time.perf_counter() - t0, warnings=warnings, call_log=log)


def llm_repair(snapshot: DailyContextSnapshot, blocks: List[Block], issues: List[Issue], llm: LLMClient,
               settings: Settings, seed: Optional[int]):
    """Targeted repair call. Returns (new ModelBlocks or None, call_log)."""
    cur = json.dumps([m.model_dump() for m in to_model_blocks(blocks)], separators=(",", ":"))
    system, user = repair_prompts(snapshot, cur, issues)
    out, err, log = call_model(llm, "repair", system, user, OrchestratorOutput, seed, settings.format_retries)
    return (out.blocks if out is not None else None), log
