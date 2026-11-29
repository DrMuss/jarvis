"""The galaxy: one star per document, linked to its nearest neighbours in meaning and to its versions.

Built from the index (no re-reading of files): document vector = mean of its chunk vectors.
Written to the machine-local data dir as galaxy.json; rebuilt when the index or registry changes.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from jarvis.config import Settings
from jarvis.index.store import Store
from jarvis.versions import registry

NEIGHBOURS = 3            # links per star to its nearest documents …
MIN_SIMILARITY = 0.80     # … if at least this close in meaning
EXCERPT_CHARS = 700       # the PDF's excerpt size


def _clean_excerpt(text: str) -> str:
    import re

    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)          # provenance comments, page markers
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def galaxy_path(settings: Settings) -> Path:
    return settings.data_dir / "galaxy.json"


def is_stale(settings: Settings) -> bool:
    path = galaxy_path(settings)
    if not path.exists():
        return True
    built = path.stat().st_mtime
    sources = [settings.data_dir / "state.sqlite", registry.registry_path(settings)]
    return any(p.exists() and p.stat().st_mtime > built for p in sources)


def build(settings: Settings, store: Store | None = None) -> dict:
    from jarvis.answer import redact

    store = store or Store(settings.data_dir)
    versions = registry.load(settings)
    started = time.perf_counter()

    table = store.chunks.to_arrow().select(["sha256", "chunk_index", "text", "vector", "kind"]).to_pylist()
    sums: dict[str, np.ndarray] = {}
    opening: dict[str, dict[int, str]] = defaultdict(dict)   # the first few passages of each document
    for row in table:
        if row["kind"] != "content":
            continue
        vec = np.asarray(row["vector"], dtype=np.float32)
        sums[row["sha256"]] = sums.get(row["sha256"], 0) + vec
        if row["chunk_index"] < 4:
            opening[row["sha256"]][row["chunk_index"]] = row["text"]

    copies = defaultdict(list)
    for r in store.db.execute("SELECT rel, sha256 FROM files WHERE sha256 IS NOT NULL AND kind = 'content'"):
        copies[r["sha256"]].append(r["rel"])

    nodes, shas, vectors = [], [], []
    for doc in store.db.execute("SELECT sha256, primary_rel, title, ext, n_chunks FROM docs "
                                "WHERE kind = 'content' AND status = 'indexed' ORDER BY primary_rel"):
        sha = doc["sha256"]
        if sha not in sums:
            continue
        rel = doc["primary_rel"]
        entry = versions.get(rel, {})
        top = rel.split("/", 1)[0] if "/" in rel else "(top level)"
        group = "/".join(rel.split("/")[:2]) if top == "silvatree-docs" and rel.count("/") > 1 else top
        nodes.append({
            "id": len(nodes),
            "sha": sha,
            "rel": rel,
            "title": doc["title"] or Path(rel).stem,
            "group": group,
            "ext": doc["ext"],
            "status": entry.get("status", ""),
            "family": entry.get("family", ""),
            "superseded_by": entry.get("superseded_by") or entry.get("copy_of") or "",
            "copies": [c for c in copies[sha] if c != rel],
            "size": int(doc["n_chunks"] or 1),
            "excerpt": redact(_clean_excerpt("\n\n".join(opening[sha][i] for i in sorted(opening[sha]))))[:EXCERPT_CHARS],
        })
        vec = sums[sha]
        vectors.append(vec / max(float(np.linalg.norm(vec)), 1e-9))
        shas.append(sha)

    links, seen = [], set()
    if vectors:
        matrix = np.stack(vectors)
        sims = matrix @ matrix.T
        np.fill_diagonal(sims, -1)
        for i in range(len(nodes)):
            for j in np.argsort(-sims[i])[:NEIGHBOURS]:
                if sims[i, j] < MIN_SIMILARITY:
                    break
                key = (min(i, int(j)), max(i, int(j)))
                if key not in seen:
                    seen.add(key)
                    links.append({"source": key[0], "target": key[1], "kind": "related", "strength": round(float(sims[i, j]), 3)})
    by_family = defaultdict(list)
    for node in nodes:
        if node["family"]:
            by_family[node["family"]].append(node["id"])
    for members in by_family.values():
        canonical = next((m for m in members if nodes[m]["status"] == "canonical"), members[0])
        for m in members:
            key = (min(canonical, m), max(canonical, m))
            if m != canonical and key not in seen:
                seen.add(key)
                links.append({"source": key[0], "target": key[1], "kind": "version", "strength": 1.0})

    data = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "root": str(settings.root),
        "nodes": nodes,
        "links": links,
        "groups": sorted({n["group"] for n in nodes}),
        "seconds": round(time.perf_counter() - started, 2),
    }
    galaxy_path(settings).write_text(json.dumps(data))
    return data


def load(settings: Settings) -> dict:
    if is_stale(settings):
        return build(settings)
    return json.loads(galaxy_path(settings).read_text())
