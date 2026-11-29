"""Things Jarvis does, each returning a receipt. Jarvis never says "done" without one (PDF law)."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from jarvis.config import Settings


@dataclass
class Receipt:
    ok: bool
    message: str


def open_file(settings: Settings, rel: str, reveal: bool = False) -> Receipt:
    path = settings.root / rel
    if not path.exists():
        return Receipt(False, f"I'm afraid {rel} is no longer where the index left it.")
    args = ["open", "-R", str(path)] if reveal else ["open", str(path)]
    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        return Receipt(False, f"macOS declined to open {path.name}: {result.stderr.strip() or 'no reason given'}.")
    return Receipt(True, f"{'Revealed' if reveal else 'Opened'} {path.name}.")


ORDINALS = {"first": 1, "one": 1, "second": 2, "two": 2, "third": 3, "three": 3, "fourth": 4, "four": 4,
            "fifth": 5, "five": 5, "sixth": 6, "six": 6, "last": -1}
TARGET = (r"(?:(?:number|source|file|no\.?)\s*)?"
          r"(it|that|this|the (?:first|second|third|fourth|fifth|sixth|last)(?: one| source| file)?|\d+|one|two|three|four|five|six)")
OPEN_RE = re.compile(r"^\s*(?:please\s+)?(open|show|reveal)\s+(?:me\s+)?" + TARGET + r"(\s+in\s+finder)?\s*[.!?]?\s*$", re.I)
READ_RE = re.compile(r"^\s*(?:please\s+)?(?:can you\s+|could you\s+)?read\s+(?:me\s+)?(?:out\s+)?" + TARGET
                     + r"(?:\s+(?:out|aloud|to me))?(?:\s+please)?\s*[.!?]?\s*$", re.I)

FOCUS_RE = re.compile(r"^\s*(?:please\s+)?(?:(?:let'?s\s+)?focus\s+on|ask\s+about|let'?s\s+talk\s+about|zoom\s+in\s+on)\s+" + TARGET
                      + r"\s*[.!?]?\s*$", re.I)


def parse_focus(command: str) -> tuple[int | None] | None:
    """'focus on 2' / 'ask about the first one' → (2,) / (1,): the next question is answered from that file only."""
    match = FOCUS_RE.match(command)
    return (_number(match.group(1).lower()),) if match else None


def parse_open(command: str) -> tuple[int | None, bool] | None:
    """'open it' → (None, False) meaning the top cited source; 'open number two' → (2, False);
    'show 3 in finder' → (3, True). Returns None if this isn't an open command."""
    match = OPEN_RE.match(command)
    if not match:
        return None
    verb, target, finder = match.group(1).lower(), match.group(2).lower(), bool(match.group(3))
    return _number(target), finder or verb == "reveal"


def parse_read(command: str) -> tuple[int | None] | None:
    """'read it' → (None,) meaning the top file; 'read number two' → (2,); 'read 3 aloud' → (3,).
    Returns None if this isn't a read command."""
    match = READ_RE.match(command)
    return (_number(match.group(1).lower()),) if match else None


def _number(target: str) -> int | None:
    if target in ("it", "that", "this"):
        return None
    if target.isdigit():
        return int(target)
    return ORDINALS.get(target.replace("the ", "").split()[0])
