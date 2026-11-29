"""`jarvis listen`: hands-free. "Hey Jarvis" (or Enter) → question → spoken answer → follow-up window.

Threads:
  main    : reads 80 ms frames (microphone or a test file) and runs the Ears state machine. Never blocks.
  worker  : one at a time; transcribes, answers (brain streams into the voice), speaks.
  keyboard: Enter = push-to-talk (and stops speech).
While Jarvis speaks, the ears switch to barge-in mode: "Hey Jarvis" or a short "stop" interrupts him.
"""

from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time
import traceback
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np
from rich.console import Console

from jarvis.voice import ears as E

FOLLOW_UP_MS = 6000   # after an answer, a follow-up needs no wake word for this long

console = Console()


# --------------------------------------------------------------------------- audio sources


class MicSource:
    def __init__(self):
        import sounddevice as sd

        self.frames: queue.Queue[np.ndarray] = queue.Queue()
        self.stream = sd.InputStream(samplerate=E.SAMPLE_RATE, channels=1, dtype="int16", blocksize=E.FRAME,
                                     callback=lambda data, n, t, status: self.frames.put(data[:, 0].copy()))
        self.stream.start()

    def read(self) -> np.ndarray | None:
        return self.frames.get()

    def close(self) -> None:
        self.stream.stop()
        self.stream.close()


class FileSource:
    """A 16 kHz mono WAV played into the ears in real time (so the worker thread keeps pace), then silence."""

    def __init__(self, path: Path, tail_s: float = 0.0):
        with wave.open(str(path)) as w:
            if w.getframerate() != E.SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("test files must be 16 kHz, mono, 16-bit WAV")
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        tail = np.random.default_rng(0).normal(0, 30, int(tail_s * E.SAMPLE_RATE)).astype(np.int16)
        self.audio = np.concatenate([audio, tail, np.zeros((-(len(audio) + len(tail))) % E.FRAME, np.int16)])
        self.position = 0
        self.next_at = time.perf_counter()

    def read(self) -> np.ndarray | None:
        if self.position >= len(self.audio):
            return None
        self.next_at += E.FRAME / E.SAMPLE_RATE
        time.sleep(max(0.0, self.next_at - time.perf_counter()))
        frame = self.audio[self.position:self.position + E.FRAME]
        self.position += E.FRAME
        return frame

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- the conversation


