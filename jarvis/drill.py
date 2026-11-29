"""`jarvis drill`: prove a conversation never leaves this machine (plan.md Phase 6, PDF Prompt 08).

Under the connection watcher, run one complete turn the way you'd use Jarvis:
  spoken question (synthetic voice) → wake word → finish window → Whisper → plan → search → brain → voice
  plus a typed question through the companion page's server.
PASS only if every connection stayed on this machine AND the watcher's self-test proved it can see an
outside connection (a reserved TEST-NET address, 192.0.2.1, that no network routes; nothing is sent).
"""

from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np

from jarvis.config import REPO_DIR, Settings
from jarvis.netwatch import Watcher

QUESTION = "Hey Jarvis, what is the monthly platform fee?"
TYPED = "Can a new member get their joining fee back if they change their mind?"


def _user_speech(voice, text: str) -> np.ndarray:
    from scipy.signal import resample_poly

    from jarvis.voice.tts import _trim

    parts = [np.asarray(r.audio, dtype=np.float32).reshape(-1) for r in voice._model.generate(text=text, voice="bf_emma", lang_code="b")]
    audio = resample_poly(_trim(np.concatenate(parts), pad=600), 2, 3)
    return (np.clip(audio, -1, 1) * 32767).astype(np.int16)


def spoken_turn(settings: Settings, voice, transcriber, log) -> dict:
    from jarvis.answer import ask
    from jarvis.voice import ears as E
    from jarvis.voice.speech_text import FIRST_CHUNK_MIN, StreamPacker
    from jarvis.voice.tts import Speaker

    noise = lambda ms: np.random.default_rng(ms).normal(0, 30, int(E.SAMPLE_RATE * ms / 1000)).astype(np.int16)  # noqa: E731
    audio = np.concatenate([noise(400), _user_speech(voice, QUESTION), noise(2500)])
    audio = np.concatenate([audio, np.zeros((-len(audio)) % E.FRAME, np.int16)])
    ears, final = E.Ears(), None
    for i in range(0, len(audio), E.FRAME):
        for event in ears.process(audio[i:i + E.FRAME]):
            if event.kind == "final":
                final = event
    if final is None:
        raise RuntimeError("the ears did not hear the question")
    text = transcriber.transcribe(final.audio)
    log(f"    heard: {text}")
    speaker, packer = Speaker(voice, mute=True), StreamPacker(first_chunk_min=FIRST_CHUNK_MIN)
    answer = ask(settings, text, on_token=lambda p: [speaker.say(c) for c in packer.feed(p)])
    for chunk in packer.flush():
        speaker.say(chunk)
    stats = speaker.finish()
    log(f"    answered: {answer.text[:110]}…")
    log(f"    spoke {stats.chunks} chunks ({stats.audio_seconds:.0f}s, muted)")
    return {"heard": text, "answer": answer.text}


