"""Watch every network connection during a turn (plan.md Phase 6, PDF Prompt 08).

Two layers:
1. In-process: socket connect/connect_ex and DNS lookups are wrapped, so every connection Jarvis's
   own Python opens is logged with its host and the code that opened it.
2. Operating system: `lsof` is sampled for this process AND the Ollama server (a separate app), so
   connections made outside Python (native libraries, the brain) are seen too.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass, field


@dataclass
class Connection:
    host: str
    port: int | None
    via: str          # python | dns | lsof:<process>
    where: str = ""   # code that opened it (python) or process name (lsof)


def is_local(host: str) -> bool:
    host = (host or "").strip("[]").split("%")[0]
    if host in ("localhost", "", "*"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith(".local") is False and host == socket.gethostname()
    return ip.is_loopback or ip.is_unspecified


@dataclass
class Watcher:
    sample_every: float = 0.2
    connections: list[Connection] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)
    _originals: dict = field(default_factory=dict)

    def __enter__(self) -> "Watcher":
        self._patch()
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._unpatch()

    # ---- results
    def external(self) -> list[Connection]:
        seen, out = set(), []
        for c in self.connections:
            if not is_local(c.host) and (c.host, c.port, c.via) not in seen:
                seen.add((c.host, c.port, c.via))
                out.append(c)
        return out

    def local_count(self) -> int:
        return sum(is_local(c.host) for c in self.connections)

    # ---- layer 1: python sockets
    def _patch(self) -> None:
        watcher = self
        original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex
        original_getaddrinfo = socket.getaddrinfo

        def caller() -> str:
            frames = [f for f in traceback.extract_stack()[:-3] if "netwatch" not in f.filename and "/socket.py" not in f.filename]
            frame = frames[-1] if frames else None
            return f"{os.path.basename(frame.filename)}:{frame.lineno}" if frame else ""

        def record(address) -> None:
            if isinstance(address, tuple) and address:
                watcher.connections.append(Connection(str(address[0]), int(address[1]) if len(address) > 1 else None, "python", caller()))

        def connect(sock, address):
            record(address)
            return original_connect(sock, address)

        def connect_ex(sock, address):
            record(address)
            return original_connect_ex(sock, address)

        def getaddrinfo(host, *args, **kwargs):
            if host is not None and not is_local(str(host)):
                watcher.connections.append(Connection(str(host), args[0] if args else None, "dns", caller()))
            return original_getaddrinfo(host, *args, **kwargs)

        self._originals = {"connect": original_connect, "connect_ex": original_connect_ex, "getaddrinfo": original_getaddrinfo}
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, getaddrinfo

    def _unpatch(self) -> None:
        socket.socket.connect = self._originals["connect"]
        socket.socket.connect_ex = self._originals["connect_ex"]
        socket.getaddrinfo = self._originals["getaddrinfo"]

    # ---- layer 2: operating system (this process + the Ollama server)
    def _pids(self) -> dict[int, str]:
        pids = {os.getpid(): "jarvis"}
        out = subprocess.run(["pgrep", "-x", "ollama"], capture_output=True, text=True).stdout.split()
        out += subprocess.run(["pgrep", "-f", "ollama serve|ollama runner|Ollama.app"], capture_output=True, text=True).stdout.split()
        for pid in out:
            if pid.isdigit():
                pids.setdefault(int(pid), "ollama")
        return pids

    def _sample(self) -> None:
        pids = self._pids()
        while not self._stop.is_set():
            for pid, name in pids.items():
                result = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-i"], capture_output=True, text=True)
                for line in result.stdout.splitlines()[1:]:
                    parts = line.split()
                    if "->" not in line:
                        continue                                   # listening sockets, not connections
                    remote = parts[-2] if parts[-1].startswith("(") else parts[-1]
                    remote = remote.split("->", 1)[1]
                    host, _, port = remote.rpartition(":")
                    self.connections.append(Connection(host, int(port) if port.isdigit() else None, f"lsof:{name}", f"pid {pid}"))
            time.sleep(self.sample_every)
