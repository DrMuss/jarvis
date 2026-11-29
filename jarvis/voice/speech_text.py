"""Turn an on-screen answer into text that sounds right aloud, and pack it into speakable chunks.

Chunking law (from the PDF pack): sentence-packed chunks of ~170 characters, never cut inside a
sentence, and the first chunk is NOT shortened to start sooner. A voice that pauses mid-sentence
sounds broken; one that starts a beat later and flows sounds alive.
"""

from __future__ import annotations

import re

CHUNK_CHARS = 170
# Measured 2026-11-29 on an M4 Max (4 questions): first whole sentence → first audio 1.06 s median, 0 gaps;
# waiting for a full chunk (PDF rule) → 3.76 s, 0 gaps. Sentences are never split either way.
FIRST_CHUNK_MIN = 40

REPLACEMENTS = [
    (re.compile(r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]"), ""),                          # [2], [1, 3] are for the screen
    (re.compile(r"\*\*|__|`|^#+\s*", re.M), ""),                                 # markdown emphasis / headings
    (re.compile(r"\bSILVA\b"), "Silva"),                                          # not "S-I-L-V-A"
    (re.compile(r"\bT&Cs?\b"), "terms and conditions"),
    (re.compile(r"\bv(\d+)\.(\d+)\b"), r"version \1 point \2"),                   # v7.3 → version 7 point 3
    (re.compile(r"\bv(\d+)\b"), r"version \1"),
    (re.compile(r"\b([\w.+-]+)@([\w-]+)\.([a-z]{2,})\b", re.I), r"\1 at \2 dot \3"),
    (re.compile(r"https?://(www\.)?"), ""),
    (re.compile(r"\be\.g\.", re.I), "for example"),
    (re.compile(r"\bi\.e\.", re.I), "that is"),
    (re.compile(r"\betc\.", re.I), "and so on"),
    (re.compile(r"\s+"), " "),
]

# A sentence ends at . ! ? followed by a space and a capital/quote/digit, but not after common
# abbreviations or inside numbers like 50.4 or £3.50.
ABBREVIATIONS = r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bNo)(?<!\bLtd)(?<!\bInc)(?<!\bSt)(?<!\bvs)(?<!\bCo)"
SENTENCE_END = re.compile(ABBREVIATIONS + r"([.!?…]+[\"')\]]*)\s+(?=[A-Z0-9\"'(£$])")


def speakable(text: str) -> str:
    for pattern, replacement in REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text.strip()


def sentences(text: str) -> list[str]:
    parts, start = [], 0
    for match in SENTENCE_END.finditer(text):
        parts.append(text[start:match.end(1)].strip())
        start = match.end()
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def pack(sentence_list: list[str], limit: int = CHUNK_CHARS) -> list[str]:
    """Whole sentences per chunk, up to ~limit characters. A sentence longer than the limit is its own chunk."""
    chunks, current = [], ""
    for sentence in sentence_list:
        if current and len(current) + 1 + len(sentence) > limit:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


CITATION = re.compile(r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]")


class StreamPacker:
    """Feed streamed tokens in; get complete, speakable chunks out as soon as a full chunk exists.

    Finished sentences are cut off the front of the raw buffer as they complete; nothing already
    queued is ever re-parsed. Only complete citations are stripped, so a half-streamed "[" is safe.
    """

    def __init__(self, limit: int = CHUNK_CHARS, first_chunk_min: int | None = None):
        self.limit = limit
        # The first chunk may be a single whole sentence of at least this many characters (never a
        # partial one). None = the PDF's rule: wait for a full ~limit chunk. Gaps are measured either way.
        self.first_chunk_min = first_chunk_min
        self.started = False
        self.buffer = ""
        self.pending: list[str] = []   # finished sentences, already speakable, not yet spoken

    def feed(self, piece: str) -> list[str]:
        self.buffer = CITATION.sub("", self.buffer + piece)
        while True:
            match = SENTENCE_END.search(self.buffer)
            if not match:
                break
            sentence = speakable(self.buffer[:match.end(1)])
            if sentence:
                self.pending.append(sentence)
            self.buffer = self.buffer[match.end():]
        waiting = sum(len(s) + 1 for s in self.pending)
        if (not self.started and self.first_chunk_min is not None and self.pending
                and len(self.pending[0]) >= self.first_chunk_min):
            self.started = True
            first, self.pending = self.pending[0], self.pending[1:]
            return [first, *self.feed("")]
        if waiting < self.limit:
            return []                  # not a full chunk yet: wait rather than ship a short chunk
        self.started = True
        chunks = pack(self.pending, self.limit)
        if len(chunks) > 1 and len(chunks[-1]) < self.limit:
            ready, self.pending = chunks[:-1], sentences(chunks[-1])   # the short tail waits for more
        else:
            ready, self.pending = chunks, []
        return ready

    def flush(self) -> list[str]:
        tail = speakable(self.buffer)
        self.buffer = ""
        items, self.pending = [*self.pending, *([tail] if tail else [])], []
        return pack(items, self.limit)
