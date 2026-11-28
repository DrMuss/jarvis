"""Split Markdown into retrieval chunks that keep their place in the document.

- Sections follow headings; each chunk records its heading trail ("Fees > Transaction Fee").
- Page markers (<!-- page N -->) set the page number of the chunks that follow.
- Tables are split by rows and every piece repeats the table header, so a spreadsheet chunk
  still says what its columns mean.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*$")
PAGE = re.compile(r"^<!--\s*page\s+(\d+)\s*-->$")


@dataclass
class Chunk:
    text: str
    heading: str
    page: int | None
    index: int = 0


def _blocks(text: str):
    """Yield (heading_trail, page, block_text). A block is a paragraph or a table."""
    trail: list[tuple[int, str]] = []
    page: int | None = None
    buffer: list[str] = []
    in_table = False

    def flush():
        nonlocal buffer
        if buffer and any(line.strip() for line in buffer):
            yield " > ".join(t for _, t in trail), page, "\n".join(buffer).strip()
        buffer = []

    for line in text.splitlines():
        stripped = line.strip()
        page_match = PAGE.match(stripped)
        heading_match = HEADING.match(stripped)
        is_table_line = stripped.startswith("|")
        if page_match:
            yield from flush()
            page = int(page_match.group(1))
            continue
        if heading_match:
            yield from flush()
            level = len(heading_match.group(1))
            trail = [t for t in trail if t[0] < level] + [(level, heading_match.group(2)[:120])]
            continue
        if not stripped or is_table_line != in_table:
            yield from flush()
            in_table = is_table_line
        if stripped:
            buffer.append(line.rstrip())
    yield from flush()


def _split_long(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]
    lines = block.splitlines()
    header: list[str] = []
    if len(lines) > 2 and lines[0].lstrip().startswith("|") and set(lines[1].replace("|", "").strip()) <= set("-: "):
        header, lines = lines[:2], lines[2:]
    pieces, current = [], list(header)
    for line in lines:
        if len("\n".join(current)) + len(line) > limit and len(current) > len(header):
            pieces.append("\n".join(current))
            current = list(header)
        while len(line) > limit:  # a single giant line: hard wrap
            pieces.append(line[:limit])
            line = line[limit:]
        current.append(line)
    if len(current) > len(header):
        pieces.append("\n".join(current))
    return pieces


def chunk_markdown(text: str, target: int = 3200, overlap: int = 400) -> list[Chunk]:
    chunks: list[Chunk] = []
    current: list[str] = []
    current_len = 0
    key: tuple[str, int | None] | None = None

    def emit():
        nonlocal current, current_len
        if current:
            chunks.append(Chunk("\n\n".join(current), key[0], key[1]))
            last = current[-1]
            is_table = last.lstrip().startswith("|")  # table pieces repeat their header instead
            tail = last[-overlap:] if overlap and not is_table else ""
            current = [tail] if tail else []
            current_len = len(tail) if current else 0

    for heading, page, block in _blocks(text):
        if key is not None and (heading, page) != key:
            emit()
            current, current_len = [], 0  # no overlap across sections
        key = (heading, page)
        for piece in _split_long(block, target):
            if current_len + len(piece) > target and current:
                emit()
            current.append(piece)
            current_len += len(piece) + 2
    if key is not None:
        emit()

    result = [c for c in chunks if re.search(r"[A-Za-z0-9]", c.text)]  # short sections matter ("Minimum: £200")
    for i, c in enumerate(result):
        c.index = i
    return result
