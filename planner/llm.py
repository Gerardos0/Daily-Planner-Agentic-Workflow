"""LLM layer: client interface, Ollama client (local), structured-output call helper with format retry."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Tuple, Type

from pydantic import BaseModel, ValidationError

from .config import Settings


@dataclass
class LLMResult:
    text: str
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient(ABC):
    name = "llm"

    @abstractmethod
    def generate(self, role: str, system: str, user: str, schema: dict, seed: Optional[int] = None) -> LLMResult:
        ...


def inline_refs(schema: dict) -> dict:
    """Dereference $ref/$defs so the schema works with constrained decoding backends."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


class OllamaClient(LLMClient):
    """Local inference through Ollama's /api/chat with JSON-schema structured output. No cloud calls."""

    def __init__(self, settings: Settings):
        self.s = settings
        self.name = f"ollama:{settings.model}"

    def generate(self, role, system, user, schema, seed=None):
        body = {
            "model": self.s.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "format": inline_refs(schema),
            "options": {"temperature": self.s.temperature, "seed": seed if seed is not None else 0,
                        "num_ctx": self.s.num_ctx, "num_predict": self.s.num_predict},
        }
        req = urllib.request.Request(self.s.host.rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.s.request_timeout_s) as resp:
                data = json.loads(resp.read())
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Cannot reach Ollama at {self.s.host} ({exc}). Is `ollama serve` running and the model pulled?") from exc
        return LLMResult(text=data["message"]["content"], seconds=time.perf_counter() - t0,
                         prompt_tokens=data.get("prompt_eval_count", 0), completion_tokens=data.get("eval_count", 0))


def make_client(backend: str, settings: Settings, **kw) -> LLMClient:
    if backend == "ollama":
        return OllamaClient(settings)
    if backend == "mock":
        from .mock_llm import MockLLM
        return MockLLM(**kw)
    raise ValueError(f"unknown backend {backend!r}")


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def parse_json_model(text: str, cls: Type[BaseModel]) -> Tuple[Optional[BaseModel], Optional[str]]:
    t = _FENCE.sub("", text.strip())
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        a, b = t.find("{"), t.rfind("}")
        if a < 0 or b <= a:
            return None, "reply was not valid JSON"
        try:
            data = json.loads(t[a:b + 1])
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON ({exc.msg})"
    try:
        return cls.model_validate(data), None
    except ValidationError as exc:
        first = exc.errors()[0]
        return None, f"schema error at {'.'.join(str(x) for x in first['loc'])}: {first['msg']}"


def call_model(llm: LLMClient, role: str, system: str, user: str, cls: Type[BaseModel], seed: Optional[int],
               retries: int = 1):
    """Returns (parsed_or_None, error_or_None, call_log). Retries once on malformed output."""
    schema, prompt, log, err, obj = cls.model_json_schema(), user, [], None, None
    for attempt in range(retries + 1):
        try:
            res = llm.generate(role, system, prompt, schema, seed)
        except Exception as exc:  # noqa: BLE001
            log.append({"role": role, "attempt": attempt, "seconds": 0.0, "ok": False, "error": str(exc)})
            return None, f"LLM call failed: {exc}", log
        obj, err = parse_json_model(res.text, cls)
        log.append({"role": role, "attempt": attempt, "seconds": round(res.seconds, 3), "ok": obj is not None,
                    "error": err, "prompt_tokens": res.prompt_tokens, "completion_tokens": res.completion_tokens})
        if obj is not None:
            return obj, None, log
        prompt = user + f"\n\nYour previous reply was rejected: {err}. Reply again with ONLY valid JSON matching the schema."
    return None, err, log
