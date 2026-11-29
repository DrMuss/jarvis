"""`jarvis index`: walk → hash → parse (cached via library cards) → chunk → embed → store.

Incremental: a file is re-hashed only when its size or mtime changed, and a document is
re-parsed only when its content hash is new. Copies of the same content share one document.
Progress is committed as it goes, so an interrupted run resumes where it stopped.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn

from jarvis.config import Settings
from jarvis.index.embed import embed_texts
from jarvis.index.store import Store
from jarvis.ingest import cards
from jarvis.ingest.chunker import chunk_markdown
from jarvis.ingest.parsers import Parsed, parse_job, version_for
from jarvis.ingest.walker import Entry, markdown_twin, walk

console = Console()
EMBED_GROUP = 256  # chunks per embedding/storage round trip


@dataclass
class Report:
    scope: str
    seconds: float = 0.0
    files_seen: int = 0
    by_kind: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    credential_skips: list[str] = field(default_factory=list)
    hashed: int = 0
    docs_parsed: int = 0
    docs_from_card_cache: int = 0
    docs_unchanged: int = 0
    docs_removed: int = 0
    twins: int = 0
    chunks_written: int = 0
    duplicate_groups: int = 0
    redundant_copies: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    needs_ocr: list[str] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(self.__dict__, default=list, indent=1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def choose_primary(paths: list[str]) -> str:
    """Prefer the copy most likely to be the maintained one."""

    def rank(rel: str) -> tuple:
        parts = rel.lower().split("/")
        return (
            0 if parts[0] == "silvatree-docs" else 1,
            1 if any(p.startswith(("_archive", "archive", "old", "unsorted")) for p in parts) else 0,
            1 if "planningexercise" in parts else 0,
            len(parts),
            rel,
        )

    return sorted(paths, key=rank)[0]


def _label_fields(meta: dict) -> dict:
    def text(key: str) -> str:
        value = meta.get(key)
        return "" if value is None else str(value)

    return {"authority": text("authority"), "era": text("era"), "applies_to": text("applies_to"), "last_reviewed": text("last_reviewed")}


def _chunk_rows(sha: str, rel: str, kind: str, parsed: Parsed, settings: Settings) -> list[dict]:
    top = rel.split("/", 1)[0] if "/" in rel else ""
    ext = Path(rel).suffix.lower()
    labels = _label_fields(parsed.meta)
    if kind == "name_only":
        folder = rel.rsplit("/", 1)[0] if "/" in rel else "(top level)"
        pieces = [(f"File: {Path(rel).name}\nFolder: {folder}\nType: {ext.lstrip('.')} (no readable text)", "", None, 0)]
    else:
        pieces = [(c.text, c.heading, c.page, c.index) for c in chunk_markdown(parsed.text, settings.chunk_chars, settings.chunk_overlap)]
    return [
        {
            "chunk_id": f"{sha[:16]}-{index}", "sha256": sha, "rel": rel, "title": parsed.title, "top_folder": top,
            "ext": ext, "kind": kind, "chunk_index": index, "heading": heading, "page": page, "text": text,
            "search_text": " ".join(part for part in (parsed.title, heading, text) if part), **labels,
        }
        for text, heading, page, index in pieces
    ]


def _embedding_input(row: dict) -> str:
    """What the embedding model sees: where the text comes from, then the text."""
    header = f"{row['title']}\n{row['rel']}"
    if row["heading"]:
        header += f"\n{row['heading']}"
    return f"{header}\n\n{row['text']}"


def run_index(settings: Settings, subdir: str | None = None, limit: int | None = None, write_cards: bool = True) -> Report:
    started = time.perf_counter()
    store = Store(settings.data_dir)
    report = Report(scope=subdir or ".")

    # ------------------------------------------------------------ 1. walk + hash
    entries: list[Entry] = list(walk(settings, subdir))
    if limit:
        entries = entries[:limit]
    report.files_seen = len(entries)
    seen = set()
    with _progress() as progress:
        task = progress.add_task("Scanning files", total=len(entries))
        for entry in entries:
            seen.add(entry.rel)
            report.by_kind[entry.kind] += 1
            if entry.kind == "skip":
                report.skipped[entry.reason] += 1
                if entry.reason == "credential safety net":
                    report.credential_skips.append(entry.rel)
                store.upsert_file(entry.rel, entry.size, entry.mtime_ns, None, "skip", entry.reason)
            else:
                row = store.file_row(entry.rel)
                if row and row["sha256"] and row["size"] == entry.size and row["mtime_ns"] == entry.mtime_ns:
                    sha = row["sha256"]
                else:
                    sha = sha256_file(entry.path)
                    report.hashed += 1
                store.upsert_file(entry.rel, entry.size, entry.mtime_ns, sha, entry.kind, "")
            progress.advance(task)
    if not limit:  # files that disappeared from this scope
        prefix = subdir.strip("/") if subdir else None
        for rel in store.file_rels(prefix) - seen:
            store.delete_file(rel)
    store.commit()

    # ------------------------------------------------------------ 2. work out what each document needs
    in_scope = [e for e in entries if e.kind != "skip"]
    sha_of = {e.rel: store.file_row(e.rel)["sha256"] for e in in_scope}
    kind_of = {sha_of[e.rel]: e.kind for e in in_scope}
    twin_md_to_original: dict[str, str] = {}
    twin_shas: dict[str, str] = {}
    for e in in_scope:
        twin = markdown_twin(e.rel, settings.root)
        if twin:
            twin_shas[sha_of[e.rel]] = twin
            twin_md_to_original[twin] = e.rel

    todo: list[tuple[str, str]] = []  # (sha, primary_rel)
    for sha in sorted(set(sha_of.values())):
        paths = store.paths_for(sha)
        if len(paths) > 1:
            report.duplicate_groups += 1
            report.redundant_copies += len(paths) - 1
        primary = choose_primary(paths)
        doc = store.doc(sha)
        if sha in twin_shas:
            report.twins += 1
            if not doc or doc["status"] != "twin":
                store.replace_chunks([sha], [])
                store.upsert_doc(sha256=sha, primary_rel=primary, title=Path(primary).stem, ext=Path(primary).suffix.lower(),
                                 kind="content", status="twin", original_of=twin_shas[sha], chars=0, n_chunks=0,
                                 indexed_at=_now())
            continue
        if (doc and doc["status"] in ("indexed", "empty") and doc["primary_rel"] == primary
                and doc["parser_version"] == version_for(Path(primary).suffix) and not doc["needs_ocr"]):
            report.docs_unchanged += 1
            continue
        todo.append((sha, primary))
    store.commit()

    # ------------------------------------------------------------ 3. parse (card cache first), chunk, embed, store
    pending_rows: list[dict] = []
    pending_shas: list[str] = []

    def flush() -> None:
        if not pending_shas:
            return
        if pending_rows:
            vectors = embed_texts([_embedding_input(r) for r in pending_rows], settings.embed_model)
            for row, vector in zip(pending_rows, vectors):
                row["vector"] = vector.tolist()
        store.replace_chunks(list(pending_shas), list(pending_rows))
        report.chunks_written += len(pending_rows)
        store.commit()
        pending_rows.clear()
        pending_shas.clear()

    def finish(sha: str, primary: str, parsed: Parsed, from_cache: bool) -> None:
        kind = kind_of[sha]
        old = store.doc(sha)
        if old and old["card_rel"] and old["card_rel"] != _card_rel(primary):
            cards.remove_card(settings.root / old["card_rel"], settings.library_dir)
        if parsed.error:
            report.failed.append((primary, parsed.error))
            store.replace_chunks([sha], [])
            store.upsert_doc(sha256=sha, primary_rel=primary, title=parsed.title, ext=Path(primary).suffix.lower(), kind=kind,
                             status="failed", error=parsed.error, chars=0, n_chunks=0, indexed_at=_now())
            return
        meta = dict(parsed.meta)
        if primary in twin_md_to_original:
            meta["original"] = twin_md_to_original[primary]
        parsed.meta = meta
        rows = _chunk_rows(sha, primary, kind, parsed, settings)
        is_card_type = kind == "content" and not primary.lower().endswith((".md", ".markdown"))
        card_rel = _card_rel(primary) if is_card_type and write_cards else None
        if card_rel and not from_cache:
            copies = [p for p in store.paths_for(sha) if p != primary]
            cards.write_card(settings.root / card_rel, primary, sha, parsed, copies)
        if parsed.needs_ocr:
            report.needs_ocr.append(primary)
        if parsed.truncated:
            report.truncated.append(primary)
        store.upsert_doc(sha256=sha, primary_rel=primary, title=parsed.title, ext=Path(primary).suffix.lower(), kind=kind,
                         status="indexed" if rows else "empty", chars=len(parsed.text), n_chunks=len(rows), pages=parsed.pages,
                         needs_ocr=int(parsed.needs_ocr), truncated=int(parsed.truncated), meta_json=json.dumps(meta, default=str),
                         card_rel=card_rel, error=None, original_of=None, indexed_at=_now(),
                         parser_version=version_for(Path(primary).suffix))
        pending_shas.append(sha)
        pending_rows.extend(rows)
        if len(pending_rows) >= EMBED_GROUP:
            flush()

    to_parse: list[tuple[str, str]] = []
    with _progress() as progress:
        task = progress.add_task("Indexing documents", total=len(todo))
        for sha, primary in todo:
            if kind_of[sha] == "name_only":
                finish(sha, primary, Parsed("", Path(primary).stem), from_cache=False)
                progress.advance(task)
                continue
            body = cards.cached_body(settings.root / _card_rel(primary), sha) if write_cards else None
            if body is not None:
                post = cards.read_card(settings.root / _card_rel(primary))
                parsed = Parsed(body, str(post.metadata.get("title", Path(primary).stem)), pages=int(post.metadata.get("pages") or 0),
                                needs_ocr=bool(post.metadata.get("needs_ocr")), truncated=bool(post.metadata.get("truncated")))
                report.docs_from_card_cache += 1
                finish(sha, primary, parsed, from_cache=True)
                progress.advance(task)
            else:
                to_parse.append((sha, primary))

        by_path = {str(settings.root / primary): (sha, primary) for sha, primary in to_parse}
        with ProcessPoolExecutor(max_workers=settings.workers) as pool:
            futures = [pool.submit(parse_job, (path, settings.max_doc_chars)) for path in by_path]
            for future in as_completed(futures):
                path, parsed = future.result()
                sha, primary = by_path[path]
                report.docs_parsed += 1
                finish(sha, primary, parsed, from_cache=False)
                progress.advance(task)
        flush()

    # ------------------------------------------------------------ 4. remove documents with no files left
    if not limit:
        for doc in store.orphan_docs():
            store.replace_chunks([doc["sha256"]], [])
            if doc["card_rel"]:
                cards.remove_card(settings.root / doc["card_rel"], settings.library_dir)
            store.delete_doc(doc["sha256"])
            report.docs_removed += 1
    store.commit()

    with console.status("Building keyword index"):
        store.rebuild_fts()

    report.seconds = round(time.perf_counter() - started, 1)
    store.db.execute("INSERT INTO runs VALUES(?,?,?,?)", (_now(), _now(), report.scope, report.to_json()))
    store.commit()
    (settings.data_dir / "last-index-report.json").write_text(report.to_json())
    return report


def _card_rel(primary: str) -> str:
    return f"_jarvis/library/{primary}.md"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _progress() -> Progress:
    return Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(), TimeElapsedColumn(), console=console, transient=False)
