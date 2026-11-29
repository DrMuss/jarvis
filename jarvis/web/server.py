"""`jarvis serve`: the companion page on http://127.0.0.1:4700 (standard library only).

Serves ONLY jarvis/web/static and a small JSON/SSE API. Never the company folder, never config.
Bound to 127.0.0.1; requests whose Host isn't this machine are refused (DNS-rebinding guard), and
state-changing requests must come from the page's own origin. Speech stays in Python: the page
never plays audio, and `?mute=1` (sent as "speak": false) keeps typed answers silent.
"""

from __future__ import annotations

import json
import mimetypes
import queue
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from jarvis.config import Settings

STATIC = Path(__file__).parent / "static"
DEFAULT_PORT = 4700
READABLE_KEEP = 60      # passages from the last ~10 answers, so "Read" works on the page's earlier answers too


class Hub:
    """Shared state: one conversation history for voice and typed questions, and live event fan-out."""

    def __init__(self, settings: Settings, mute: bool):
        from jarvis.index.store import Store

        self.settings, self.mute = settings, mute
        self.store = Store(settings.data_dir)
        self.history: list[dict] = []
        self.subscribers: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.listening = False
        self.voice = None
        self.ask_lock = threading.Lock()   # one answer at a time (the brain is one model)
        self.readable: dict[str, str] = {}  # rel → the passage Jarvis can read aloud, from recent answers
        self.reader = None                   # the Speaker reading a passage, so the page can stop it
        from jarvis.overview import Overview

        self.overview = Overview(settings, self.store)   # the right-hand panel: what's new, what needs your eye

    def for_page(self, data: dict) -> dict:
        """Keep the read-aloud passages server-side; the page only needs the links."""
        files = data.get("files", [])
        fresh = {f["rel"]: f"From {f['title']}. {f['read']}" for f in files if f.get("read")}
        if fresh:                                              # already-stripped payloads keep what we have
            self.readable = dict(list({**{k: v for k, v in self.readable.items() if k not in fresh}, **fresh}.items())[-READABLE_KEEP:])
        return {**data, "files": [{k: v for k, v in f.items() if k != "read"} for f in files]}

    def emit(self, kind: str, **data) -> None:
        if kind == "answer":
            data = self.for_page(data)
        message = {"kind": kind, "at": time.time(), **data}
        with self.lock:
            for q in list(self.subscribers):
                q.put(message)

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def get_voice(self):
        if self.voice is None:
            from jarvis.voice.tts import Voice

            self.voice = Voice(self.settings.data_dir / "tts-cache", voice=self.settings.voice).load()
        return self.voice


