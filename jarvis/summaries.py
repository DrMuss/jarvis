"""One-sentence summaries of each document, for the page's file links (written at index time, not per answer).

Stored in the document's library card (<root>/_jarvis/library/…md) as `summary`, with `summary_by: jarvis`
and the source's sha256. A summary a person wrote (no `summary_by: jarvis`) is never replaced; a Jarvis
summary is redone when the source changes. Markdown sources that carry their own `description` or
`summary` frontmatter use that and cost nothing.
"""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable

from jarvis.config import Settings
from jarvis.index.store import Store
from jarvis.ingest import cards

SOURCE_CHARS = 3500     # the opening of the document is enough to say what it is
SUMMARY_CHARS = 160
PROMPT = ("You write one-line descriptions for a document library. In ONE plain sentence of at most 22 words, say what "
          "this document is and what it covers, so someone can decide whether to open it. Start with what it is "
          "(e.g. 'Signed agreement…', 'Spreadsheet of…', 'Guide to…'). No names of private individuals, no email "
          "addresses or phone numbers, no figures unless they are the point of the document, no preamble.")


def _own_description(meta_json: str | None) -> str:
    try:
        meta = json.loads(meta_json or "{}")
    except ValueError:
        return ""
    for key in ("description", "summary"):
        value = meta.get(key)
        if isinstance(value, str) and len(value.strip()) >= 20:
            return value.strip()
    return ""


def clean(text: str) -> str:
    from jarvis.answer import redact

    text = re.sub(r"\s+", " ", text).strip().strip('"\'“”')
    text = re.sub(r"^(summary|description|this document)\s*:\s*", "", text, flags=re.I)
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
    first = redact(first)
    if len(first) > SUMMARY_CHARS:
        first = first[:SUMMARY_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return first


@lru_cache(maxsize=4096)
def _card_summary(path: str, mtime_ns: int) -> str:
    post = cards.read_card(Path(path))
    return str(post.metadata.get("summary") or "").strip() if post else ""


def summary_for(settings: Settings, store: Store, sha256: str) -> str:
    """The stored one-liner for a document, or '' (the page then falls back to the matched passage)."""
    doc = store.doc(sha256) if sha256 else None
    if not doc:
        return ""
    own = _own_description(doc["meta_json"])
    if own:
        return clean(own)
    if not doc["card_rel"]:
        return ""
    path = settings.root / doc["card_rel"]
    try:
        return _card_summary(str(path), path.stat().st_mtime_ns)
    except OSError:
        return ""


def _needs_summary(post, sha256: str) -> bool:
    meta = post.metadata
    if meta.get("summary") and meta.get("summary_by") != "jarvis":
        return False                                  # a person wrote it: theirs to keep
    return not meta.get("summary") or meta.get("summary_sha256") != sha256


def pending(settings: Settings, store: Store) -> list:
    rows = store.db.execute("SELECT sha256, primary_rel, title, card_rel, meta_json FROM docs "
                            "WHERE kind = 'content' AND status = 'indexed' AND card_rel IS NOT NULL ORDER BY primary_rel").fetchall()
    out = []
    for row in rows:
        if _own_description(row["meta_json"]):
            continue
        post = cards.read_card(settings.root / row["card_rel"])
        if post is not None and _needs_summary(post, row["sha256"]):
            out.append(row)
    return out


def summarize_one(settings: Settings, title: str, rel: str, body: str) -> str:
    from jarvis.answer import _plain, redact
    from jarvis.brain import llm

    text = redact(_plain(body))[:SOURCE_CHARS]
    messages = [{"role": "system", "content": PROMPT},
                {"role": "user", "content": f"FILE: {rel}\nTITLE: {title}\n\n{text or '(no readable text)'}\n\nOne sentence:"}]
    return clean(llm.chat(settings, messages, max_tokens=70, temperature=0.1))


def write_summary(path: Path, summary: str, sha256: str) -> None:
    import frontmatter

    post = cards.read_card(path)
    if post is None:
        return
    post.metadata.update({"summary": summary, "summary_by": "jarvis", "summary_sha256": sha256})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(frontmatter.dumps(post, sort_keys=False), encoding="utf-8")
    tmp.replace(path)


def summarize(settings: Settings, limit: int | None = None,
              progress: Callable[[int, int, str, str], None] | None = None) -> dict:
    """Write summaries for documents that lack one (or whose source changed). Resumable: stop any time."""
    store = Store(settings.data_dir)
    todo = pending(settings, store)
    total = len(todo) if limit is None else min(limit, len(todo))
    done, failed, started = 0, 0, time.perf_counter()
    for row in todo[:total]:
        path = settings.root / row["card_rel"]
        post = cards.read_card(path)
        body = post.content.split(cards.GENERATED_NOTE, 1)[-1] if post else ""
        try:
            summary = summarize_one(settings, row["title"] or Path(row["primary_rel"]).stem, row["primary_rel"], body)
        except Exception:  # noqa: BLE001 - one bad file never stops the run
            summary = ""
        if summary:
            write_summary(path, summary, row["sha256"])
            done += 1
        else:
            failed += 1
        if progress:
            progress(done + failed, total, row["primary_rel"], summary)
    return {"written": done, "failed": failed, "remaining": len(todo) - total + failed,
            "seconds": round(time.perf_counter() - started, 1)}
