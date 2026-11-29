"""Change notes: what changed between adjacent versions, summarised by the local brain.

Cached by (older sha, newer sha) in the machine-local data dir, so each pair is summarised once.
"""

from __future__ import annotations

import difflib
import json
import re

import ollama

from jarvis.config import Settings
from jarvis.index.store import Store
from jarvis.versions.scan import Family, _doc_text

MAX_DIFF_CHARS = 20000
NOTES_VERSION = "3"  # bump to regenerate every cached note
PROMPT = """You compare two versions of a business document. List the substantive changes from OLDER to NEWER as at most 4 short bullet points, each under 25 words. Focus on figures, fees, clauses, parties, dates and obligations. Ignore formatting, numbering and wording-only edits. Never invent a change that is not in the diff. If nothing substantive changed, reply exactly: No substantive changes.

Document: {subject}
OLDER: {older}
NEWER: {newer}

CHANGED LINES ("-" only in OLDER, "+" only in NEWER){truncated}:
{diff}"""


def _text_for(settings: Settings, store: Store, rel: str) -> tuple[str, str]:
    row = store.file_row(rel)
    sha = row["sha256"] if row else ""
    doc = store.doc(sha) if sha else None
    return sha, _doc_text(settings, doc["primary_rel"] if doc else rel, doc["card_rel"] if doc else None)


def _overlap(old: str, new: str) -> float:
    a = set(re.findall(r"[a-z0-9£%]+", old.lower()))
    b = set(re.findall(r"[a-z0-9£%]+", new.lower()))
    return len(a & b) / max(1, len(a | b))


def _diff(old: str, new: str) -> tuple[str, bool]:
    def lines(text: str) -> list[str]:
        text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)  # frontmatter is metadata, not content
        return [re.sub(r"\s+", " ", l).strip() for l in text.splitlines() if l.strip() and not l.startswith("<!--")]

    changed = [l for l in difflib.unified_diff(lines(old), lines(new), lineterm="", n=0)
               if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    text = "\n".join(changed)
    return (text[:MAX_DIFF_CHARS], True) if len(text) > MAX_DIFF_CHARS else (text, False)


def summarise_pair(settings: Settings, store: Store, cache: dict, subject: str, older: str, newer: str, labels: tuple[str, str]) -> str:
    old_sha, old_text = _text_for(settings, store, older)
    new_sha, new_text = _text_for(settings, store, newer)
    key = f"{NOTES_VERSION}:{old_sha}:{new_sha}"
    if key in cache:
        return cache[key]
    diff, truncated = _diff(old_text, new_text)
    rewritten = _overlap(old_text, new_text) < 0.45
    if not diff.strip():
        note = "No substantive changes."
    else:
        reply = ollama.chat(
            model=settings.brain_model,
            messages=[{"role": "user", "content": PROMPT.format(subject=subject, older=labels[0], newer=labels[1], diff=diff,
                                                                  truncated=" (truncated: the documents differ a lot)" if truncated else "")}],
            think=False, options={"temperature": 0.1, "num_predict": 350, "num_ctx": 16384}, keep_alive="30m",
        )
        note = (reply.message.content or "").strip()
        if rewritten:
            note = ("Largely rewritten (most of the wording differs); compare the documents directly."
                    if "no substantive" in note.lower()
                    else "Largely rewritten. Highlights:\n" + note)
    cache[key] = note
    return note


def add_change_notes(settings: Settings, families: list[Family], key_only: bool = True, progress=None) -> int:
    from jarvis.versions.scan import _is_key_document

    store = Store(settings.data_dir)
    cache_path = settings.data_dir / "change_notes.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    done = 0
    for fam in families:
        if fam.kind != "version-chain" or (key_only and not _is_key_document(fam)):
            continue
        # best member of each version group, newest first
        heads = {}
        for m in fam.members:
            if m.version_group not in heads and m.role != "near-copy":
                heads[m.version_group] = m
        ordered = [heads[g] for g in sorted(heads)]
        notes = []
        for newer, older in zip(ordered, ordered[1:]):
            label = lambda m: f"{m.rel} ({'v' + m.version if m.version else m.date or 'undated'})"  # noqa: E731
            note = summarise_pair(settings, store, cache, fam.subject, older.rel, newer.rel, (label(older), label(newer)))
            head = f"{older.version and 'v' + older.version or older.date} → {newer.version and 'v' + newer.version or newer.date}"
            bullets = [re.sub(r"^[\s*\-•]+", "", line).strip() for line in note.splitlines() if line.strip()]
            notes.append(f"**{head}** ({older.rel.split('/')[-1]} → {newer.rel.split('/')[-1]}): " + " · ".join(bullets))
            done += 1
            cache_path.write_text(json.dumps(cache, indent=1))
            if progress:
                progress()
        fam.change_notes = notes
    return done