def typed_turn(settings: Settings, log) -> dict:
    from jarvis.web.server import Hub, make_handler

    hub = Hub(settings, mute=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(hub, port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        urllib.request.urlopen(base + "/").read()
        urllib.request.urlopen(base + "/api/galaxy").read()
        request = urllib.request.Request(base + "/api/ask", method="POST", data=json.dumps({"question": TYPED, "speak": False}).encode(),
                                         headers={"Origin": base, "Content-Type": "application/json"})
        answer = ""
        with urllib.request.urlopen(request) as response:
            for line in response.read().decode().splitlines():
                if line.startswith("data: "):
                    message = json.loads(line[6:])
                    if message["kind"] == "answer":
                        answer = message["text"]
        log(f"    page answered: {answer[:110]}…")
        return {"answer": answer}
    finally:
        httpd.shutdown()


def self_test(log) -> bool:
    """Prove the watcher sees outside connections: TEST-NET-1 (RFC 5737) is reserved and never routed."""
    with Watcher() as watcher:
        sock = socket.socket()
        sock.settimeout(0.5)
        try:
            sock.connect(("192.0.2.1", 9))
        except OSError:
            pass
        finally:
            sock.close()
        time.sleep(0.4)
    seen = {c.via for c in watcher.external() if c.host == "192.0.2.1"}
    log(f"    attempted 192.0.2.1:9 (reserved, unroutable) → seen by: {', '.join(sorted(seen)) or 'NOTHING'}")
    return "python" in seen


def internet_features() -> list[str]:
    """The honest list, read from the code: every place that can reach the internet, and when."""
    found = []
    url = re.compile(r"https?://(?!127\.0\.0\.1|localhost|\[::1\])[\w.-]+[^\s\"'`)>]*")
    # internet use that has no URL in the code: package managers and first-time model downloads
    commands = re.compile(r"\b(ollama pull|brew install|uv sync|uv add|uv python install|pip install|from_pretrained|snapshot_download|"
                          r"path_or_hf_repo|JARVIS_ALLOW_DOWNLOADS)\b")
    for path in sorted([*REPO_DIR.glob("jarvis/**/*.py"), *REPO_DIR.glob("jarvis/web/static/*.*"), *REPO_DIR.glob("steps/**/*"),
                        REPO_DIR / "pyproject.toml"]):
        if not path.is_file() or path.suffix in (".pyc",) or "vendor" in path.parts or path.name == "drill.py":
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith("//"):
                continue
            for match in url.finditer(line):
                found.append(f"{path.relative_to(REPO_DIR)}:{number}  {match.group(0)}")
            for match in commands.finditer(line):
                if path.suffix in (".sh", ".py") and "steps" in path.parts or match.group(1) == "JARVIS_ALLOW_DOWNLOADS":
                    found.append(f"{path.relative_to(REPO_DIR)}:{number}  {match.group(1)}")
    return found


def run(settings: Settings, log=print) -> int:
    from jarvis.voice.ears import Transcriber
    from jarvis.voice.tts import Voice

    log("\nJarvis drill: does a conversation leave this machine?\n")
    log("  loading the voice and the ears (before watching)…")
    voice = Voice(settings.data_dir / "tts-cache", voice=settings.voice).load()
    transcriber = Transcriber().load()

    log("\n  1. Watcher self-test")
    watcher_works = self_test(log)

    log("\n  2. One spoken turn and one typed turn, watched")
    started = time.perf_counter()
    with Watcher() as watcher:
        spoken_turn(settings, voice, transcriber, log)
        typed_turn(settings, log)
        time.sleep(0.4)
    seconds = time.perf_counter() - started
    external = watcher.external()
    by_layer = {}
    for c in watcher.connections:
        by_layer[c.via] = by_layer.get(c.via, 0) + 1
    log(f"    watched {seconds:.1f}s · {len(watcher.connections)} connection observations "
        f"({', '.join(f'{k}: {v}' for k, v in sorted(by_layer.items()))}), all to: "
        f"{', '.join(sorted({c.host for c in watcher.connections})) or 'none'}")

    log("\n  3. Hosts that are not this machine:")
    for c in external:
        log(f"    ✘ {c.host}:{c.port} via {c.via} ({c.where})")
    if not external:
        log("    (none)")

    log("\n  4. What still needs the internet (read from the code):")
    for line in internet_features():
        log(f"    · {line}")
    log("    → install-time only (steps/phase-0: Homebrew, Ollama model pulls, Python packages, first speech-model\n"
        "      downloads) plus the JARVIS_ALLOW_DOWNLOADS=1 escape hatch. At runtime Jarvis is offline by default\n"
        "      (HF_HUB_OFFLINE=1, telemetry off) and the page's Content-Security-Policy allows only 127.0.0.1.")

    passed = watcher_works and not external
    log(f"\nDRILL: {'PASS' if passed else 'FAIL'} · outside hosts: {len(external)} · watcher self-test: {'ok' if watcher_works else 'FAILED'}\n")
    report = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "passed": passed, "external": [c.__dict__ for c in external],
              "observations": len(watcher.connections), "self_test": watcher_works}
    (settings.data_dir / "last-drill.json").write_text(json.dumps(report, indent=1))
    return 0 if passed else 1