class Conversation:
    def __init__(self, settings, voice, transcriber: E.Transcriber, mute: bool, emit=None, history: list | None = None):
        from jarvis.index.store import Store

        self.settings, self.voice, self.transcriber, self.mute = settings, voice, transcriber, mute
        self.emit = emit or (lambda kind, **data: None)   # live events for the companion page
        self.store = Store(settings.data_dir)
        self.history: list[dict] = history if history is not None else []
        self.last_answer = None
        self.speaker = None
        self.voice_on = True
        self.busy = threading.Event()
        self.done_speaking = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.ears = E.Ears()
        self.control: queue.Queue = queue.Queue()   # ears state changes from other threads, applied between frames
        self.speculative: Future | None = None
        self.speculative_len = 0
        self.timings: list[dict] = []

    # ---- events from the ears (main thread)
    def on_event(self, event: E.Event) -> None:
        if os.environ.get("JARVIS_DEBUG_EARS"):
            console.print(f"[magenta]  ears t={event.at_ms / 1000:6.2f}s {event.kind} (state now {self.ears.state}, timeout {self.ears._timeout_ms})[/]")
        if event.kind in ("wake", "timeout"):
            self.emit("status", state="awake" if event.kind == "wake" else "asleep")
        if event.kind == "wake":
            console.print("[cyan]● awake[/] [dim](listening for your question)[/]")
        elif event.kind == "yes_sir":
            self._say_line("Yes, sir?")
        elif event.kind == "timeout":
            console.print("[dim]● back to sleep. Say 'Hey Jarvis' or press Enter.[/]")
        elif event.kind == "pause":            # start transcribing now; dispatch only if no more speech follows
            self.speculative = self.pool.submit(self.transcriber.transcribe, event.audio)
            self.speculative_len = len(event.audio)
        elif event.kind == "resume":
            self.speculative = None
        elif event.kind == "final":
            speech_end = time.perf_counter() - (event.at_ms - (event.speech_end_ms or event.at_ms)) / 1000
            use = self.speculative if self.speculative is not None and self.speculative_len == len(event.audio) else None
            self.busy.set()
            self._submit(self._handle, event.audio, use, speech_end)
        elif event.kind == "barge":
            self._submit(self._barge, event)

    def _submit(self, fn, *args) -> None:
        """Background work must never fail silently."""
        def report(future: Future) -> None:
            if future.exception() is not None:
                console.print(f"[red]● something went wrong: {future.exception()!r}[/]")
                console.print("".join(traceback.format_exception(future.exception())), style="dim", markup=False)
        self.pool.submit(fn, *args).add_done_callback(report)

    def _barge(self, event: E.Event) -> None:
        if event.audio is None:                # "Hey Jarvis" while he was speaking: stop and listen
            self._stop_speaking("(interrupted)")
            self.control.put(lambda ears: ears.listen_for_follow_up())
            return
        text = self.transcriber.transcribe(event.audio)
        if E.is_stop(text):
            self._stop_speaking(f"(stopped: “{text}”)")

    def _stop_speaking(self, note: str) -> None:
        if self.speaker is not None:
            self.speaker.stop()
            console.print(f"[yellow]{note}[/]")
            self.emit("stopped", note=note)

    # ---- the worker: transcript → route → answer → speech
    def _handle(self, audio: np.ndarray, speculative: Future | None, speech_end: float) -> None:
        try:
            text = speculative.result() if speculative is not None else self.transcriber.transcribe(audio)
            heard_at = time.perf_counter()
            if not text:
                console.print("[dim]● heard nothing I could make out.[/]")
                return
            console.print(f"[bold cyan]heard:[/] {text}  [dim]({heard_at - speech_end:.2f}s after you stopped)[/]")
            self.emit("heard", text=text, seconds=round(heard_at - speech_end, 2))
            if self._route(text):
                return
            self._answer(text, speech_end, heard_at)
        finally:
            self.busy.clear()

    def _route(self, text: str) -> bool:
        from jarvis.actions import open_file, parse_open

        lowered = text.lower().strip(" .!?")
        if E.is_stop(text) or lowered in {"never mind", "nevermind", "cancel", "forget it"}:
            console.print("[dim]● very good.[/]")
            return True
        if lowered in {"quiet", "be quiet", "mute", "silence", "stop talking"}:
            self.voice_on = False
            console.print("As you wish. I shall confine myself to the page.")
            return True
        if lowered in {"speak up", "unmute", "talk to me", "voice on", "speak"}:
            self.voice_on = True
            self._say_line("Very good, sir. I shall speak again.")
            return True
        if re.search(r"\b(which|what)\b.*\b(brain|model|voice)\b.*\b(using|on|running|are you)\b", lowered):
            self._say_line(f"I am thinking with {self.settings.brain_model} and speaking as {self.voice.voice.split('_', 1)[1].title()}, sir.")
            return True
        switch = re.match(r"^(?:please\s+)?(?:switch|change|go)\s+(?:to|over to)\s+(?:the\s+|your\s+)?(.+?)\s+(?:brain|model)$", lowered)
        if switch:
            from jarvis.brain.shelf import pick_by_word, switch_brain

            target = pick_by_word(self.settings, switch.group(1))
            if target is None or target == self.settings.brain_model:
                self._say_line("I am already using that brain, sir." if target else "I have no brain by that name on this Mac, sir.")
                return True
            self._say_line("One moment, sir.")
            receipt = switch_brain(self.settings, target)
            self._say_line(receipt["message"] if receipt["ok"] else receipt["message"])
            self.emit("brain", model=self.settings.brain_model)
            return True
        command = parse_open(text)
        if command is not None:
            number, reveal = command
            if not self.last_answer or not self.last_answer.sources:
                self._say_line("There is nothing to open yet, sir.")
                return True
            number = (self.last_answer.cited or [1])[0] if number is None else (len(self.last_answer.sources) if number == -1 else number)
            source = next((s for s in self.last_answer.sources if s.number == number), None)
            receipt = open_file(self.settings, source.hit.rel, reveal=reveal) if source else None
            self._say_line(receipt.message if receipt else f"There is no source {number}, sir.")
            return True
        return False

    def _answer(self, question: str, speech_end: float, heard_at: float) -> None:
        from jarvis.answer import ask
        from jarvis.voice.speech_text import FIRST_CHUNK_MIN, StreamPacker
        from jarvis.voice.tts import Speaker

        console.print("[dim]● thinking…[/]")
        self.emit("status", state="thinking", question=question)
        speaker = Speaker(self.voice, mute=self.mute or not self.voice_on)
        packer = StreamPacker(first_chunk_min=FIRST_CHUNK_MIN)
        self.speaker = speaker
        self.ears.speaking = True

        def on_token(piece: str) -> None:
            console.print(piece, end="", style="bold", markup=False, highlight=False)
            self.emit("token", text=piece)
            for chunk in packer.feed(piece):
                self.ears.speaking_text = chunk
                speaker.say(chunk)

        answer = ask(self.settings, question, history=self.history, store=self.store, on_token=on_token)
        console.print()
        for chunk in packer.flush():
            speaker.say(chunk)
        self.emit("answer", **answer_payload(answer))
        self.emit("status", state="speaking")
        stats = speaker.finish()
        self.ears.speaking, self.ears.speaking_text, self.speaker = False, "", None
        self.emit("status", state="follow-up")
        self.last_answer = answer
        self.history += [{"role": "user", "content": answer.plan.standalone if answer.plan else question},
                         {"role": "assistant", "content": answer.text}]
        cited = [s for s in answer.sources if s.number in answer.cited][:3]
        for s in cited:
            console.print(f"  [dim][{s.number}] {s.hit.title} · {s.hit.rel}[/]")
        first = (stats.first_audio_at - speech_end) if stats.first_audio_at else None
        self.timings.append({"heard": heard_at - speech_end, "first_audio": first, "gaps": stats.underruns,
                             "stopped": stats.stopped})
        console.print(f"[dim]● heard {heard_at - speech_end:.2f}s · first word {first:.2f}s after you stopped · "
                      f"{'stopped early' if stats.stopped else ('no gaps' if not stats.underruns else f'{stats.underruns} gaps')}"
                      f" · follow-up? (no need to say 'Hey Jarvis' for {FOLLOW_UP_MS // 1000}s)[/]" if first is not None else "")
        self.control.put(lambda ears: ears.listen_for_follow_up(FOLLOW_UP_MS))

    def _say_line(self, line: str) -> None:
        from jarvis.voice.tts import Speaker

        console.print(f"[bold]{line}[/]")
        if not self.voice_on:
            return
        speaker = Speaker(self.voice, mute=self.mute)
        self.ears.speaking, self.ears.speaking_text = True, line
        speaker.say(line)
        speaker.finish()
        self.ears.speaking, self.ears.speaking_text = False, ""


