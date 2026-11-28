"""Phase 0 verification: proves every engine Jarvis depends on actually works on this Mac.

Real calls only, no mocks. The first run downloads the speech models (about 2 GB) into the
Hugging Face cache; later runs are offline-capable and show the real warm speed.

    uv run python steps/phase-0/verify.py            # all checks
    uv run python steps/phase-0/verify.py --quick    # skip the speech models

Exit code is non-zero if any check FAILs. WARN does not fail the run.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

# Pinned model identifiers. Change them here and in install.sh together.
EMBED_MODEL = "bge-m3"
EMBED_DIM = 1024
TTS_MODEL = "mlx-community/Kokoro-82M-bf16"
TTS_VOICE = "bm_george"  # British male, for the butler
STT_MODEL = "mlx-community/parakeet-tdt-0.6b-v2"
LOOP_SENTENCE = "Good evening. The local voice and the local ears agree with each other."

results: list[tuple[str, str, str]] = []  # (status, name, detail)
timings: dict[str, float] = {}


def record(status: str, name: str, detail: str = "") -> None:
    results.append((status, name, detail))
    mark = {"PASS": "\033[32m✔\033[0m", "WARN": "\033[33m!\033[0m", "FAIL": "\033[31m✘\033[0m"}[status]
    print(f"  {mark} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def check(name: str, warn_only: bool = False):
    """Decorator: run a check, turn exceptions into FAIL (or WARN) with the error text."""

    def wrap(fn):
        def run(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - report every failure plainly
                record("WARN" if warn_only else "FAIL", name, f"{type(exc).__name__}: {exc}")
                return None

        return run

    return wrap


def brain_model() -> str:
    """Model choice written by install.sh (RAM-based), else the plan default."""
    env_file = Path(__file__).resolve().parents[2] / ".jarvis-machine.env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("JARVIS_BRAIN_MODEL="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("JARVIS_BRAIN_MODEL", "gemma4:26b")


# ---------------------------------------------------------------- checks


@check("Machine is Apple Silicon macOS")
def check_machine():
    ok = platform.system() == "Darwin" and platform.machine() == "arm64"
    ram_gb = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"])) / 2**30
    chip = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    record("PASS" if ok else "FAIL", "Machine is Apple Silicon macOS", f"{chip}, {ram_gb:.0f} GB")


@check("Python 3.12")
def check_python():
    v = sys.version_info
    record("PASS" if (v.major, v.minor) == (3, 12) else "FAIL", "Python 3.12", platform.python_version())


@check("ffmpeg on PATH")
def check_ffmpeg():
    path = shutil.which("ffmpeg")
    record("PASS" if path else "FAIL", "ffmpeg on PATH", path or "brew install ffmpeg")


@check("Ollama server answers")
def check_ollama():
    import ollama

    names = {m.model for m in ollama.list().models}
    record("PASS", "Ollama server answers", f"{len(names)} models installed")
    for model in (brain_model(), EMBED_MODEL):
        if any(n == model or n == f"{model}:latest" for n in names):
            record("PASS", f"Model present: {model}")
        else:
            record("FAIL", f"Model present: {model}", f"run: ollama pull {model}")


@check("Brain replies with thinking off")
def check_brain():
    import ollama

    model = brain_model()
    ollama.generate(model=model, prompt="", keep_alive="10m")  # load into memory, untimed
    t0 = time.perf_counter()
    reply = ollama.chat(
        model=model,
        messages=[{"role": "user", "content": "Say good evening in one short sentence, like a butler."}],
        think=False,
        options={"num_predict": 60},
    )
    secs = time.perf_counter() - t0
    text = (reply.message.content or "").strip()
    timings["think"] = secs
    if text:
        record("PASS", "Brain replies with thinking off", f"{model}, {secs:.2f}s warm: {text[:70]!r}")
    else:
        record("FAIL", "Brain replies with thinking off", "empty reply; the model spent its budget thinking")


@check("Embeddings")
def check_embed():
    import ollama

    t0 = time.perf_counter()
    out = ollama.embed(model=EMBED_MODEL, input=["Silva Purchase Request", "SPR matching workflow"])
    secs = time.perf_counter() - t0
    a, b = (np.array(v) for v in out.embeddings)
    sim = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
    ok = len(a) == EMBED_DIM
    record("PASS" if ok else "FAIL", "Embeddings", f"dim {len(a)}, related-phrase similarity {sim:.2f}, {secs:.2f}s")


@check("Document parsing (markitdown)")
def check_markitdown():
    from markitdown import MarkItDown

    root = Path(os.environ.get("JARVIS_ROOT", "~/silvatree")).expanduser()
    sample = next(iter(sorted(root.glob("silvatree-docs/_source/company/legal/**/*.docx"))), None) if root.exists() else None
    if sample is None:
        record("WARN", "Document parsing (markitdown)", f"no sample .docx found under {root}; set JARVIS_ROOT")
        return
    t0 = time.perf_counter()
    text = MarkItDown().convert(str(sample)).text_content
    secs = time.perf_counter() - t0
    ok = len(text) > 500
    record("PASS" if ok else "FAIL", "Document parsing (markitdown)", f"{sample.name}: {len(text):,} chars in {secs:.2f}s")


@check("Vector store (LanceDB) with full-text search")
def check_lancedb():
    import lancedb
    from lancedb.index import FTS

    with tempfile.TemporaryDirectory() as tmp:
        db = lancedb.connect(tmp)
        rows = [
            {"id": 1, "text": "Silva Purchase Request matching workflow", "vector": [1.0, 0.0, 0.0]},
            {"id": 2, "text": "BBX overdue fee interest", "vector": [0.0, 1.0, 0.0]},
        ]
        table = db.create_table("t", data=rows)
        table.create_index("text", config=FTS())
        vec_hit = table.search([0.9, 0.1, 0.0]).limit(1).to_list()[0]["id"]
        fts_hit = table.search("overdue", query_type="fts").limit(1).to_list()[0]["id"]
    ok = vec_hit == 1 and fts_hit == 2
    record("PASS" if ok else "FAIL", "Vector store (LanceDB) with full-text search", f"vector hit {vec_hit}, keyword hit {fts_hit}")


@check("Wake word model (openWakeWord hey_jarvis)")
def check_wake():
    import openwakeword
    from openwakeword.model import Model

    path = openwakeword.models["hey_jarvis"]["model_path"]
    model = Model(wakeword_model_paths=[path])
    silence = np.zeros(1280, dtype=np.int16)  # one 80 ms frame at 16 kHz
    score = max(model.predict(silence).values())
    record("PASS" if score < 0.5 else "FAIL", "Wake word model (openWakeWord hey_jarvis)", f"silence score {score:.3f} (should be near 0)")


@check("Microphone and speakers visible", warn_only=True)
def check_audio_devices():
    import sounddevice as sd

    inp = sd.query_devices(kind="input")
    out = sd.query_devices(kind="output")
    record("PASS", "Microphone and speakers visible", f"in: {inp['name']} | out: {out['name']}")


def write_wav(path: Path, audio: np.ndarray, rate: int) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


@check("Voice (Kokoro TTS)")
def check_tts(out_path: Path) -> Path | None:
    from mlx_audio.tts.utils import load

    model = load(TTS_MODEL)
    list(model.generate(text="Warm up.", voice=TTS_VOICE, lang_code="b"))  # warm, untimed
    t0 = time.perf_counter()
    chunks, rate = [], 24000
    for r in model.generate(text=LOOP_SENTENCE, voice=TTS_VOICE, lang_code="b"):
        chunks.append(np.array(r.audio, dtype=np.float32).reshape(-1))
        rate = r.sample_rate
    secs = time.perf_counter() - t0
    audio = np.concatenate(chunks)
    write_wav(out_path, audio, rate)
    duration = len(audio) / rate
    timings["speak"] = secs
    record("PASS", "Voice (Kokoro TTS)", f"{duration:.1f}s of audio in {secs:.2f}s ({duration / secs:.0f}x real time), voice {TTS_VOICE}")
    return out_path


@check("Ears (Parakeet STT) + voice/ears loop")
def check_stt(wav: Path):
    from parakeet_mlx import from_pretrained

    model = from_pretrained(STT_MODEL)
    model.transcribe(str(wav))  # warm, untimed
    t0 = time.perf_counter()
    text = model.transcribe(str(wav)).text.strip()
    secs = time.perf_counter() - t0
    timings["hear"] = secs

    def words(s: str) -> set[str]:
        return {w.strip(".,!?").lower() for w in s.split()}

    overlap = len(words(text) & words(LOOP_SENTENCE)) / len(words(LOOP_SENTENCE))
    status = "PASS" if overlap >= 0.8 else "FAIL"
    record(status, "Ears (Parakeet STT) + voice/ears loop", f"{secs:.2f}s, {overlap:.0%} word match: {text!r}")


# ---------------------------------------------------------------- main


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="skip the speech model checks")
    args = parser.parse_args()

    print("\nJarvis · Phase 0 verification\n")
    for fn in (check_machine, check_python, check_ffmpeg, check_ollama, check_brain, check_embed,
               check_markitdown, check_lancedb, check_wake, check_audio_devices):
        fn()
    if not args.quick:
        with tempfile.TemporaryDirectory() as tmp:
            wav = check_tts(Path(tmp) / "loop.wav")
            if wav:
                check_stt(wav)

    passed = sum(s == "PASS" for s, *_ in results)
    failed = sum(s == "FAIL" for s, *_ in results)
    warned = sum(s == "WARN" for s, *_ in results)
    if timings:
        parts = " · ".join(f"{k} {v:.2f}s" for k, v in timings.items())
        print(f"\nLATENCY (warm): {parts}")
    print(f"SUMMARY: {passed} pass, {failed} fail, {warned} warn\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
