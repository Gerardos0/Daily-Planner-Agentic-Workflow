"""Central settings. Everything the benchmark needs to be reproducible lives here."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

PERSONAS = ("work", "productivity", "mental_health", "physical_health")

PERSONA_LABELS = {
    "work": "Work",
    "productivity": "Productivity",
    "mental_health": "Mental Health",
    "physical_health": "Physical Health",
}

# Orchestrator weights per priority mode. Balanced is used for the main benchmark.
MODE_WEIGHTS = {
    "balanced": {"work": 1.0, "productivity": 1.0, "mental_health": 1.0, "physical_health": 1.0},
    "deadline": {"work": 2.0, "productivity": 1.25, "mental_health": 0.75, "physical_health": 0.75},
}


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    model: str = field(default_factory=lambda: _env("PLANNER_MODEL", "qwen2.5:7b-instruct"))
    host: str = field(default_factory=lambda: _env("OLLAMA_HOST", "http://localhost:11434"))
    temperature: float = 0.2
    seeds: tuple = (42, 43, 44)
    num_ctx: int = 8192
    num_predict: int = 1200
    request_timeout_s: int = 900
    max_repair_passes: int = 2
    format_retries: int = 1
    parallel_personas: bool = False
    connector_timeout_s: float = 5.0
