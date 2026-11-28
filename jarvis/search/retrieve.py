"""Hybrid retrieval: vector (bge-m3) + keyword (BM25) merged with reciprocal-rank fusion.

Phase 1 uses this to check the index. Phase 2 adds labels, version ranking and filters.
"""

from __future__ import annotations

from dataclasses import dataclass

from lancedb.rerankers import RRFReranker

from jarvis.config import Settings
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


def search(settings: Settings, query: str, k: int = 8, store: Store | None = None) -> list[Hit]:
    store = store or Store(settings.data_dir)
    vector = embed_query(query, settings.embed_model)
    rows = (
        store.chunks.search(query_type="hybrid")
        .vector(vector.tolist())
        .text(query)
        .rerank(RRFReranker())
        .limit(k * 3)
        .to_list()
    )
    hits, per_doc = [], {}
    for row in rows:  # at most two chunks per document, so one long file can't crowd out the rest
        if per_doc.get(row["sha256"], 0) >= 2:
            continue
        per_doc[row["sha256"]] = per_doc.get(row["sha256"], 0) + 1
        hits.append(Hit(row["rel"], row["title"], row["heading"], row["page"], row["text"],
                        float(row.get("_relevance_score", 0.0)), row["authority"], row["era"]))
        if len(hits) == k:
            break
    return hits
