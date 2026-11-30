"""Merge calendar meetings (immutable, added by code) + locked history + model-proposed blocks."""
from __future__ import annotations

from typing import List

from .schemas import Block, DailyContextSnapshot, ModelBlock


def assemble(snapshot: DailyContextSnapshot, model_blocks: List[ModelBlock]) -> List[Block]:
    blocks: List[Block] = []
    for ev in snapshot.calendar:
        blocks.append(Block(start=ev.start, end=ev.end, title=ev.title, kind="meeting", ref_id=ev.id, fixed=True))
    for lb in snapshot.locked_blocks:
        blocks.append(lb.model_copy(update={"locked": True}))
    for mb in model_blocks:
        data = mb.model_dump()
        blocks.append(Block(**data))
    blocks.sort(key=lambda b: (b.start_min, b.end_min))
    for i, b in enumerate(blocks, 1):
        b.id = f"b{i:02d}"
    return blocks


def flexible(blocks: List[Block]) -> List[Block]:
    return [b for b in blocks if not (b.fixed or b.locked)]


def to_model_blocks(blocks: List[Block]) -> List[ModelBlock]:
    return [ModelBlock(**{k: getattr(b, k) for k in ("start", "end", "title", "kind", "task_id", "reason")})
            for b in flexible(blocks)]
