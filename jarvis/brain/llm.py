"""The one door to the brain. Local Ollama today; any other provider plugs in here later (plan.md Phase 7).

Lessons from the PDF pack, kept: thinking off (think=False), a generous token budget, and one retry
with a bigger budget if the reply comes back empty.
"""

from __future__ import annotations

from typing import Iterator

import ollama

from jarvis.config import Settings

SEED = 7  # same question, same sources → same answer (repeatable, and evaluations mean something)
KEEP_ALIVE = -1  # keep the brain loaded between questions (a number: Ollama rejects "-1")


def chat(settings: Settings, messages: list[dict], max_tokens: int = 600, temperature: float = 0.2,
         json_mode: bool = False) -> str:
    options = {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 16384, "seed": SEED}
    for attempt in range(2):
        reply = ollama.chat(model=settings.brain_model, messages=messages, think=False, options=options,
                            keep_alive=KEEP_ALIVE, format="json" if json_mode else None)
        text = (reply.message.content or "").strip()
        if text:
            return text
        options["num_predict"] = max_tokens * 2  # an empty reply means the budget ran out: retry once
    return ""


def stream(settings: Settings, messages: list[dict], max_tokens: int = 600, temperature: float = 0.2) -> Iterator[str]:
    options = {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 16384, "seed": SEED}
    for part in ollama.chat(model=settings.brain_model, messages=messages, think=False, options=options,
                            keep_alive=KEEP_ALIVE, stream=True):
        piece = part.message.content or ""
        if piece:
            yield piece
