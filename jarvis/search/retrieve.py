"""Hybrid retrieval: vector (bge-m3) + keyword (BM25) merged with reciprocal-rank fusion.

Phase 1 uses this to check the index. Phase 2 adds labels, version ranking and filters.
"""

from __future__ import annotations

from dataclasses import dataclass

from lancedb.rerankers import RRFReranker

import re

from jarvis.config import Settings
from jarvis.versions import registry
from jarvis.index.embed import embed_texts
from jarvis.index.store import Store


@dataclass
class Hit:
    rel: str
    title: str
    heading: str
    page: int | None
    text: str
    score: float
    authority: str
    era: str
    status: str = ""            # canonical | superseded | near-copy | "" (not in a version family)
    superseded_by: str = ""
    sha256: str = ""
    last_reviewed: str = ""


def _hybrid(store: Store, text: str, vector, where: str | None, limit: int) -> list[dict]:
    query = store.chunks.search(query_type="hybrid").vector(vector.tolist()).text(text)
    if where:
        query = query.where(where, prefilter=True)
    return query.rerank(RRFReranker()).limit(limit).to_list()


def search(settings: Settings, query: str, k: int = 8, store: Store | None = None,
           extra_queries: list[str] | None = None, where: str | None = None) -> list[Hit]:
    """Hybrid search for the question plus any planned queries, fused by reciprocal rank."""
    store = store or Store(settings.data_dir)
    queries = [query, *[q for q in (extra_queries or []) if q.strip() and q.strip().lower() != query.strip().lower()]]
    vectors = embed_texts(queries, settings.embed_model)

    fused: dict[str, float] = {}
    rows_by_id: dict[str, dict] = {}
    per_query_top: list[list[str]] = []  # each planned search's best results, to make sure every side is represented
    for n, (text, vector) in enumerate(zip(queries, vectors)):
        weight = 1.0 if n == 0 else 0.8  # the user's own words count a little more
        rows = _hybrid(store, text, vector, where, k * 6)
        if n > 0:
            per_query_top.append([r["chunk_id"] for r in rows[:RESERVED_PER_QUERY * 3]])
        for row in rows:
            # keep LanceDB's own fused score (keyword + meaning): re-ranking by position alone would
            # shrink "top in both lists" vs "found in one list" to a single rank step
            fused[row["chunk_id"]] = fused.get(row["chunk_id"], 0.0) + weight * float(row.get("_relevance_score", 0.0))
            rows_by_id.setdefault(row["chunk_id"], row)

    versions = registry.load(settings)
    scored = []
    for chunk_id, base in fused.items():
        row = rows_by_id[chunk_id]
        entry = versions.get(row["rel"], {})
        status = entry.get("status", "")
        score = base * registry.BOOST.get(status, 1.0)
        if not status and ARCHIVE_RE.search(row["rel"]):
            score *= 0.95
        if row["authority"].endswith("canonical") or row["rel"].startswith(OFFICIAL_PREFIXES):
            score *= 1.03  # the company's curated source of truth (a nudge, not an override)
        scored.append((score, row, entry))
    scored.sort(key=lambda item: -item[0])

    hits, per_doc, per_family = [], {}, {}
    for score, row, entry in scored:
        # at most two chunks per document and three per version family, so one long file
        # (or one document's old versions) can't crowd out everything else
        family = entry.get("family")
        if per_doc.get(row["sha256"], 0) >= 2 or (family and per_family.get(family, 0) >= 3):
            continue
        per_doc[row["sha256"]] = per_doc.get(row["sha256"], 0) + 1
        if family:
            per_family[family] = per_family.get(family, 0) + 1
        hits.append(Hit(row["rel"], row["title"], row["heading"], row["page"], row["text"], score,
                        row["authority"], row["era"], entry.get("status", ""),
                        entry.get("superseded_by") or entry.get("copy_of") or "", row["sha256"], row.get("last_reviewed") or ""))
        if len(hits) == k:
            break
    hits = _ensure_each_query(hits, per_query_top, rows_by_id, versions)
    return _ensure_official(hits, scored, versions)


def _is_official(row: dict) -> bool:
    return row["authority"].endswith("canonical") or row["rel"].startswith(OFFICIAL_PREFIXES)


def _ensure_official(hits: list[Hit], scored: list, versions: dict) -> list[Hit]:
    """Ground every answer in at least one current source of truth when one is among the candidates."""
    def current_official(rel: str, authority: str, status: str) -> bool:
        entry = versions.get(rel, {})
        return (_is_official({"authority": authority, "rel": rel}) and status not in ("superseded", "near-copy")
                and not entry.get("based_on_superseded") and entry.get("status") != "derived-from-superseded")

    if not hits or any(current_official(h.rel, h.authority, h.status) for h in hits):
        return hits
    for score, row, entry in scored:
        if current_official(row["rel"], row["authority"], entry.get("status", "")):
            hits[-1] = Hit(row["rel"], row["title"], row["heading"], row["page"], row["text"], score, row["authority"], row["era"],
                           entry.get("status", ""), entry.get("superseded_by") or entry.get("copy_of") or "", row["sha256"],
                           row.get("last_reviewed") or "")
            break
    return hits


def _ensure_each_query(hits: list[Hit], per_query_top: list[list[str]], rows_by_id: dict, versions: dict) -> list[Hit]:
    """If a planned sub-search (one side of a comparison) has nothing in the results, swap its best
    current result in for the last place. Superseded and near-copy results never take a slot."""
    chosen = {(h.sha256, h.heading, h.text[:80]) for h in hits}
    protected = 0
    for top_ids in per_query_top:
        rows = [rows_by_id[c] for c in top_ids if c in rows_by_id]
        if any((r["sha256"], r["heading"], r["text"][:80]) in chosen for r in rows[:RESERVED_PER_QUERY]):
            continue
        best = next((r for r in rows if versions.get(r["rel"], {}).get("status") not in ("superseded", "near-copy")), None)
        if best is None or len(hits) <= protected:
            continue
        entry = versions.get(best["rel"], {})
        hits[len(hits) - 1 - protected] = Hit(best["rel"], best["title"], best["heading"], best["page"], best["text"], 0.0,
                                              best["authority"], best["era"], entry.get("status", ""),
                                              entry.get("superseded_by") or entry.get("copy_of") or "", best["sha256"],
                                              best.get("last_reviewed") or "")
        chosen.add((best["sha256"], best["heading"], best["text"][:80]))
        protected += 1
    return hits


RESERVED_PER_QUERY = 2
OFFICIAL_PREFIXES = ("silvatree-docs/company/", "silvatree-docs/knowledgebase/00_source_of_truth/silvatree/")
ARCHIVE_RE = re.compile(r"(^|/)(_?archive[^/]*|old|_superseded|_deprecated|deprecated)(/|$)", re.I)
