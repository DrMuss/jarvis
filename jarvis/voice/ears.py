"""Jarvis's ears: wake word → listen → end-of-speech → transcript. Everything on this Mac.

Frames are 80 ms (1280 samples, 16 kHz, int16). The same state machine runs on the live microphone
and on test audio, so what is tested is what runs.

PRIVACY LAW: nothing is transcribed, stored or logged unless the wake word was heard (or push-to-talk
was pressed). Audio without the wake word only ever passes through the wake-word detector.
"""

from __future__ import annotations

import re
import threading
import warnings
from collections import deque
from dataclasses import dataclass, field

import numpy as np

# ---- The personal numbers (PDF Prompt 03): tune after a day of real use, separately.
SILENCE_MS = 700          # quiet this long ends a phrase …
FINISH_MS = 900           # … then wait this long for more before dispatching (people pause mid-sentence)
MIN_UTTERANCE_MS = 300    # shorter than this is a cough, not a question
YES_SIR_AFTER_MS = 1500   # woke but nothing said: Jarvis says "Yes, sir?"
COMMAND_TIMEOUT_MS = 8000 # woke and still nothing: go back to sleep
MAX_UTTERANCE_MS = 30000

WAKE_THRESHOLD = 0.5
WAKE_THRESHOLD_WHILE_SPEAKING = 0.85  # his own voice through the speakers must not wake him
VAD_SPEECH = 0.5
VAD_SILENCE = 0.35
STOP_MAX_MS = 1800        # while speaking, only short utterances are checked for "stop"
PREROLL_FRAMES = 3        # keep 240 ms before speech starts, so the first word isn't clipped
WAKE_TAIL_MAX_MS = 600    # the detector fires before "…vis" ends: a burst this short right after waking is that tail

SAMPLE_RATE = 16000
FRAME = 1280
FRAME_MS = FRAME * 1000 // SAMPLE_RATE

STOP_WORDS = re.compile(r"^\W*(?:(?:hey\s+)?jarvis[,\s]*)?(stop|wait|hold on|quiet|enough|shush|that's enough)\W*$", re.I)


@dataclass
class Event:
    kind: str                         # wake | yes_sir | pause | resume | final | timeout | barge
    audio: np.ndarray | None = None   # int16, for pause/final/barge
    at_ms: int = 0                    # stream time of the event
    speech_end_ms: int | None = None  # stream time the speaker stopped (for latency)
    score: float = 0.0


