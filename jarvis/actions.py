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
OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(open|show|reveal)\s+(?:me\s+)?(?:(?:number|source|no\.?)\s*)?"
    r"(it|that|this|the (?:first|second|third|fourth|fifth|sixth|last)(?: one| source| file)?|\d+|one|two|three|four|five|six)"
    r"(\s+in\s+finder)?\s*[.!?]?\s*$", re.I)


def parse_open(command: str) -> tuple[int | None, bool] | None:
    """'open it' → (None, False) meaning the top cited source; 'open number two' → (2, False);
    'show 3 in finder' → (3, True). Returns None if this isn't an open command."""
    match = OPEN_RE.match(command)
    if not match:
        return None
    verb, target, finder = match.group(1).lower(), match.group(2).lower(), bool(match.group(3))
    reveal = finder or verb == "reveal"
    if target in ("it", "that", "this"):
        return None, reveal
    if target.isdigit():
        return int(target), reveal
    word = target.replace("the ", "").split()[0]
    return ORDINALS.get(word), reveal
