"""Jarvis's voice: Kokoro-82M on MLX, in-process, loaded and warmed once.

Speaker pipeline:  say(chunk) → [text queue] → synth thread (Kokoro, disk cache) → [audio buffer] → play()
The synth thread runs ahead of playback, so chunk N+1 is being rendered while chunk N is heard.

THE MUTE LAW: there is exactly one function that sends audio to the speakers, `play()`. Mute is
checked inside it, so nothing can route around it. A muted Speaker still synthesises and still
"plays" in real time into a silent sink, so timing and gap measurements stay honest in tests.
"""

from __future__ import annotations

import hashlib
import queue
import threading
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MODEL = "mlx-community/Kokoro-82M-bf16"
VOICE = "bm_george"        # British male: the butler
LANG = "b"                 # British English pronunciation
SAMPLE_RATE = 24000
BLOCK = 1024               # playback block (~43 ms)
GAP_BETWEEN_CHUNKS_S = 0.12  # a natural breath between sentence chunks (not a stall)


class Voice:
    """Text → audio. Cached on disk by (model, voice, text), so repeated lines are instant."""

    def __init__(self, cache_dir: Path, model: str = MODEL, voice: str = VOICE, lang: str | None = None):
        self.model_id = model
        self.set_voice(voice, lang)
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._model = None
        self._lock = threading.Lock()   # MLX model calls are serialised

    def set_voice(self, voice: str, lang: str | None = None) -> None:
        """British voices (b…) speak British English, American voices (a…) American English."""
        self.voice = voice
        self.lang = lang or ("b" if voice.startswith("b") else "a")

    def load(self) -> "Voice":
        if self._model is None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                from mlx_audio.tts.utils import load

                self._model = load(self.model_id)
                import logging

                logging.getLogger("phonemizer").disabled = True   # harmless "words count mismatch" noise
                self._render("Ready.")   # warm: the first real line must not pay the compile cost
        return self

    def _key(self, text: str) -> Path:
        digest = hashlib.sha256(f"{self.model_id}|{self.voice}|{self.lang}|{text}".encode()).hexdigest()[:24]
        return self.cache_dir / f"{digest}.npy"

    def _render(self, text: str) -> np.ndarray:
        with self._lock:
            parts = [np.asarray(r.audio, dtype=np.float32).reshape(-1)
                     for r in self._model.generate(text=text, voice=self.voice, lang_code=self.lang)]
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def synth(self, text: str) -> np.ndarray:
        path = self._key(text)
        if path.exists():
            return np.load(path)
        self.load()
        audio = _trim(self._render(text))
        np.save(path, audio)
        return audio


def _trim(audio: np.ndarray, threshold: float = 0.003, pad: int = 1200) -> np.ndarray:
    """Remove leading/trailing silence (keeps ~50 ms), so chunk joins sound like speech, not stalls."""
    loud = np.flatnonzero(np.abs(audio) > threshold)
    if loud.size == 0:
        return audio
    return audio[max(0, loud[0] - pad): loud[-1] + pad]


# --------------------------------------------------------------------------- playback


@dataclass
class SpeechStats:
    chunks: int = 0
    audio_seconds: float = 0.0
    first_audio_at: float | None = None     # perf_counter when the first sample was played
    synth_seconds: list[float] = field(default_factory=list)
    underruns: int = 0                      # playback had to wait for audio mid-answer
    underrun_seconds: float = 0.0
    stopped: bool = False


class Speaker:
    def __init__(self, voice: Voice, mute: bool = False):
        self.voice = voice
        self.mute = mute
        self.stats = SpeechStats()
        self._text: queue.Queue[str | None] = queue.Queue()
        self._audio: queue.Queue[np.ndarray | None] = queue.Queue()
        self._current = np.zeros(0, dtype=np.float32)
        self._synth_done = threading.Event()
        self._play_done = threading.Event()
        self._stop = threading.Event()
        self._stream = None
        self._started_playing = False
        self._waiting_since: float | None = None
        self._lock = threading.Lock()
        threading.Thread(target=self._synth_loop, daemon=True).start()
        self.play()

    # ---- producer side
    def say(self, chunk: str) -> None:
        if chunk.strip() and not self._stop.is_set():
            self._text.put(chunk.strip())

    def finish(self, timeout: float = 120.0) -> SpeechStats:
        """No more text is coming: wait until everything has been spoken."""
        self._text.put(None)
        self._play_done.wait(timeout)
        self._close()
        return self.stats

    def stop(self) -> None:
        """Stop speaking now (barge-in: 'stop', 'wait')."""
        self._stop.set()
        self.stats.stopped = True
        with self._lock:
            self._current = np.zeros(0, dtype=np.float32)
        while not self._audio.empty():
            self._audio.get_nowait()
        self._play_done.set()
        self._close()

    # ---- synth thread: runs ahead of playback (prefetch)
    def _synth_loop(self) -> None:
        breath = np.zeros(int(GAP_BETWEEN_CHUNKS_S * SAMPLE_RATE), dtype=np.float32)
        first = True
        while True:
            text = self._text.get()
            if text is None or self._stop.is_set():
                break
            started = time.perf_counter()
            audio = self.voice.synth(text)
            self.stats.synth_seconds.append(time.perf_counter() - started)
            self.stats.chunks += 1
            self.stats.audio_seconds += len(audio) / SAMPLE_RATE
            self._audio.put(audio if first else np.concatenate([breath, audio]))
            first = False
        self._synth_done.set()
        self._audio.put(None)

    # ---- THE one function that sends audio to the speakers
    def play(self) -> None:
        if self.mute:
            threading.Thread(target=self._silent_clock, daemon=True).start()  # same timing, no sound
            return
        import sounddevice as sd

        self._stream = sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                       callback=lambda out, frames, t, status: out.__setitem__((slice(None), 0), self._next_block(frames)))
        self._stream.start()

    def _silent_clock(self) -> None:
        while not self._play_done.is_set():
            self._next_block(BLOCK)
            time.sleep(BLOCK / SAMPLE_RATE)

    def _next_block(self, frames: int) -> np.ndarray:
        out = np.zeros(frames, dtype=np.float32)
        filled = 0
        with self._lock:
            while filled < frames:
                if self._current.size == 0:
                    try:
                        nxt = self._audio.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        self._play_done.set()
                        break
                    self._current = nxt
                    if self._waiting_since is not None:      # we had to wait for audio: a gap
                        self.stats.underruns += 1
                        self.stats.underrun_seconds += time.perf_counter() - self._waiting_since
                        self._waiting_since = None
                take = min(frames - filled, self._current.size)
                out[filled:filled + take] = self._current[:take]
                self._current = self._current[take:]
                filled += take
                if not self._started_playing and take:
                    self._started_playing = True
                    self.stats.first_audio_at = time.perf_counter()
            if filled < frames and self._started_playing and not self._play_done.is_set() and self._waiting_since is None:
                self._waiting_since = time.perf_counter()
        return out

    def _close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