def make_handler(hub: Hub, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    class Handler(BaseHTTPRequestHandler):
        server_version = "Jarvis"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet: no request logs in the terminal
            pass

        # ---- guards
        def _guard(self, state_changing: bool) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self._send_json({"error": "this page only answers on 127.0.0.1"}, HTTPStatus.FORBIDDEN)
                return False
            origin = self.headers.get("Origin")
            if state_changing and origin not in allowed_origins:
                self._send_json({"error": "requests must come from the Jarvis page itself"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        # ---- responses
        def _send(self, body: bytes, content_type: str, status=HTTPStatus.OK, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, data, status=HTTPStatus.OK):
            self._send(json.dumps(data, default=str).encode(), "application/json; charset=utf-8", status)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 100_000:
                return {}
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return {}

        def _sse_start(self):
            self.close_connection = True     # a stream has no Content-Length: the end of the stream is the end of the response
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()

        def _sse(self, data: dict) -> bool:
            try:
                self.wfile.write(f"data: {json.dumps(data, default=str)}\n\n".encode())
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError):
                return False

        # ---- routing
        def do_GET(self):
            if not self._guard(state_changing=False):
                return
            url = urlparse(self.path)
            try:
                if url.path in ("/", "/index.html"):
                    return self._static("index.html")
                if url.path == "/versions":
                    return self._static("versions.html")
                if url.path.startswith("/static/"):
                    return self._static(url.path[len("/static/"):])
                if url.path == "/api/galaxy":
                    from jarvis.web.galaxy import load

                    return self._send_json(load(hub.settings))
                if url.path == "/api/status":
                    return self._send_json(self._status())
                if url.path == "/api/events":
                    return self._events()
                if url.path == "/api/versions":
                    return self._send_json(self._versions())
                if url.path == "/api/jarvis":
                    return self._send_json(self._jarvis())
                if url.path == "/api/overview":
                    return self._send_json(hub.overview.get(fresh="fresh" in parse_qs(url.query)))
                return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                return self._send_json({"error": repr(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self):
            if not self._guard(state_changing=True):
                return
            url = urlparse(self.path)
            try:
                if url.path == "/api/ask":
                    return self._ask(self._body())
                if url.path == "/api/open":
                    return self._open(self._body())
                if url.path == "/api/versions":
                    return self._set_version(self._body())
                if url.path == "/api/brain":
                    return self._set_brain(self._body())
                if url.path == "/api/voice":
                    return self._set_voice(self._body())
                if url.path == "/api/voice/preview":
                    return self._preview_voice()
                if url.path == "/api/read":
                    return self._read(self._body())
                if url.path == "/api/read/stop":
                    return self._stop_reading()
                return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                return self._send_json({"error": repr(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        # ---- static files: only inside jarvis/web/static, no traversal
        def _static(self, rel: str):
            path = (STATIC / rel).resolve()
            if STATIC.resolve() not in path.parents or not path.is_file():
                return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in ("application/javascript",):
                content_type += "; charset=utf-8"
            self._send(path.read_bytes(), content_type)

        # ---- API
        def _status(self) -> dict:
            stats = hub.store.stats()
            return {"root": str(hub.settings.root), "documents": stats["documents"], "chunks": stats["chunks"],
                    "brain": hub.settings.brain_model, "listening": hub.listening, "muted_by_default": hub.mute}

        def _events(self):
            q = hub.subscribe()
            self._sse_start()
            try:
                self._sse({"kind": "hello", "listening": hub.listening})
                while True:
                    try:
                        message = q.get(timeout=15)
                    except queue.Empty:
                        message = {"kind": "ping"}
                    if not self._sse(message):
                        break
            finally:
                hub.unsubscribe(q)

        def _ask(self, body: dict):
            from jarvis.answer import ask, for_history
            from jarvis.voice.listen import answer_payload

            question = str(body.get("question", "")).strip()[:1000]
            if not question:
                return self._send_json({"error": "empty question"}, HTTPStatus.BAD_REQUEST)
            only_rel = str(body.get("rel") or "") or None          # "ask about this file"
            if only_rel:
                row = hub.store.file_row(only_rel)
                if not row or row["kind"] == "skip":
                    return self._send_json({"error": "That file isn't in the index."}, HTTPStatus.BAD_REQUEST)
            speak = bool(body.get("speak")) and not hub.mute
            self._sse_start()
            with hub.ask_lock:
                speaker = packer = None
                if speak:
                    from jarvis.voice.speech_text import FIRST_CHUNK_MIN, StreamPacker
                    from jarvis.voice.tts import Speaker

                    speaker, packer = Speaker(hub.get_voice(), mute=False), StreamPacker(first_chunk_min=FIRST_CHUNK_MIN)
                hub.emit("status", state="thinking", question=question, source="typed")
                alive = [True]

                def on_token(piece: str) -> None:
                    if alive[0] and not self._sse({"kind": "token", "text": piece}):
                        alive[0] = False
                    if speaker:
                        for chunk in packer.feed(piece):
                            speaker.say(chunk)

                answer = ask(hub.settings, question, history=hub.history, store=hub.store, on_token=on_token, only_rel=only_rel)
                payload = hub.for_page(answer_payload(answer, hub.settings, hub.store))
                self._sse({"kind": "answer", **payload})
                hub.emit("answer", source="typed", **payload)
                hub.history += [{"role": "user", "content": answer.plan.standalone if answer.plan else question},
                                {"role": "assistant", "content": for_history(answer.text)}]
                if speaker:
                    for chunk in packer.flush():
                        speaker.say(chunk)
                    speaker.finish()
                hub.emit("status", state="asleep" if hub.listening else "idle")

        def _open(self, body: dict):
            from jarvis.actions import open_file

            rel = str(body.get("rel", ""))
            row = hub.store.file_row(rel)
            if not row or row["kind"] == "skip":            # only files the index knows about
                return self._send_json({"ok": False, "message": "That file isn't in the index."}, HTTPStatus.BAD_REQUEST)
            receipt = open_file(hub.settings, rel, reveal=bool(body.get("reveal")))
            return self._send_json({"ok": receipt.ok, "message": receipt.message})

        def _read(self, body: dict):
            """Read the passage behind one of the last answer's links aloud, in the background."""
            from jarvis.voice.speech_text import pack, sentences, speakable
            from jarvis.voice.tts import Speaker

            rel = str(body.get("rel", ""))
            text = hub.readable.get(rel)
            if not text:
                return self._send_json({"ok": False, "message": "I only read files from recent answers."}, HTTPStatus.BAD_REQUEST)
            if hub.mute:
                return self._send_json({"ok": False, "message": "Jarvis is muted (started with --mute), so he won't read aloud."})
            if hub.reader is not None:
                hub.reader.stop()
            speaker = hub.reader = Speaker(hub.get_voice(), mute=False)
            for chunk in pack(sentences(speakable(text))):
                speaker.say(chunk)

            def finish() -> None:
                hub.emit("status", state="speaking")
                speaker.finish(timeout=300)
                if hub.reader is speaker:
                    hub.reader = None
                hub.emit("status", state="asleep" if hub.listening else "idle")

            threading.Thread(target=finish, daemon=True).start()
            return self._send_json({"ok": True, "message": f"Reading the passage from {Path(rel).name}."})

        def _stop_reading(self):
            reader, hub.reader = hub.reader, None
            if reader is not None:
                reader.stop()
            return self._send_json({"ok": True, "message": "Stopped." if reader else "Nothing was being read."})

        def _jarvis(self) -> dict:
            """Who Jarvis is right now: brain, voice, ears, index, and his last health checks."""
            from jarvis.brain.shelf import VOICES, describe_voice, shelf
            from jarvis.voice.ears import Transcriber

            def last(name: str) -> dict | None:
                path = hub.settings.data_dir / name
                return json.loads(path.read_text()) if path.exists() else None

            preflight, drill = last("last-preflight.json"), last("last-drill.json")
            current_voice = hub.voice.voice if hub.voice else hub.settings.voice
            return {
                "brain": hub.settings.brain_model, "shelf": shelf(hub.settings),
                "embed": hub.settings.embed_model,
                "voice": current_voice, "voices": [{"name": v, "label": describe_voice(v)} for v in VOICES],
                "ears": Transcriber().model.split("/")[-1], "wake_word": "Hey Jarvis", "listening": hub.listening,
                "muted": hub.mute, "index": hub.store.stats(),
                "preflight": {"at": preflight["at"], "counts": preflight["counts"], "budget": preflight["budget"]} if preflight else None,
                "drill": {"at": drill["at"], "passed": drill["passed"], "external": len(drill["external"])} if drill else None,
            }

        def _set_brain(self, body: dict):
            from jarvis.brain.shelf import switch_brain

            model = str(body.get("model", ""))
            hub.emit("status", state="loading", note=f"loading {model}")
            with hub.ask_lock:                                     # never swap mid-answer
                receipt = switch_brain(hub.settings, model, make_default=bool(body.get("default")))
            hub.emit("brain", model=hub.settings.brain_model)
            hub.emit("status", state="asleep" if hub.listening else "idle")
            return self._send_json(receipt, HTTPStatus.OK if receipt["ok"] else HTTPStatus.BAD_REQUEST)

        def _set_voice(self, body: dict):
            from jarvis.brain.shelf import VOICES, describe_voice, save_default

            voice = str(body.get("voice", ""))
            if voice not in VOICES:
                return self._send_json({"ok": False, "message": "Unknown voice."}, HTTPStatus.BAD_REQUEST)
            hub.settings.voice = voice
            if hub.voice:
                hub.voice.set_voice(voice)
            if body.get("default"):
                save_default("JARVIS_VOICE", voice)
            hub.emit("voice", voice=voice)
            return self._send_json({"ok": True, "message": f"Now speaking as {describe_voice(voice)}"
                                    + (", saved as this Mac's default." if body.get("default") else ", until restart.")})

        def _preview_voice(self):
            from jarvis.voice.tts import Speaker

            if hub.mute:
                return self._send_json({"ok": False, "message": "Jarvis is muted (started with --mute), so the preview stays silent."})
            speaker = Speaker(hub.get_voice(), mute=False)
            speaker.say("Good evening, sir. This is how I shall sound.")
            stats = speaker.finish()
            return self._send_json({"ok": True, "message": f"Played {stats.audio_seconds:.1f}s through the Mac's speakers."})

        def _versions(self) -> dict:
            import yaml

            path = hub.settings.jarvis_dir / "versions" / "proposal.yaml"
            if not path.exists():
                return {"families": [], "note": "No proposal yet: run uv run jarvis versions scan"}
            data = yaml.safe_load(path.read_text()) or {}
            return {"families": data.get("families", []), "generated_at": data.get("generated_at")}

        def _set_version(self, body: dict):
            import yaml

            from jarvis.versions.registry import accept

            family, action = str(body.get("family", "")), str(body.get("action", "")).strip()
            path = hub.settings.jarvis_dir / "versions" / "proposal.yaml"
            data = yaml.safe_load(path.read_text())
            fam = next((f for f in data["families"] if f["id"] == family), None)
            if fam is None:
                return self._send_json({"error": "unknown family"}, HTTPStatus.BAD_REQUEST)
            members = {m["rel"] for m in fam["members"]}
            if not (action in ("accept", "skip", "review") or (action.startswith("override:") and action.split(":", 1)[1] in members)):
                return self._send_json({"error": "action must be accept, skip, review or override:<member path>"}, HTTPStatus.BAD_REQUEST)
            fam["action"] = action
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=140))
            counts = accept(hub.settings)
            return self._send_json({"ok": True, "family": family, "action": action, "registry": counts})

    return Handler


def serve(settings: Settings, port: int = DEFAULT_PORT, listen: bool = False, mute: bool = False, on_ready=None) -> None:
    from jarvis.web.galaxy import load

    hub = Hub(settings, mute)
    load(settings)  # build the galaxy before the first page load
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(hub, port))
    httpd.daemon_threads = True
    stop = threading.Event()
    if listen:
        from jarvis.voice.listen import run as listen_run

        hub.listening = True

        def voice_loop():
            try:
                listen_run(settings, hub.get_voice(), mute=mute, emit=hub.emit, history=hub.history, stop=stop)
            finally:
                hub.listening = False

        threading.Thread(target=voice_loop, daemon=True).start()
    if on_ready:
        on_ready(f"http://127.0.0.1:{port}/")
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
