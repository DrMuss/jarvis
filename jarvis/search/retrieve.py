"""Hybrid retrieval: vector (bge-m3) + keyword (BM25) merged with reciprocal-rank fusion.

Phase 1 uses this to check the index. Phase 2 adds labels, version ranking and filters.
"""

from __future__ import annotations

from dataclasses import dataclass

from lancedb.rerankers import RRFReranker

import re

from jarvis.config import Settings
from jarvis.versions import registry
from jarvis.index.embed import embed_query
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


def search(settings: Settings, query: str, k: int = 8, store: Store | None = None) -> list[Hit]:
    store = store or Store(settings.data_dir)
    vector = embed_query(query, settings.embed_model)
    rows = (
        store.chunks.search(query_type="hybrid")
        .vector(vector.tolist())
        .text(query)
        .rerank(RRFReranker())
        .limit(k * 6)
        .to_list()
    )
    versions = registry.load(settings)
    scored = []
    for row in rows:
        entry = versions.get(row["rel"], {})
        status = entry.get("status", "")
        score = float(row.get("_relevance_score", 0.0)) * registry.BOOST.get(status, 1.0)
        if not status and ARCHIVE_RE.search(row["rel"]):
            score *= 0.8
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
                        entry.get("superseded_by") or entry.get("copy_of") or "", row["sha256"]))
        if len(hits) == k:
            break
    return hits


ARCHIVE_RE = re.compile(r"(^|/)(_?archive[^/]*|old|_superseded|_deprecated|deprecated)(/|$)", re.I)
