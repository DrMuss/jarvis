"""`jarvis preflight`: run every live chain end to end and print a verdict (plan.md Phase 5, PDF Prompt 07).

Not unit tests, not mocks: real calls against the real index, brain, voice and ears, because the
failures that hurt are the ones where every unit test passes and a real chain is dead.

FAIL = Jarvis is broken or unsafe. WARN = degraded but usable. Exit code 1 on any FAIL.
"Done" means preflight passed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from jarvis.config import FORBIDDEN_DIRS, Settings

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
LOOP_SENTENCE = "The joining fee is two percent of declared expenses, with a minimum of two hundred pounds."
KNOWN_QUESTION = "What is the monthly platform fee?"


HISTORY_WORDS = re.compile(r"\b(old|older|earlier|previous|previously|superseded|outdated|v7\.1|version 7\.1|was|were|used to|formerly|FAQ|before)\b", re.I)


def _presents_as_current(sentence: str, figure: str) -> bool:
    """True if a sentence states `figure` as today's value, not as history ("older documents said £30")."""
    return figure in sentence and not HISTORY_WORDS.search(sentence)


@dataclass
class Result:
    status: str
    name: str
    detail: str = ""


@dataclass
class Preflight:
    settings: Settings
    quick: bool = False
    results: list[Result] = field(default_factory=list)
    budget: dict[str, float] = field(default_factory=dict)
    printer: object = print
    _store: object = None
    _voice: object = None
    _transcriber: object = None

    def record(self, status: str, name: str, detail: str = "") -> None:
        self.results.append(Result(status, name, detail))
        mark = {PASS: "\033[32m✔\033[0m", WARN: "\033[33m!\033[0m", FAIL: "\033[31m✘\033[0m"}[status]
        self.printer(f"  {mark} {name}" + (f"  \033[2m({detail})\033[0m" if detail else ""))

    def check(self, name: str, fn, *, warn_only: bool = False) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none stops the run
            self.record(WARN if warn_only else FAIL, name, f"{type(exc).__name__}: {str(exc).splitlines()[0][:160] if str(exc) else ''}")

    # ------------------------------------------------------------------ the checks, in order
    def run(self) -> int:
        s = self.settings
        self.printer(f"\nJarvis preflight · {s.root}\n")
        self.printer("Brain and index")
        self.check("Ollama answers on localhost", self.ollama)
        self.check("Index exists and is current", self.index)
        self.check("Search returns results", self.search)
        self.check("Answer: well-formed, cited, correct current fee", self.answer)
        self.check("Persona fits the budget", self.persona)
        self.printer("\nSafety")
        self.check("Forbidden folders are outside the searched folder", self.forbidden)
        self.check("No credential-pattern files in the index", self.credentials)
        self.check("Credential values are redacted before the brain sees them", self.redaction)
        self.check("Version registry is consistent", self.registry, warn_only=True)
        self.check("Brain endpoint is this machine", self.local_endpoint)
        self.check("Companion page loads nothing from the internet", self.page_local)
        self.check("A watched answer stays on this machine", self.stays_local)
        if not self.quick:
            self.printer("\nVoice and ears")
            self.check("Voice renders real audio", self.voice)
            self.check("Mute law: a muted speaker never opens the output device", self.mute)
            self.check("Loop: Jarvis's voice → Whisper → the same words", self.loop)
            self.check("Wake word: 'Hey Jarvis' wakes, a plain sentence does not", self.wake)
            self.check("End to end: answer streamed into the voice, first word and gaps", self.streamed)
            self.check("Microphone and speakers present", self.devices, warn_only=True)
            self.check("Models are on disk (works offline)", self.offline_models, warn_only=True)
        self.check("Disk space", self.disk, warn_only=True)
        return self.summary()

    # ---- brain and index
    def ollama(self) -> None:
        import ollama

        names = {m.model for m in ollama.list().models}
        missing = [m for m in (self.settings.brain_model, self.settings.embed_model)
                   if not ({m, f"{m}:latest"} & names)]
        if missing:
            self.record(FAIL, "Ollama answers on localhost", "missing models; run: " + "; ".join(f"ollama pull {m}" for m in missing))
        else:
            self.record(PASS, "Ollama answers on localhost", f"{self.settings.brain_model} + {self.settings.embed_model}")

    def _store_(self):
        if self._store is None:
            from jarvis.index.store import Store

            self._store = Store(self.settings.data_dir)
        return self._store

    def index(self) -> None:
        from jarvis.ingest.walker import walk

        store = self._store_()
        stats = store.stats()
        if stats["chunks"] == 0:
            self.record(FAIL, "Index exists and is current", "empty index; run: uv run jarvis index")
            return
        known = {r["rel"]: (r["size"], r["mtime_ns"]) for r in store.db.execute("SELECT rel, size, mtime_ns FROM files")}
        changed = new = 0
        for entry in walk(self.settings):
            if entry.rel not in known:
                new += 1
            elif known[entry.rel] != (entry.size, entry.mtime_ns):
                changed += 1
        detail = f"{stats['documents']:,} documents · {stats['chunks']:,} chunks"
        if new or changed:
            self.record(WARN, "Index exists and is current", f"{detail}; {new} new and {changed} changed files since the last index: run uv run jarvis index")
        else:
            self.record(PASS, "Index exists and is current", detail)

    def search(self) -> None:
        from jarvis.search.retrieve import search

        started = time.perf_counter()
        hits = search(self.settings, "cooling-off period refund of the joining fee", k=5, store=self._store_())
        seconds = time.perf_counter() - started
        self.budget["search"] = seconds
        ok = hits and any("terms-and-conditions" in h.rel for h in hits)
        self.record(PASS if ok else FAIL, "Search returns results", f"{len(hits)} hits in {seconds:.2f}s; T&Cs {'found' if ok else 'NOT found'}")

    def answer(self) -> None:
        from jarvis.answer import ask

        answer = ask(self.settings, KNOWN_QUESTION, store=self._store_())
        t = answer.seconds
        self.budget.update({"plan": t.get("plan", 0.0), "think (whole answer)": t.get("think", 0.0)})
        problems = []
        if not answer.text:
            problems.append("empty answer")
        if not answer.cited:
            problems.append("no citations")
        if "£20" not in answer.text:
            problems.append("current fee (£20, v7.3) not stated")
        if any(_presents_as_current(sentence, "£30") for sentence in re.split(r"(?<=[.!?])\s+", answer.text)):
            problems.append("states the superseded £30 as current")
        detail = f"{len(answer.sources)} sources, cited {answer.cited}, {sum(t.values()):.2f}s"
        self.record(FAIL if problems else PASS, "Answer: well-formed, cited, correct current fee", "; ".join(problems) or detail)

    def persona(self) -> None:
        from jarvis.brain.persona import PERSONA, word_count

        words = word_count(PERSONA)
        self.record(PASS if words < 300 else WARN, "Persona fits the budget", f"{words} words (budget 300)")

    # ---- safety
    def forbidden(self) -> None:
        found = [str(p) for name in FORBIDDEN_DIRS for p in self.settings.root.rglob(name) if p.is_dir() and "node_modules" not in p.parts]
        self.record(FAIL if found else PASS, "Forbidden folders are outside the searched folder",
                    "found: " + ", ".join(found) if found else ", ".join(sorted(FORBIDDEN_DIRS)) + " not present")

    def credentials(self) -> None:
        from jarvis.ingest.walker import is_credential_name

        store = self._store_()
        leaked = [r["rel"] for r in store.db.execute("SELECT rel FROM files WHERE kind != 'skip'") if is_credential_name(Path(r["rel"]).name)]
        skipped = store.db.execute("SELECT COUNT(*) FROM files WHERE reason = 'credential safety net'").fetchone()[0]
        self.record(FAIL if leaked else PASS, "No credential-pattern files in the index",
                    "indexed: " + ", ".join(leaked[:5]) if leaked else f"{skipped} credential-pattern file(s) skipped")

    def redaction(self) -> None:
        from jarvis.answer import Source, _format_source
        from jarvis.search.retrieve import Hit

        store = self._store_()
        rows = [r for r in store.chunks.search().where("text LIKE '%apikey%' OR text LIKE '%Password%' OR text LIKE '%password =%'")
                .select(["rel", "title", "heading", "page", "text", "authority", "era", "sha256"]).limit(200).to_list()]
        pattern = re.compile(r"(pass(word|wd)?|api[_ -]?key)\s*[:=]\s*['\"]?(?!\[redacted\])[^\s'\"<>,;]{6,}", re.I)
        leaks = 0
        for r in rows:
            formatted = _format_source(Source(1, Hit(r["rel"], r["title"], r["heading"], r["page"], r["text"], 0.0, r["authority"], r["era"]), ""))
            leaks += bool(pattern.search(formatted))
        self.record(FAIL if leaks else PASS, "Credential values are redacted before the brain sees them",
                    f"{leaks} unredacted of {len(rows)} passages that mention passwords/keys" if leaks else f"{len(rows)} passages mentioning passwords/keys, all redacted")

    def registry(self) -> None:
        from jarvis.versions import registry

        documents = registry.load(self.settings)
        if not documents:
            self.record(WARN, "Version registry is consistent", "no registry yet: run jarvis versions scan, review, jarvis versions accept")
            return
        missing = [rel for rel in documents if not (self.settings.root / rel).exists()]
        families = {e.get("family") for e in documents.values()}
        no_canonical = [f for f in families if f and not any(e.get("family") == f and e.get("status") == "canonical" for e in documents.values())]
        problems = []
        if missing:
            problems.append(f"{len(missing)} paths no longer exist (moved?), e.g. {missing[0]}: re-run versions scan/accept")
        if no_canonical:
            problems.append(f"{len(no_canonical)} families without a canonical document")
        self.record(WARN if problems else PASS, "Version registry is consistent",
                    "; ".join(problems) or f"{len(documents)} documents in {len(families)} families")

    def local_endpoint(self) -> None:
        host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        local = re.match(r"^(https?://)?(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(:\d+)?/?$", host)
        self.record(PASS if local else FAIL, "Brain endpoint is this machine", host)

    def stays_local(self) -> None:
        """A light drill: watch one search + answer (the full spoken drill is `jarvis drill`)."""
        from jarvis.answer import ask
        from jarvis.netwatch import Watcher

        offline = os.environ.get("HF_HUB_OFFLINE") == "1"
        with Watcher() as watcher:
            ask(self.settings, "What happens to members' SILVA if Silvatree goes bust?", store=self._store_())
            time.sleep(0.3)
        external = watcher.external()
        problems = [f"{c.host}:{c.port} ({c.via})" for c in external] + ([] if offline else ["HF_HUB_OFFLINE is not set"])
        self.record(FAIL if external else (WARN if problems else PASS), "A watched answer stays on this machine",
                    "; ".join(problems) or f"{len(watcher.connections)} connections observed, all to 127.0.0.1 · offline mode on")

    def page_local(self) -> None:
        from jarvis.web.server import STATIC

        external = []
        for page in STATIC.rglob("*"):
            if page.suffix in (".html", ".css") or (page.suffix == ".js" and "vendor" not in page.parts):
                if re.search(r"""(src|href)\s*=\s*["']https?://|@import\s+url\(\s*["']?https?://|fetch\(\s*["']https?://""", page.read_text()):
                    external.append(page.name)
        vendored = (STATIC / "vendor" / "VERSIONS.txt").exists()
        ok = not external and vendored
        self.record(PASS if ok else FAIL, "Companion page loads nothing from the internet",
                    "external references in: " + ", ".join(external) if external else ("3D library vendored, pinned in vendor/VERSIONS.txt" if vendored else "vendor/VERSIONS.txt missing"))

    # ---- voice and ears
    def _voice_(self):
        if self._voice is None:
            from jarvis.voice.tts import Voice

            self._voice = Voice(self.settings.data_dir / "tts-cache", voice=self.settings.voice).load()
        return self._voice

    def _transcriber_(self):
        if self._transcriber is None:
            from jarvis.voice.ears import Transcriber

            self._transcriber = Transcriber().load()
        return self._transcriber

    def voice(self) -> None:
        from jarvis.voice.tts import SAMPLE_RATE

        voice = self._voice_()
        started = time.perf_counter()
        audio = voice._render(f"Preflight at {time.strftime('%H:%M:%S')}: the voice is working.")  # uncached on purpose
        seconds = time.perf_counter() - started
        duration = len(audio) / SAMPLE_RATE
        ok = duration > 1.0 and float(np.abs(audio).max()) > 0.05
        self.record(PASS if ok else FAIL, "Voice renders real audio", f"{duration:.1f}s of speech in {seconds:.2f}s ({voice.voice})")

    def mute(self) -> None:
        from jarvis.voice.tts import Speaker

        speaker = Speaker(self._voice_(), mute=True)
        speaker.say("Silence, please.")
        stats = speaker.finish()
        ok = speaker._stream is None and stats.first_audio_at is not None
        self.record(PASS if ok else FAIL, "Mute law: a muted speaker never opens the output device",
                    "no device opened; timing still measured" if ok else "an output stream was opened")

    def _to_16k(self, audio: np.ndarray) -> np.ndarray:
        from scipy.signal import resample_poly

        return (np.clip(resample_poly(audio, 2, 3), -1, 1) * 32767).astype(np.int16)

    def loop(self) -> None:
        audio = self._to_16k(self._voice_().synth(LOOP_SENTENCE))
        self._transcriber_().transcribe(audio)                       # warm pass (first call compiles)
        started = time.perf_counter()
        heard = self._transcriber_().transcribe(audio)
        seconds = time.perf_counter() - started
        self.budget["hear (transcribe)"] = seconds

        def words(text: str) -> set[str]:
            return set(re.findall(r"[a-z]+", text.lower().replace("£200", "two hundred pounds").replace("2%", "two percent")))

        overlap = len(words(heard) & words(LOOP_SENTENCE)) / len(words(LOOP_SENTENCE))
        self.record(PASS if overlap >= 0.8 else FAIL, "Loop: Jarvis's voice → Whisper → the same words",
                    f"{overlap:.0%} match in {seconds:.2f}s: “{heard}”")

    def wake(self) -> None:
        import openwakeword
        from openwakeword.model import Model

        from jarvis.voice.ears import FRAME, WAKE_THRESHOLD

        def peak(text: str, voice: str) -> float:
            from mlx_audio.tts.utils import load  # a different voice stands in for the user

            tts = self._voice_()._model
            parts = [np.asarray(r.audio, dtype=np.float32).reshape(-1) for r in tts.generate(text=text, voice=voice, lang_code="b")]
            audio = np.concatenate([np.zeros(8000, np.int16), self._to_16k(np.concatenate(parts)), np.zeros(16000, np.int16)])
            audio = audio[: len(audio) // FRAME * FRAME]
            model = Model(wakeword_model_paths=[openwakeword.models["hey_jarvis"]["model_path"]])
            return max(max(model.predict(audio[i:i + FRAME]).values()) for i in range(0, len(audio), FRAME))

        woke, plain = peak("Hey Jarvis, what is the joining fee?", "bf_emma"), peak("What is the joining fee for a new member?", "bf_emma")
        ok = woke >= WAKE_THRESHOLD and plain < WAKE_THRESHOLD
        self.record(PASS if ok else FAIL, "Wake word: 'Hey Jarvis' wakes, a plain sentence does not", f"wake {woke:.2f} · plain {plain:.2f} (threshold {WAKE_THRESHOLD})")

    def streamed(self) -> None:
        from jarvis.answer import ask
        from jarvis.voice.speech_text import FIRST_CHUNK_MIN, StreamPacker
        from jarvis.voice.tts import Speaker

        speaker, packer = Speaker(self._voice_(), mute=True), StreamPacker(first_chunk_min=FIRST_CHUNK_MIN)
        started = time.perf_counter()
        ask(self.settings, "If a new member changes their mind, can they get their joining fee back?", store=self._store_(),
            on_token=lambda piece: [speaker.say(c) for c in packer.feed(piece)])
        for chunk in packer.flush():
            speaker.say(chunk)
        stats = speaker.finish()
        first = stats.first_audio_at - started if stats.first_audio_at else None
        self.budget["question → first word"] = first or 0.0
        status = FAIL if first is None else (WARN if stats.underruns else PASS)
        self.record(status, "End to end: answer streamed into the voice, first word and gaps",
                    f"first word {first:.2f}s after the question · {stats.chunks} chunks, {stats.audio_seconds:.0f}s of speech · "
                    + ("no gaps" if not stats.underruns else f"{stats.underruns} gaps ({stats.underrun_seconds:.2f}s)") if first else "no audio")

    def devices(self) -> None:
        import sounddevice as sd

        mic, out = sd.query_devices(kind="input")["name"], sd.query_devices(kind="output")["name"]
        tip = " (speakers: headphones avoid self-interruption)" if "speaker" in out.lower() else ""
        self.record(PASS, "Microphone and speakers present", f"in: {mic} · out: {out}{tip}")

    def offline_models(self) -> None:
        cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
        wanted = ["mlx-community--Kokoro-82M-bf16", "mlx-community--whisper-large-v3-turbo"]
        missing = [w for w in wanted if not (cache / f"models--{w}").exists()]
        self.record(WARN if missing else PASS, "Models are on disk (works offline)",
                    "not cached: " + ", ".join(missing) if missing else "voice and ears models cached; Ollama models local")

    def disk(self) -> None:
        free = shutil.disk_usage(self.settings.data_dir if self.settings.data_dir.exists() else Path.home()).free / 2**30
        self.record(PASS if free > 10 else WARN, "Disk space", f"{free:.0f} GB free")

    # ------------------------------------------------------------------ verdict
    def summary(self) -> int:
        from jarvis.voice.ears import FINISH_MS, SILENCE_MS

        counts = {k: sum(r.status == k for r in self.results) for k in (PASS, FAIL, WARN)}
        if self.budget:
            listening = (SILENCE_MS + FINISH_MS) / 1000
            hear = self.budget.get("hear (transcribe)", 0.0)
            first = self.budget.get("question → first word", 0.0)
            # transcription starts at the SILENCE_MS pause, so it overlaps the FINISH_MS wait
            hear_extra = max(0.0, hear - FINISH_MS / 1000)
            parts = [f"wait for you to finish {listening:.1f}s", f"hear {hear:.2f}s (during the wait; adds {hear_extra:.2f}s)"]
            if first:
                parts.append(f"plan+search+first sentence+voice {first:.2f}s")
                parts.append(f"= first word {listening + hear_extra + first:.1f}s after you stop talking")
            else:
                parts.append(f"plan {self.budget.get('plan', 0):.2f}s · search {self.budget.get('search', 0):.2f}s")
            self.printer("\nLATENCY BUDGET: " + " · ".join(parts))
        self.printer(f"SUMMARY: {counts[PASS]} pass, {counts[FAIL]} fail, {counts[WARN]} warn\n")
        report = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "budget": self.budget, "counts": counts,
                  "results": [r.__dict__ for r in self.results]}
        (self.settings.data_dir / "last-preflight.json").write_text(json.dumps(report, indent=1))
        return 1 if counts[FAIL] else 0
