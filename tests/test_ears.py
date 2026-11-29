"""Ears end to end on synthetic speech (Kokoro voices other than Jarvis's stand in for the user).

The audio goes through the same frame-by-frame state machine as the live microphone. Slow-ish (loads
Kokoro, openWakeWord, Silero VAD and Whisper once), but no human and no microphone are needed.
"""
from functools import lru_cache

import numpy as np
import pytest
from scipy.signal import resample_poly

from jarvis.voice import ears as E

USER = ("bf_emma", "b")


@lru_cache(maxsize=1)
def _tts():
    from mlx_audio.tts.utils import load
    return load("mlx-community/Kokoro-82M-bf16")


@lru_cache(maxsize=64)
def speech(text: str, voice=USER) -> np.ndarray:
    from jarvis.voice.tts import _trim
    parts = [np.asarray(r.audio, dtype=np.float32).reshape(-1) for r in _tts().generate(text=text, voice=voice[0], lang_code=voice[1])]
    trimmed = _trim(np.concatenate(parts), pad=600)   # Kokoro pads phrases with silence: make pauses exactly what the test says
    return (np.clip(resample_poly(trimmed, 2, 3), -1, 1) * 32767).astype(np.int16)


def silence(ms: int) -> np.ndarray:
    rng = np.random.default_rng(ms)
    return rng.normal(0, 30, int(E.SAMPLE_RATE * ms / 1000)).astype(np.int16)  # faint room noise, not digital zero


def run(*segments, speaking=False, speaking_text=""):
    audio = np.concatenate(segments)
    audio = np.concatenate([audio, np.zeros((-len(audio)) % E.FRAME, np.int16)])
    ears = E.Ears(speaking=speaking, speaking_text=speaking_text)
    events = []
    for i in range(0, len(audio), E.FRAME):
        events += ears.process(audio[i:i + E.FRAME])
    return events


@lru_cache(maxsize=1)
def transcriber():
    return E.Transcriber().load()


def kinds(events):
    return [e.kind for e in events]


@pytest.mark.parametrize("voice", [("bf_emma", "b"), ("am_adam", "a")])
def test_wake_word_then_question(voice):
    ev = run(silence(500), speech("Hey Jarvis, what is the joining fee for a new member?", voice), silence(2500))
    assert kinds(ev)[0] == "wake" and "final" in kinds(ev)
    final = next(e for e in ev if e.kind == "final")
    text = transcriber().transcribe(final.audio).lower()
    assert "joining fee" in text and "new member" in text
    # dispatch delay after the last word = SILENCE_MS + FINISH_MS (+ one frame)
    assert final.at_ms - final.speech_end_ms <= E.SILENCE_MS + E.FINISH_MS + 2 * E.FRAME_MS


def test_no_wake_word_is_discarded_without_transcription():
    ev = run(silence(500), speech("What is the joining fee for a new member? Tell me about Silvatree."), silence(2500))
    assert ev == [], "no wake word: nothing captured, nothing to transcribe"


@pytest.mark.parametrize("voice", [("bf_emma", "b"), ("am_adam", "a")])
def test_mid_sentence_pause_is_one_question(voice):
    ev = run(silence(400), speech("Hey Jarvis, what is the joining fee", voice), silence(1100),
             speech("for a business declaring fifty thousand pounds?", voice), silence(2500))
    finals = [e for e in ev if e.kind == "final"]
    assert len(finals) == 1 and "pause" in kinds(ev) and "resume" in kinds(ev)
    text = transcriber().transcribe(finals[0].audio).lower()
    assert "joining fee" in text and "fifty thousand" in text.replace("50,000", "fifty thousand").replace("£50,000", "fifty thousand")


def test_wake_word_alone_gets_yes_sir_then_command():
    ev = run(silence(400), speech("Hey Jarvis."), silence(2000), speech("What is the monthly platform fee?"), silence(2500))
    assert kinds(ev)[:2] == ["wake", "yes_sir"] and kinds(ev)[-1] == "final"
    assert "platform fee" in transcriber().transcribe(ev[-1].audio).lower()


def test_barge_in_stop_but_not_his_own_voice():
    ev = run(silence(300), speech("Stop."), silence(800), speaking=True, speaking_text="The joining fee is two percent.")
    barge = [e for e in ev if e.kind == "barge"]
    assert barge and E.is_stop(transcriber().transcribe(barge[0].audio))
    own = run(silence(300), speech("One would think the arithmetic beneath my station, sir. The joining fee is two percent "
                                   "of declared expenses, with a minimum of two hundred pounds.", ("bm_george", "b")),
              silence(800), speaking=True, speaking_text="One would think the arithmetic beneath my station, sir.")
    assert not [e for e in own if e.kind == "barge"], "his own long sentences through the speakers are not a barge-in"


def test_stop_words_and_corrections():
    assert E.is_stop("Stop.") and E.is_stop("Jarvis, stop!") and E.is_stop("hold on") and not E.is_stop("stop the subscription for member 12")
    assert E.correct("What does Silvertree charge for silver purchase requests in the T and C S?") == \
        "What does Silvatree charge for Silva purchase requests in the T&Cs?"
    assert E.correct("Hey Jarvis, what is the fee?") == "What is the fee?" and E.correct("Jarvis stop") == "Stop"


def test_follow_up_window_then_privacy_again():
    """After an answer: a follow-up needs no wake word, but only inside the window."""
    def feed(ears, *segments):
        audio = np.concatenate(segments)
        audio = np.concatenate([audio, np.zeros((-len(audio)) % E.FRAME, np.int16)])
        out = []
        for i in range(0, len(audio), E.FRAME):
            out += ears.process(audio[i:i + E.FRAME])
        return out

    ears = E.Ears()
    ears.listen_for_follow_up(6000)
    ev = feed(ears, silence(1000), speech("And what about the joining fee?"), silence(2500))
    assert kinds(ev)[-1] == "final", "inside the window: heard without the wake word"
    ears.listen_for_follow_up(6000)
    ev = feed(ears, silence(7000), speech("What is the joining fee for a new member?"), silence(2500))
    assert kinds(ev) == ["timeout"], "after the window closes, speech without the wake word is ignored"
