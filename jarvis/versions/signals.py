"""Signals read from a document's name, path, metadata and content that say which version it is.

Every signal is recorded alongside the decision, so the proposal can explain itself.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

VERSION_RE = re.compile(r"(?:^|[\s_\-(\[.])v(?:er(?:sion)?)?[\s_.]?(\d+(?:\.\d+){0,3})(?=$|[\s_\-)\].a-z])", re.I)
ISO_DATE_RE = re.compile(r"(20\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")
YYMMDD_RE = re.compile(r"(?:^|[\s_\-])(2\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=$|[\s_\-])")
DMY_TEXT_RE = re.compile(r"(?<!\d)(\d{1,2})[\s_\-]?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s_\-]?(20\d{2}|\d{2})(?!\d)", re.I)

# Words in a name that say something about its standing. Positive = later/authoritative.
MARKERS = {
    "corrected": 3, "final": 2, "signed": 2, "approved": 2, "executed": 2, "current": 2,
    "draft": -2, "marked up": -2, "markup": -2, "for review": -1, "review": -1, "wip": -2,
    "old": -3, "deprecated": -3, "superseded": -3, "copy": -1,
}
ARCHIVE_DIR_RE = re.compile(r"(^|/)(_?archive[^/]*|old|_superseded|_deprecated|deprecated|unsorted[^/]*)(/|$)", re.I)

# Jurisdictions and editions: documents that differ in these are variants, never versions.
VARIANT_TOKENS = {
    "uk": "uk", "gb": "uk", "canada": "ca", "ca": "ca", "australia": "au", "au": "au", "nz": "nz",
    "newzealand": "nz", "usa": "us", "us": "us", "singapore": "sg", "sg": "sg", "ireland": "ie",
    "network": "network-edition", "standby": "standby", "affiliate": "affiliate", "affiliates": "affiliate",
    "introducer": "introducer", "advisory": "advisory", "employee": "employee",
}
# Other organisations' documents never join a Silvatree chain.
ORGS = ("bbx", "bartercard", "barter traders", "hmrc", "zignuts")

NOISE_RE = re.compile(
    r"\b(v(?:er(?:sion)?)?\s?\d+(?:\.\d+)*|\d{6,8}|\d{4}[-_]\d{2}[-_]\d{2}|\(\d+\)|copy|corrected|final|signed|draft|"
    r"marked\s?up|markup|for review|review|smooth|new|old|updated|latest|adam|response|wip|\d{1,2}(?:jan|feb|mar|apr|may|jun|"
    r"jul|aug|sep|oct|nov|dec)[a-z]*\d{2,4}|tracked|clean|v)\b",
    re.I,
)


# Records come in series (one per month, per invoice): never versions of each other.
RECORD_RE = re.compile(r"\b(invoices?|inv|statements?|receipts?|bills?|payslips?|remittances?|bank|acc|account\s?\d+|tax\s?invoices?|credit\s?notes?|orders?)\b", re.I)
MONTH_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", re.I)
GENERIC_NAMES = {"readme", "changelog", "index", "notes", "contributing", "license", "todo", "untitled", "document", "summary"}


@dataclass
class Signals:
    version: tuple[int, ...] | None = None
    version_source: str = ""
    date: str | None = None          # ISO date, best available
    date_source: str = ""            # filename | frontmatter | docx-properties | file-mtime
    marker: int = 0
    markers: list[str] = field(default_factory=list)
    archived: bool = False
    canonical_authority: bool = False
    variants: frozenset[str] = frozenset()
    org: str = "silvatree"
    name_key: str = ""
    repo_source_of_truth: bool = False   # silvatree-docs Markdown outside _source/ and archives
    is_record: bool = False              # invoice, statement… (a series, not versions)
    identifiers: frozenset[str] = frozenset()  # months / document numbers in the name
    generic_name: bool = False


def name_key(stem: str) -> str:
    s = stem.replace("_", " ").replace("-", " ").replace(".", " ")
    s = NOISE_RE.sub(" ", s.lower())
    s = re.sub(r"[^a-z ]+", " ", s)
    return " ".join(w for w in s.split() if len(w) > 1)


def parse_version(*texts: str) -> tuple[tuple[int, ...] | None, str]:
    for label, text in zip(("filename", "title"), texts):
        match = VERSION_RE.search(text or "")
        if match:
            return tuple(int(p) for p in match.group(1).split(".")), label
    return None, ""


def _valid(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def date_from_name(stem: str) -> str | None:
    for regex in (ISO_DATE_RE,):
        match = regex.search(stem)
        if match:
            return _valid(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    match = DMY_TEXT_RE.search(stem)
    if match:
        year = int(match.group(3))
        return _valid(year + 2000 if year < 100 else year, MONTHS[match.group(2).lower()[:3]], int(match.group(1)))
    match = YYMMDD_RE.search(stem)
    if match:
        return _valid(2000 + int(match.group(1)), int(match.group(2)), int(match.group(3)))
    return None


def docx_modified(path: Path) -> str | None:
    """dcterms:modified from a .docx/.pptx/.xlsx core properties (set by Office on save)."""
    if path.suffix.lower() not in {".docx", ".pptx", ".xlsx"}:
        return None
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("docProps/core.xml").decode("utf-8", "ignore")
    except Exception:
        return None
    match = re.search(r"<dcterms:modified[^>]*>(\d{4}-\d{2}-\d{2})", xml)
    if match and not match.group(1).startswith(("1601", "1980")):  # Office/zip placeholder dates
        return match.group(1)
    return None


def read_signals(root: Path, rel: str, title: str, meta: dict, mtime_ns: int | None) -> Signals:
    path = root / rel
    stem = path.stem
    lowered = f"{rel} {title}".lower().replace("_", " ").replace("-", " ")
    sig = Signals(name_key=name_key(stem))

    sig.version, sig.version_source = parse_version(stem, title)
    if sig.version is None and meta.get("version"):
        sig.version, sig.version_source = parse_version(f"v{meta['version']}", "")
        sig.version_source = "frontmatter" if sig.version else ""

    for source, value in (("filename", date_from_name(stem)),
                          ("frontmatter", str(meta.get("last_reviewed") or meta.get("date") or "")[:10] or None),
                          ("docx-properties", docx_modified(path))):
        if value and re.match(r"\d{4}-\d{2}-\d{2}$", value):
            sig.date, sig.date_source = value, source
            break
    if sig.date is None and mtime_ns:
        sig.date = datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).date().isoformat()
        sig.date_source = "file-mtime"

    name_text = f" {stem.lower().replace('_', ' ').replace('-', ' ')} "
    for word, score in MARKERS.items():
        if f" {word} " in name_text or (word == "copy" and re.search(r"\(\d+\)", stem)):
            sig.marker += score
            sig.markers.append(word if word != "copy" or "copy" in name_text else "(n) copy")
    sig.archived = bool(ARCHIVE_DIR_RE.search(rel.rsplit("/", 1)[0] if "/" in rel else ""))
    if sig.archived:
        sig.marker -= 3
        sig.markers.append("archive folder")

    authority = str(meta.get("authority") or "")
    sig.canonical_authority = authority.endswith("canonical") and str(meta.get("precedence", "1")) == "1"

    tokens = set(re.findall(r"[a-z]+", stem.lower().replace("_", " ")))
    camel = set(t.lower() for t in re.findall(r"[A-Z][a-z]+", stem))  # TermsUK -> Terms, UK handled below
    upper = set(t.lower() for t in re.findall(r"[A-Z]{2,}", stem))
    sig.variants = frozenset(VARIANT_TOKENS[t] for t in tokens | camel | upper if t in VARIANT_TOKENS)

    sig.repo_source_of_truth = (rel.startswith("silvatree-docs/") and path.suffix.lower() == ".md"
                                and "/_source/" not in rel and not sig.archived)
    folders = rel.rsplit("/", 1)[0].replace("_", " ").replace("-", " ") if "/" in rel else ""
    sig.is_record = (bool(RECORD_RE.search(stem.replace("_", " ").replace("-", " ")) or RECORD_RE.search(folders))
                     or rel.lower().startswith(("bankstatements/", "aws/", "tax/")))
    stem_text = stem.replace("_", " ").replace("-", " ")
    numbers = {n for n in re.findall(r"\d{2,}", VERSION_RE.sub(" ", stem_text))}
    sig.identifiers = frozenset({m.lower()[:3] for m in MONTH_RE.findall(stem_text)} | numbers)
    sig.generic_name = stem.lower().strip("_- ") in GENERIC_NAMES

    era = str(meta.get("era") or meta.get("applies_to") or "").lower()
    for org in ORGS:
        if org in lowered or org in era:
            sig.org = org
            break
    return sig
