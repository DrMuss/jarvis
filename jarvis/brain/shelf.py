"""The brain shelf and the voice wardrobe: what Jarvis can run on this Mac, and switching between them.

Local only. Switching a brain pre-loads it (so the next answer isn't a cold start) and frees the old one.
A switch lasts until restart unless it is saved as this Mac's default (.jarvis-machine.env).
"""

from __future__ import annotations

import re
import time
from functools import lru_cache

import ollama

from jarvis.config import MACHINE_ENV, Settings

EMBEDDING = re.compile(r"bge|nomic|embed|minilm|e5-|gte-", re.I)

# English Kokoro voices (prefix: a = American, b = British; f/m = female/male)
VOICES = ["bm_george", "bm_lewis", "bm_daniel", "bm_fable", "bf_emma", "bf_isabella", "bf_alice", "bf_lily",
          "am_adam", "am_michael", "am_eric", "am_liam", "am_onyx", "am_echo", "am_fenrir", "am_puck",
          "af_heart", "af_bella", "af_nicole", "af_sarah", "af_sky", "af_nova", "af_alloy", "af_aoede",
          "af_jessica", "af_kore", "af_river"]


def describe_voice(name: str) -> str:
    accent = {"a": "American", "b": "British"}.get(name[0], "")
    gender = {"f": "female", "m": "male"}.get(name[1], "")
    return f"{name.split('_', 1)[1].title()} · {accent} {gender}".strip()


@lru_cache(maxsize=32)
def _details(model: str) -> dict:
    try:
        info = ollama.show(model)
    except Exception:
        return {}
    modelinfo = dict(getattr(info, "modelinfo", None) or {})
    params = next((v for k, v in modelinfo.items() if k.endswith("parameter_count")), None)
    context = next((v for k, v in modelinfo.items() if k.endswith("context_length")), None)
    details = getattr(info, "details", None)
    return {
        "parameters": f"{params / 1e9:.1f}B" if isinstance(params, (int, float)) else (getattr(details, "parameter_size", "") or ""),
        "context": int(context) if isinstance(context, (int, float)) else None,
        "quantization": getattr(details, "quantization_level", "") or "",
        "family": getattr(details, "family", "") or "",
    }


def shelf(settings: Settings) -> list[dict]:
    loaded = {m.model: m.size_vram for m in ollama.ps().models}
    brains = []
    for m in sorted(ollama.list().models, key=lambda m: -m.size):
        if EMBEDDING.search(m.model):
            continue
        name = m.model.removesuffix(":latest")
        brains.append({
            "model": name,
            "size_gb": round(m.size / 1e9, 1),
            "loaded": any(k.removesuffix(":latest") == name for k in loaded),
            "current": name == settings.brain_model,
            **_details(m.model),
        })
    return brains


def switch_brain(settings: Settings, model: str, make_default: bool = False) -> dict:
    """Switch, pre-load and free the old brain. Returns a receipt; never claims success it didn't get."""
    names = {b["model"] for b in shelf(settings)}
    if model not in names:
        return {"ok": False, "message": f"{model} isn't on this Mac's shelf. Installed: {', '.join(sorted(names))}."}
    old = settings.brain_model
    started = time.perf_counter()
    ollama.generate(model=model, prompt="", keep_alive=-1)          # load now, not on the next question
    seconds = time.perf_counter() - started
    settings.brain_model = model
    if old != model:
        try:
            ollama.generate(model=old, prompt="", keep_alive=0)        # free its memory
        except Exception:
            pass
    if make_default:
        save_default("JARVIS_BRAIN_MODEL", model)
    return {"ok": True, "message": f"Now thinking with {model} (loaded in {seconds:.1f}s)"
            + (", saved as this Mac's default." if make_default else ", until restart."), "seconds": round(seconds, 2)}


def pick_by_word(settings: Settings, word: str) -> str | None:
    """'fast' / 'small' → the smallest brain; 'big' / 'best' → the largest; otherwise a fuzzy name match."""
    brains = shelf(settings)
    if not brains:
        return None
    word = word.lower()
    if re.search(r"fast|quick|small|light|little", word):
        return min(brains, key=lambda b: b["size_gb"])["model"]
    if re.search(r"big|large|best|smart|full", word):
        return max(brains, key=lambda b: b["size_gb"])["model"]
    simple = re.sub(r"[^a-z0-9]", "", word)
    for b in brains:
        if simple and simple in re.sub(r"[^a-z0-9]", "", b["model"].lower()):
            return b["model"]
    return None


def save_default(key: str, value: str) -> None:
    lines = MACHINE_ENV.read_text().splitlines() if MACHINE_ENV.exists() else ["# Jarvis settings for this Mac (not shared)."]
    lines = [l for l in lines if not l.startswith(f"{key}=")] + [f"{key}={value}"]
    MACHINE_ENV.write_text("\n".join(lines) + "\n")
