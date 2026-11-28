"""Turn a file into Markdown text plus metadata.

Runs inside worker processes, so everything here must be importable and picklable.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "2"  # bump to force every card to be regenerated


@dataclass
class Parsed:
    text: str
    title: str
    meta: dict = field(default_factory=dict)  # frontmatter of a Markdown source
    pages: int = 0
    needs_ocr: bool = False
    truncated: bool = False
    parser: str = ""
    error: str = ""


GENERIC_TITLES = re.compile(r"^(untitled|document\d*|microsoft word.*|title|slide \d+|sheet\d*|presentation\d*)$", re.I)


def doc_title(converter_title: str | None, stem: str) -> str:
    """Filenames are the most reliable titles for business documents; a converter's title wins only if meaningful."""
    candidate = (converter_title or "").strip()
    if candidate and not GENERIC_TITLES.match(candidate) and len(candidate) <= 150:
        return candidate
    return clean_title(stem)


def clean_title(stem: str) -> str:
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" -")
    return stem or "Untitled"


def _first_heading(text: str) -> str | None:
    match = re.search(r"^#\s+(.+)$", text[:3000], re.MULTILINE)
    return match.group(1).strip() if match else None


def _markdown(path: Path) -> Parsed:
    import frontmatter

    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        post = frontmatter.loads(raw)
        meta, body = dict(post.metadata), post.content
    except Exception:  # malformed YAML: keep the text, drop the metadata
        meta, body = {}, raw
    meta = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in meta.items()}
    title = str(meta.get("title") or _first_heading(body) or clean_title(path.stem))
    return Parsed(body, title, meta, parser="frontmatter")


def _text(path: Path) -> Parsed:
    return Parsed(path.read_text(encoding="utf-8", errors="replace"), clean_title(path.stem), parser="text")


def _pdf(path: Path) -> Parsed:
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer

    pages_text: list[str] = []
    for number, layout in enumerate(extract_pages(str(path)), start=1):
        parts = [el.get_text() for el in layout if isinstance(el, LTTextContainer)]
        pages_text.append(f"<!-- page {number} -->\n" + "".join(parts).strip())
    text = "\n\n".join(pages_text)
    words = len(re.findall(r"[A-Za-z]{2,}", text))
    title = clean_title(path.stem)
    return Parsed(text, title, pages=len(pages_text), needs_ocr=words < 20 * max(1, min(len(pages_text), 3)), parser="pdfminer")


def _markitdown(path: Path) -> Parsed:
    from markitdown import MarkItDown

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = MarkItDown().convert(str(path))
    text = result.text_content or ""
    return Parsed(text, doc_title(result.title, path.stem), parser="markitdown")


def _textutil(path: Path) -> Parsed:
    """Legacy Word (.doc) and RTF via macOS's built-in converter."""
    import subprocess

    out = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)], capture_output=True, text=True, timeout=120, check=True)
    return Parsed(out.stdout, clean_title(path.stem), parser="textutil")


def parse(path: Path, max_chars: int) -> Parsed:
    ext = path.suffix.lower()
    try:
        if ext in {".md", ".markdown"}:
            parsed = _markdown(path)
        elif ext in {".txt"}:
            parsed = _text(path)
        elif ext == ".pdf":
            parsed = _pdf(path)
        elif ext in {".doc", ".rtf"}:
            parsed = _textutil(path)
        else:
            parsed = _markitdown(path)
    except Exception as exc:  # noqa: BLE001 - one bad file must never stop the run
        return Parsed("", clean_title(path.stem), error=f"{type(exc).__name__}: {str(exc).splitlines()[-1][:200] if str(exc) else ''}")
    if len(parsed.text) > max_chars:
        parsed.text = parsed.text[:max_chars]
        parsed.truncated = True
    return parsed


def parse_job(args: tuple[str, int]) -> tuple[str, Parsed]:
    """Process-pool entry point."""
    path, max_chars = args
    return path, parse(Path(path), max_chars)
