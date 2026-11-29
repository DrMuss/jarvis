"""The page's right-hand panel under the ring: what changed in the folder, and what needs your eye.

Read-only and local: the index database, a stat-only walk of the folder (no hashing, no parsing),
the versions proposal, and the last preflight/drill receipts.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from jarvis.config import Settings
from jarvis.index.store import Store

CHANGES = 8


def recent_changes(settings: Settings, store: Store, limit: int = CHANGES) -> list[dict]:
    """The most recently modified documents Jarvis knows: one row per document (its main path) and
    one per version family (the newest change stands for the family, with a count of the others)."""
    from jarvis.summaries import summary_for
    from jarvis.versions import registry

    versions = registry.load(settings)
    rows = store.db.execute(
        "SELECT f.rel, f.mtime_ns, d.sha256, d.title FROM files f JOIN docs d ON d.sha256 = f.sha256 AND d.primary_rel = f.rel "
        "WHERE f.kind != 'skip' AND d.status != 'twin' ORDER BY f.mtime_ns DESC LIMIT ?", (limit * 6,)).fetchall()
    out: list[dict] = []
    by_family: dict[str, dict] = {}
    for r in rows:
        family = versions.get(r["rel"], {}).get("family")
        if family and family in by_family:
            by_family[family]["others"] += 1
            continue
        if len(out) == limit:
            continue
        item = {"rel": r["rel"], "title": r["title"] or r["rel"].rsplit("/", 1)[-1], "sha": r["sha256"],
                "modified": r["mtime_ns"] / 1e9, "about": summary_for(settings, store, r["sha256"]), "others": 0}
        out.append(item)
        if family:
            by_family[family] = item
    return out


def unindexed(settings: Settings, store: Store) -> dict:
    """Files added, changed or removed on disk since the last index (a stat-only walk: fast)."""
    from jarvis.ingest.walker import walk

    known = {r["rel"]: (r["size"], r["mtime_ns"], r["kind"]) for r in store.db.execute("SELECT rel, size, mtime_ns, kind FROM files")}
    added = changed = 0
    seen = set()
    for entry in walk(settings):
        seen.add(entry.rel)
        if entry.kind == "skip":
            continue
        before = known.get(entry.rel)
        if before is None:
            added += 1
        elif (before[0], before[1]) != (entry.size, entry.mtime_ns):
            changed += 1
    removed = sum(1 for rel, (_, _, kind) in known.items() if rel not in seen and kind != "skip")
    return {"added": added, "changed": changed, "removed": removed}


def versions_to_review(settings: Settings) -> int:
    import yaml

    path = settings.jarvis_dir / "versions" / "proposal.yaml"
    if not path.exists():
        return 0
    data = yaml.safe_load(path.read_text()) or {}
    return sum(1 for fam in data.get("families", []) if str(fam.get("action", "review")).strip() == "review")


def _last(settings: Settings, name: str) -> dict | None:
    path = settings.data_dir / name
    try:
        return json.loads(path.read_text()) if path.exists() else None
    except ValueError:
        return None


def needs_your_eye(settings: Settings, store: Store) -> dict:
    from jarvis.summaries import pending

    run = store.db.execute("SELECT finished_at FROM runs ORDER BY finished_at DESC LIMIT 1").fetchone()
    indexed_at = None
    if run:
        indexed_at = datetime.strptime(run["finished_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    preflight, drill = _last(settings, "last-preflight.json"), _last(settings, "last-drill.json")
    return {
        "indexed_at": indexed_at,
        "unindexed": unindexed(settings, store),
        "versions_to_review": versions_to_review(settings),
        "without_summary": len(pending(settings, store)),
        "preflight_failures": preflight["counts"].get("FAIL", 0) if preflight else None,
        "drill_passed": drill["passed"] if drill else None,
    }


class Overview:
    """Cached for a minute: the walk and the card reads take a moment on a large folder."""

    TTL_S = 60

    def __init__(self, settings: Settings, store: Store):
        self.settings, self.store = settings, store
        self._at, self._value = 0.0, None

    def get(self, fresh: bool = False) -> dict:
        if fresh or self._value is None or time.time() - self._at > self.TTL_S:
            self._value = {"changes": recent_changes(self.settings, self.store),
                           "eye": needs_your_eye(self.settings, self.store), "at": time.time()}
            self._at = time.time()
        return self._value