@dataclass
class Ears:
    """Frame-driven state machine. Call `process(frame)`; act on the events returned."""

    state: str = "idle"               # idle | awaiting | capturing | finishing
    speaking: bool = False            # Jarvis is talking: barge-in mode
    speaking_text: str = ""           # what he is saying now (self-wake guard)
    clock_ms: int = 0
    _frames: list = field(default_factory=list)
    _preroll: deque = field(default_factory=lambda: deque(maxlen=PREROLL_FRAMES))
    _state_since: int = 0
    _silence_ms: int = 0
    _speech_ms: int = 0
    _last_speech_ms: int = 0
    _said_yes: bool = False
    _barge_frames: list = field(default_factory=list)
    _barge_silence: int = 0
    _after_wake: bool = False
    _timeout_ms: int = 0
    _wake_at: int = 0

    def __post_init__(self):
        import openwakeword
        from openwakeword.model import Model
        from openwakeword.vad import VAD

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.wake = Model(wakeword_model_paths=[openwakeword.models["hey_jarvis"]["model_path"]])
            self.vad = VAD()

    # ---- external triggers
    def push_to_talk(self) -> None:
        self._enter("awaiting")
        self._after_wake = False
        self._timeout_ms = COMMAND_TIMEOUT_MS
        self._said_yes = True  # no "Yes, sir?" for push-to-talk

    def listen_for_follow_up(self, window_ms: int | None = None) -> None:
        """After an answer, a follow-up may come without the wake word (for window_ms)."""
        self._enter("awaiting")
        self._after_wake = False
        self._timeout_ms = window_ms or COMMAND_TIMEOUT_MS
        self._said_yes = True

    def reset(self) -> None:
        self._enter("idle")

    # ---- the state machine
    def process(self, frame: np.ndarray) -> list[Event]:
        self.clock_ms += FRAME_MS
        events: list[Event] = []
        wake_score = max(self.wake.predict(frame).values())
        speech_p = float(self.vad.predict(frame, frame_size=640))
        speech = speech_p >= VAD_SPEECH
        quiet = speech_p < VAD_SILENCE

        if self.speaking:
            return self._barge_in(frame, wake_score, speech, quiet)

        if self.state == "idle":
            self._preroll.append(frame)
            if wake_score >= WAKE_THRESHOLD:
                self.wake.reset()
                self._enter("awaiting")
                self._after_wake = True
                self._wake_at = self.clock_ms
                events.append(Event("wake", at_ms=self.clock_ms, score=wake_score))
            return events

        if self.state == "awaiting":
            waited = self.clock_ms - self._state_since
            self._preroll.append(frame)
            if speech:
                self._frames = list(self._preroll)
                self._speech_ms, self._silence_ms = FRAME_MS, 0
                self._enter("capturing")
            elif not self._said_yes and waited >= YES_SIR_AFTER_MS:
                self._said_yes = True
                events.append(Event("yes_sir", at_ms=self.clock_ms))
                self._state_since = self.clock_ms          # give them the full timeout after "Yes, sir?"
            elif waited >= (self._timeout_ms or COMMAND_TIMEOUT_MS):
                self._enter("idle")
                events.append(Event("timeout", at_ms=self.clock_ms))
            return events

        # capturing / finishing: record everything
        self._frames.append(frame)
        if speech:
            self._last_speech_ms = self.clock_ms
            self._speech_ms += FRAME_MS
            if self.state == "finishing":
                self._enter("capturing")
                events.append(Event("resume", at_ms=self.clock_ms))
            self._silence_ms = 0
        elif quiet:
            self._silence_ms += FRAME_MS

        too_long = len(self._frames) * FRAME_MS >= MAX_UTTERANCE_MS
        if self.state == "capturing" and (self._silence_ms >= SILENCE_MS or too_long):
            tail_of_wake_word = self._after_wake and self._speech_ms < WAKE_TAIL_MAX_MS
            if self._speech_ms < MIN_UTTERANCE_MS or tail_of_wake_word:
                since = self._state_since if tail_of_wake_word else None
                self._enter("awaiting")                     # a cough, or the end of "Jarvis": keep waiting
                self._after_wake = False
                if since is not None:
                    self._state_since = self._wake_at       # "Yes, sir?" timing counts from the wake word
                return events
            self._enter("finishing")
            events.append(Event("pause", self._audio(), self.clock_ms, self._last_speech_ms))
        elif self.state == "finishing" and (self.clock_ms - self._state_since >= FINISH_MS or too_long):
            events.append(Event("final", self._audio(), self.clock_ms, self._last_speech_ms))
            self._enter("idle")
        return events

    def _barge_in(self, frame, wake_score, speech, quiet) -> list[Event]:
        """While Jarvis speaks: his name (louder threshold, not if he is saying it) or a short 'stop'."""
        events = []
        own_name = "jarvis" in self.speaking_text.lower()
        if wake_score >= WAKE_THRESHOLD_WHILE_SPEAKING and not own_name:
            self.wake.reset()
            events.append(Event("barge", None, self.clock_ms, score=wake_score))
            self._barge_frames = []
            return events
        if speech:
            self._barge_frames.append(frame)
            self._barge_silence = 0
        elif self._barge_frames:
            self._barge_frames.append(frame)
            self._barge_silence += FRAME_MS if quiet else 0
            if self._barge_silence >= 300:
                length = len(self._barge_frames) * FRAME_MS
                if MIN_UTTERANCE_MS / 2 <= length <= STOP_MAX_MS:
                    events.append(Event("barge", np.concatenate(self._barge_frames), self.clock_ms))
                self._barge_frames, self._barge_silence = [], 0
        return events

    def _enter(self, state: str) -> None:
        if state in ("idle", "awaiting"):
            self._frames, self._silence_ms, self._speech_ms = [], 0, 0
        if state in ("idle",):
            self._said_yes = False
            self._timeout_ms = 0
            self.vad.reset_states()
        self.state = state
        self._state_since = self.clock_ms

    def _audio(self) -> np.ndarray:
        audio = np.concatenate(self._frames) if self._frames else np.zeros(0, np.int16)
        trailing = max(0, (self.clock_ms - self._last_speech_ms) // FRAME_MS - 2)  # trim the silence we waited through
        return audio[: len(audio) - trailing * FRAME] if trailing else audio


# --------------------------------------------------------------------------- speech to text

VOCABULARY = ("Silvatree, Silva, Silva Purchase Request, Participation-credit, Zignuts, Bartercard, BBX, HMRC, "
              "SEIS, TAE, T&Cs, Trading Headroom, Reserve Fund, Ian Jones, ACE, Hormozi, BNX, Standby List.")
CORRECTIONS = [
    (re.compile(r"\bsil(?:ver|va|via)[\s-]?trees?\b", re.I), "Silvatree"),
    (re.compile(r"\bsilver(?=\s+(?:purchase|request|credit|balance|offer|referral|coin|price))", re.I), "Silva"),
    (re.compile(r"\bzig\s?n[a-z]*?s\b", re.I), "Zignuts"),
    (re.compile(r"\bbarter\s?card\b", re.I), "Bartercard"),
    (re.compile(r"\bT\s?(?:and|&)\s?C\s?S\b", re.I), "T&Cs"),
    (re.compile(r"\bS\.?C\.?I\.?S\b"), "SEIS"),
]


LEADING_NAME = re.compile(r"^\W*(?:(?:hey|hi|ok|okay)\s+)?jarvis\b[\s,.!?:;-]*", re.I)


def correct(text: str) -> str:
    for pattern, replacement in CORRECTIONS:
        text = pattern.sub(replacement, text)
    stripped = LEADING_NAME.sub("", text)
    return stripped[:1].upper() + stripped[1:] if stripped else stripped


class Transcriber:
    """Whisper large-v3-turbo (MLX) with the company's vocabulary as a hint; loaded and warmed once.

    Measured 2026-11-29 on 20 synthetic questions full of company terms: Parakeet heard "Silvertree"
    every time and missed Zignuts / Bartercard / T&Cs / SEIS; Whisper with the hint got them right,
    at 0.25 s vs 0.08 s per question.
    """

    def __init__(self, model: str = "mlx-community/whisper-large-v3-turbo", vocabulary: str = VOCABULARY):
        self.model, self.vocabulary = model, vocabulary
        self._lock = threading.Lock()
        self._ready = False

    def load(self) -> "Transcriber":
        if not self._ready:
            self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.int16))  # warm: download/compile once
            self._ready = True
        return self

    def transcribe(self, audio: np.ndarray) -> str:
        import mlx_whisper

        samples = audio.astype(np.float32) / 32768.0
        with self._lock, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = mlx_whisper.transcribe(samples, path_or_hf_repo=self.model, initial_prompt=self.vocabulary,
                                            language="en", condition_on_previous_text=False, verbose=None)
        text = str(result.get("text", "")).strip()
        if _hallucination(text):
            return ""
        return correct(text)


def _hallucination(text: str) -> bool:
    """Whisper invents text for silence (e.g. echoes the prompt, or 'Thank you.')."""
    lowered = text.lower().strip(" .!")
    return (not lowered or lowered in {"thank you", "thanks for watching", "you", "bye"}
            or lowered in VOCABULARY.lower() or text.count(",") > 6)


def is_stop(text: str) -> bool:
    return bool(STOP_WORDS.match(text.strip()))