def answer_payload(answer) -> dict:
    """What the companion page needs to show an answer and fly to its sources."""
    from jarvis.answer import short_label

    return {
        "question": answer.question,
        "text": answer.text,
        "cited": answer.cited,
        "sources": [{"number": s.number, "title": s.hit.title, "rel": s.hit.rel, "sha": s.hit.sha256, "page": s.hit.page,
                     "label": short_label(s.label)} for s in answer.sources],
        "seconds": {k: round(v, 2) for k, v in answer.seconds.items()},
    }


def run(settings, voice, mute: bool = False, file: Path | None = None, tail_s: float = 20.0, emit=None,
        history: list | None = None, stop: threading.Event | None = None) -> list[dict]:
    with console.status("Loading the ears (wake word, voice detector, Whisper)"):
        transcriber = E.Transcriber().load()
    conversation = Conversation(settings, voice, transcriber, mute, emit=emit, history=history)
    source = FileSource(file, tail_s) if file else MicSource()
    if not file:
        _speaker_tip()
        threading.Thread(target=_keyboard, args=(conversation,), daemon=True).start()
    console.print("[bold]● listening.[/] Say [bold]“Hey Jarvis”[/], then your question, or press [bold]Enter[/] to talk. Ctrl+C to quit.")
    conversation.emit("status", state="asleep")
    try:
        while stop is None or not stop.is_set():
            frame = source.read()
            if frame is None:
                break
            while not conversation.control.empty():
                conversation.control.get_nowait()(conversation.ears)
                if os.environ.get("JARVIS_DEBUG_EARS"):
                    console.print(f"[magenta]  ears t={conversation.ears.clock_ms / 1000:6.2f}s control applied → state {conversation.ears.state}, "
                                  f"timeout {conversation.ears._timeout_ms}, said_yes {conversation.ears._said_yes}[/]")
            for event in conversation.ears.process(frame):
                conversation.on_event(event)
    except KeyboardInterrupt:
        console.print("\nVery good, sir. I shall be here.")
    finally:
        source.close()
        conversation.pool.shutdown(wait=True)
    return conversation.timings


def _keyboard(conversation: Conversation) -> None:
    def push_to_talk(ears: E.Ears) -> None:
        ears.speaking = False
        ears.push_to_talk()
        console.print("[cyan]● listening (push-to-talk)[/]")

    for _ in sys.stdin:
        if conversation.speaker is not None:
            conversation._stop_speaking("(stopped)")
        conversation.control.put(push_to_talk)


def _speaker_tip() -> None:
    try:
        import sounddevice as sd

        out = sd.query_devices(kind="output")["name"]
        mic = sd.query_devices(kind="input")["name"]
    except Exception:
        return
    console.print(f"[dim]microphone: {mic} · output: {out}[/]")
    if "speaker" in out.lower():
        console.print("[dim]Using speakers: Jarvis's own voice reaches the microphone, so while he talks only "
                      "“Hey Jarvis”, a short “stop”, or Enter will interrupt him. Headphones work best.[/]")
