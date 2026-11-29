"""Storage: SQLite for file/document state, LanceDB for chunks (vectors + full-text index).

Both live in the machine-local data dir, never inside the searched folder.

files : one row per file path          (path → content hash, so copies and moves are cheap)
docs  : one row per unique content     (sha256 → title, metadata, primary path, status)
chunks: LanceDB table                  (doc sha256, text, vector, labels for retrieval)
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import lancedb
import pyarrow as pa

DIM = 1024
CHUNK_TABLE = "chunks"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS files (
    rel TEXT PRIMARY KEY,
    size INTEGER, mtime_ns INTEGER,
    sha256 TEXT,
    kind TEXT,           -- content | name_only | skip
    reason TEXT          -- why skipped
);
CREATE INDEX IF NOT EXISTS files_sha ON files(sha256);
CREATE TABLE IF NOT EXISTS docs (
    sha256 TEXT PRIMARY KEY,
    primary_rel TEXT,
    title TEXT,
    ext TEXT,
    kind TEXT,           -- content | name_only
    status TEXT,         -- indexed | failed | twin (original of a Markdown twin) | empty
    original_of TEXT,    -- for a _source blob: the Markdown twin that is indexed instead
    chars INTEGER, n_chunks INTEGER, pages INTEGER,
    needs_ocr INTEGER, truncated INTEGER,
    meta_json TEXT,      -- frontmatter of a Markdown source
    card_rel TEXT,       -- library card path relative to root
    error TEXT,
    indexed_at TEXT,
    parser_version TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    started_at TEXT, finished_at TEXT, scope TEXT, report_json TEXT
);
"""


def chunk_schema() -> pa.Schema:
    return pa.schema([
        pa.field("chunk_id", pa.string()),
        pa.field("sha256", pa.string()),
        pa.field("rel", pa.string()),
        pa.field("title", pa.string()),
        pa.field("top_folder", pa.string()),
        pa.field("ext", pa.string()),
        pa.field("kind", pa.string()),
        pa.field("chunk_index", pa.int32()),
        pa.field("heading", pa.string()),
        pa.field("page", pa.int32()),
        pa.field("text", pa.string()),
        pa.field("search_text", pa.string()),   # title + heading + text: what the keyword index sees
        pa.field("authority", pa.string()),
        pa.field("era", pa.string()),
        pa.field("applies_to", pa.string()),
        pa.field("last_reviewed", pa.string()),
        pa.field("vector", pa.list_(pa.float32(), DIM)),
    ])


class Store:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        # check_same_thread=False: the voice loop answers on a worker thread (reads only; indexing writes on one thread)
        self.db = sqlite3.connect(data_dir / "state.sqlite", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA_SQL)
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(docs)")}
        if "parser_version" not in columns:  # migration for indexes built before it existed
            self.db.execute("ALTER TABLE docs ADD COLUMN parser_version TEXT")
        self.lance = lancedb.connect(str(data_dir / "lancedb"))
        try:
            self.chunks = self.lance.open_table(CHUNK_TABLE)
        except (ValueError, FileNotFoundError):
            self.chunks = self.lance.create_table(CHUNK_TABLE, schema=chunk_schema())
        if "search_text" not in self.chunks.schema.names:  # migration: headings were invisible to keyword search
            self.chunks.add_columns({"search_text": "concat_ws(' ', title, heading, text)"})
            self.rebuild_fts()

    # ---------------------------------------------------------------- files
    def file_row(self, rel: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM files WHERE rel = ?", (rel,)).fetchone()

    def upsert_file(self, rel: str, size: int, mtime_ns: int, sha256: str | None, kind: str, reason: str) -> None:
        self.db.execute(
            "INSERT INTO files(rel,size,mtime_ns,sha256,kind,reason) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(rel) DO UPDATE SET size=excluded.size, mtime_ns=excluded.mtime_ns, "
            "sha256=excluded.sha256, kind=excluded.kind, reason=excluded.reason",
            (rel, size, mtime_ns, sha256, kind, reason),
        )

    def file_rels(self, prefix: str | None = None) -> set[str]:
        if prefix:
            rows = self.db.execute("SELECT rel FROM files WHERE rel = ? OR rel LIKE ?", (prefix, prefix.rstrip("/") + "/%"))
        else:
            rows = self.db.execute("SELECT rel FROM files")
        return {r["rel"] for r in rows}

    def delete_file(self, rel: str) -> None:
        self.db.execute("DELETE FROM files WHERE rel = ?", (rel,))

    def paths_for(self, sha256: str) -> list[str]:
        return [r["rel"] for r in self.db.execute("SELECT rel FROM files WHERE sha256 = ? ORDER BY rel", (sha256,))]

    # ---------------------------------------------------------------- docs
    def doc(self, sha256: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM docs WHERE sha256 = ?", (sha256,)).fetchone()

    def upsert_doc(self, **fields) -> None:
        fields.setdefault("meta_json", json.dumps({}))
        cols = ",".join(fields)
        marks = ",".join("?" for _ in fields)
        updates = ",".join(f"{c}=excluded.{c}" for c in fields if c != "sha256")
        self.db.execute(f"INSERT INTO docs({cols}) VALUES({marks}) ON CONFLICT(sha256) DO UPDATE SET {updates}", tuple(fields.values()))

    def orphan_docs(self) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM docs WHERE sha256 NOT IN (SELECT sha256 FROM files WHERE sha256 IS NOT NULL)"))

    def delete_doc(self, sha256: str) -> None:
        self.db.execute("DELETE FROM docs WHERE sha256 = ?", (sha256,))

    # ---------------------------------------------------------------- chunks
    def replace_chunks(self, sha256s: list[str], rows: list[dict]) -> None:
        if sha256s:
            for start in range(0, len(sha256s), 200):
                batch = sha256s[start:start + 200]
                quoted = ",".join(f"'{s}'" for s in batch)  # sha256 hex: safe to inline
                self.chunks.delete(f"sha256 IN ({quoted})")
        if rows:
            self.chunks.add(pa.Table.from_pylist(rows, schema=chunk_schema()))

    def rebuild_fts(self) -> None:
        from lancedb.index import FTS

        if self.chunks.count_rows() > 0:
            self.chunks.create_index("search_text", config=FTS(with_position=True), replace=True)

    def commit(self) -> None:
        self.db.commit()

    def stats(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "files": q("SELECT COUNT(*) FROM files"),
            "files_skipped": q("SELECT COUNT(*) FROM files WHERE kind='skip'"),
            "documents": q("SELECT COUNT(*) FROM docs"),
            "documents_failed": q("SELECT COUNT(*) FROM docs WHERE status='failed'"),
            "needs_ocr": q("SELECT COUNT(*) FROM docs WHERE needs_ocr=1"),
            "twins": q("SELECT COUNT(*) FROM docs WHERE status='twin'"),
            "chunks": self.chunks.count_rows(),
        }
