"""Turn a file into Markdown text plus metadata.

Runs inside worker processes, so everything here must be importable and picklable.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "2"  # bump to force every card to be regenerated
# Per-type versions on top of PARSER_VERSION: bump one to re-process only that type.
TYPE_VERSIONS = {".md": "5", ".markdown": "5"}  # 3-4: lenient frontmatter; 5: filename title when no frontmatter title


def version_for(ext: str) -> str:
    extra = TYPE_VERSIONS.get(ext.lower())
    return f"{PARSER_VERSION}.{extra}" if extra else PARSER_VERSION


def lenient_frontmatter(raw: str) -> tuple[dict, str] | None:
    """Frontmatter that strict YAML rejects (e.g. `related: [[a]], [[b]]`): read it key by key."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", raw, re.S)
    if not match:
        return None
    import yaml

    meta: dict = {}
    key = None
    for line in match.group(1).splitlines():
        top = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if top:
            key, value = top.group(1), top.group(2).strip()
            if "[[" in value:  # wiki-links: [[a]], [[b]] → ["a", "b"]
                parsed = re.findall(r"\[\[([^\]]+)\]\]", value)
            else:
                try:
                    parsed = yaml.safe_load(value) if value else ""
                except yaml.YAMLError:
                    parsed = value
            meta[key] = parsed if parsed is not None else ""
        elif key and line.startswith((" ", "\t")):  # continuation of a folded value
            meta[key] = f"{meta[key]} {line.strip()}".strip() if isinstance(meta[key], str) else meta[key]
    return meta, match.group(2)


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
    except Exception:  # strict YAML rejected it: read the frontmatter key by key instead
        lenient = lenient_frontmatter(raw)
        meta, body = lenient if lenient else ({}, raw)
    meta = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in meta.items()}
    # No frontmatter title: the filename beats the first heading, which is often a company name
    # ("SILVATREE EXCHANGE LTD") or a section ("Definitions and Interpretations").
    title = str(meta.get("title") or clean_title(path.stem.replace("-", " ")).capitalize() if not meta.get("title") else meta["title"])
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
    if words >= 20 * max(1, min(len(pages_text), 3)):
        return Parsed(text, title, pages=len(pages_text), parser="pdfminer")
    try:  # little or no text layer: a scan
        ocr_pages = _ocr_pdf(path)
    except Exception as exc:  # noqa: BLE001 - keep the run going, report the scan as unreadable
        return Parsed(text, title, pages=len(pages_text), needs_ocr=True, parser=f"pdfminer (ocr failed: {type(exc).__name__})")
    ocr_text = "\n\n".join(f"<!-- page {i} -->\n{page}" for i, page in enumerate(ocr_pages, start=1))
    ocr_words = len(re.findall(r"[A-Za-z]{2,}", ocr_text))
    return Parsed(ocr_text if ocr_words > words else text, title, pages=len(pages_text),
                  needs_ocr=ocr_words < 10, parser="ocr (apple vision)")


OCR_MAX_PAGES = 60


def _ocr_pdf(path: Path) -> list[str]:
    """Scanned PDF → text per page with Apple Vision (on-device, offline)."""
    import pypdfium2 as pdfium
    from ocrmac import ocrmac

    pages: list[str] = []
    pdf = pdfium.PdfDocument(str(path))
    for index in range(min(len(pdf), OCR_MAX_PAGES)):
        image = pdf[index].render(scale=2.5).to_pil()
        lines = ocrmac.OCR(image, recognition_level="accurate", language_preference=["en-US"]).recognize()
        # Vision boxes are (x, y, w, h) from the bottom-left: read top-to-bottom, then left-to-right.
        lines.sort(key=lambda r: (-round(r[2][1] + r[2][3], 2), r[2][0]))
        pages.append("\n".join(text for text, confidence, _ in lines if confidence >= 0.3))
    return pages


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
