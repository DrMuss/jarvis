"""`jarvis versions scan`: find documents that are versions of each other and propose a canonical one.

Read-only. Writes <root>/_jarvis/versions/proposal.yaml (editable) and proposal.md (readable).

1. Load every text document, its average chunk vector and a word-shingle fingerprint.
2. Candidate pairs: same normalised name, or very close in meaning (vector neighbours).
3. Keep a pair only if the contents agree (shingle overlap / vector similarity) and neither the
   variant guard (UK vs Canada, Network Edition…) nor the organisation guard (BBX vs Silvatree) objects.
4. Union pairs into families. Inside a family, near-identical members form one "version";
   versions are ordered by explicit version number, then date, then name markers.
5. Canonical = best member of the newest version; everything else is superseded or a near-copy.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from jarvis.config import Settings
from jarvis.index.store import Store
from jarvis.ingest import cards
from jarvis.ingest.walker import markdown_twin
from jarvis.versions.signals import Signals, read_signals

SAME_VERSION_JACCARD = 0.80   # members this similar are the same version (format pair / trivial copy)
NAME_PAIR_JACCARD = 0.15      # same name: content must still overlap this much…
NAME_PAIR_COSINE = 0.80       # …or be this close in meaning
CONTENT_PAIR_JACCARD = 0.45   # different names: must overlap heavily…
CONTENT_PAIR_COSINE = 0.93    # …and be very close in meaning
MIN_CHARS = 300


@dataclass
class Doc:
    sha: str
    rel: str
    title: str
    ext: str
    meta: dict
    chars: int
    copies: list[str]
    signals: Signals
    shingles: frozenset[int] = frozenset()
    vector: np.ndarray | None = None


@dataclass
class Member:
    rel: str
    role: str                 # canonical | superseded | near-copy
    version_group: int        # 1 = newest
    version: str | None
    date: str | None
    date_source: str
    markers: list[str]
    copies: list[str]
    superseded_by: str | None = None


@dataclass
class Family:
    id: str
    subject: str
    kind: str                 # version-chain | near-copies
    canonical: str
    confidence: str           # high | medium | low
    reasons: list[str]
    members: list[Member]
    action: str               # accept | review   (you edit: accept | override:<path> | skip)
    variants: list[str] = field(default_factory=list)
    corrections_log: str | None = None
    change_notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- loading


def _shingles(text: str, k: int = 5) -> frozenset[int]:
    words = re.findall(r"[a-z0-9£$%]+", text.lower())[:60000]
    return frozenset(int(hashlib.blake2b(" ".join(words[i:i + k]).encode(), digest_size=8).hexdigest(), 16)
                     for i in range(max(0, len(words) - k + 1)))


def _jaccard(a: frozenset[int], b: frozenset[int]) -> float:
    if not a or not b:
        return 0.0
    small, large = (a, b) if len(a) < len(b) else (b, a)
    inter = sum(1 for x in small if x in large)
    return inter / (len(a) + len(b) - inter)


def _doc_text(settings: Settings, rel: str, card_rel: str | None) -> str:
    if card_rel:
        post = cards.read_card(settings.root / card_rel)
        return post.content if post else ""
    path = settings.root / rel
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def load_docs(settings: Settings, store: Store) -> list[Doc]:
    db: sqlite3.Connection = store.db
    mtimes = {r["rel"]: r["mtime_ns"] for r in db.execute("SELECT rel, mtime_ns FROM files")}
    copies = defaultdict(list)
    for r in db.execute("SELECT rel, sha256 FROM files WHERE sha256 IS NOT NULL"):
        copies[r["sha256"]].append(r["rel"])

    table = store.chunks.to_arrow().select(["sha256", "vector"])
    shas = table.column("sha256").to_pylist()
    vectors = np.asarray(table.column("vector").to_pylist(), dtype=np.float32)
    sums: dict[str, np.ndarray] = {}
    for sha, vec in zip(shas, vectors):
        sums[sha] = sums.get(sha, 0) + vec

    docs = []
    rows = db.execute("SELECT * FROM docs WHERE kind='content' AND status IN ('indexed') AND chars >= ?", (MIN_CHARS,))
    for row in rows:
        meta = json.loads(row["meta_json"] or "{}")
        sig = read_signals(settings.root, row["primary_rel"], row["title"] or "", meta, mtimes.get(row["primary_rel"]))
        vec = sums.get(row["sha256"])
        if vec is not None:
            vec = vec / max(np.linalg.norm(vec), 1e-9)
        text = _doc_text(settings, row["primary_rel"], row["card_rel"])
        docs.append(Doc(row["sha256"], row["primary_rel"], row["title"] or "", row["ext"], meta, row["chars"],
                        sorted(p for p in copies[row["sha256"]] if p != row["primary_rel"]), sig, _shingles(text), vec))
    return docs


# --------------------------------------------------------------------------- pairing


def _guard(a: Doc, b: Doc) -> str | None:
    """Reason two documents must not be treated as versions of each other, or None."""
    sa, sb = a.signals, b.signals
    if sa.generic_name or sb.generic_name:
        return "generic name"
    if sa.is_record or sb.is_record:
        return "records series"
    if sa.identifiers and sb.identifiers and sa.identifiers != sb.identifiers and not (sa.version or sb.version) \
            and any(len(x) == 3 and x.isalpha() for x in sa.identifiers | sb.identifiers):
        return "records series"  # e.g. "Board report March" vs "Board report April"
    stem_a, stem_b = Path(a.rel).stem, Path(b.rel).stem
    if stem_a != stem_b and re.sub(r"\d+", "#", stem_a) == re.sub(r"\d+", "#", stem_b) and not (sa.version or sb.version):
        return "records series"  # names differ only in their numbers
    if a.signals.org != b.signals.org:
        return "different organisation"
    if a.signals.variants != b.signals.variants:
        return "variant"
    return None


def find_pairs(docs: list[Doc]) -> tuple[list[tuple[int, int, float, float]], list[tuple[int, int]]]:
    by_key = defaultdict(list)
    for i, d in enumerate(docs):
        if d.signals.name_key:
            by_key[d.signals.name_key].append(i)

    vec_idx = [i for i, d in enumerate(docs) if d.vector is not None]
    matrix = np.stack([docs[i].vector for i in vec_idx])
    sims = matrix @ matrix.T
    pos = {i: n for n, i in enumerate(vec_idx)}

    def cosine(i: int, j: int) -> float:
        return float(sims[pos[i], pos[j]]) if i in pos and j in pos else 0.0

    candidates: set[tuple[int, int]] = set()
    for members in by_key.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                candidates.add((members[x], members[y]))
    for n, i in enumerate(vec_idx):
        for m in np.argsort(-sims[n])[1:8]:
            if sims[n, m] >= CONTENT_PAIR_COSINE:
                j = vec_idx[m]
                candidates.add((min(i, j), max(i, j)))

    pairs, variants = [], []
    for i, j in candidates:
        a, b = docs[i], docs[j]
        cos, jac = cosine(i, j), _jaccard(a.shingles, b.shingles)
        same_name = a.signals.name_key and a.signals.name_key == b.signals.name_key
        related = (same_name and (jac >= NAME_PAIR_JACCARD or cos >= NAME_PAIR_COSINE)) or \
                  (jac >= CONTENT_PAIR_JACCARD and cos >= CONTENT_PAIR_COSINE)
        if not related:
            continue
        guard = _guard(a, b)
        if guard == "variant":
            variants.append((i, j))
        elif guard is None:
            pairs.append((i, j, jac, cos))
    return pairs, variants


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


# --------------------------------------------------------------------------- ordering


FORMAT_RANK = {".md": 0, ".docx": 1, ".doc": 2, ".pptx": 2, ".xlsx": 2, ".pdf": 3}


def _member_rank(d: Doc) -> tuple:
    """Within one version: which file is the one to keep."""
    s = d.signals
    return (
        0 if (s.canonical_authority and d.rel.startswith("silvatree-docs/")) else 1,
        0 if s.repo_source_of_truth else 1,
        1 if s.archived else 0,
        -s.marker,
        FORMAT_RANK.get(d.ext, 4),
        -(len(d.copies)),
        d.rel,
    )


def _group_key(group: list[Doc]) -> tuple:
    """Across versions: newest first. Explicit version beats date; date beats markers."""
    versions = [d.signals.version for d in group if d.signals.version]
    real_dates = [d.signals.date for d in group if d.signals.date and d.signals.date_source != "file-mtime"]
    any_dates = [d.signals.date for d in group if d.signals.date]
    return (
        any(d.signals.canonical_authority for d in group),
        any(d.signals.repo_source_of_truth for d in group),
        max(versions) if versions else (),
        max(real_dates) if real_dates else "",
        max(d.signals.marker for d in group),
        max(any_dates) if any_dates else "",
    )


def _history_key(group: list[Doc]) -> tuple:
    versions = [d.signals.version for d in group if d.signals.version]
    real_dates = [d.signals.date for d in group if d.signals.date and d.signals.date_source != "file-mtime"]
    return (max(versions) if versions else (), max(real_dates) if real_dates else "", max(d.signals.marker for d in group))


def _confidence(groups: list[list[Doc]]) -> tuple[str, list[str]]:
    top, rest = groups[0], [d for g in groups[1:] for d in g]
    if not rest:
        return "high", ["members are near-identical; one copy kept as canonical"]
    reasons = []
    if any(d.signals.repo_source_of_truth for d in top) and not any(d.signals.canonical_authority for d in top):
        reasons.append("silvatree-docs Markdown (the repo's rule: Markdown is the source of truth)")
        return "medium", reasons
    top_versions = [d.signals.version for d in top if d.signals.version]
    rest_versions = [d.signals.version for d in rest if d.signals.version]
    if any(d.signals.canonical_authority and d.rel.startswith("silvatree-docs/") for d in top):
        reasons.append("marked canonical in silvatree-docs frontmatter (authority, precedence 1)")
        if not rest_versions or (top_versions and max(top_versions) >= max(rest_versions)):
            return "high", reasons
        return "medium", reasons + ["but another member has a higher version number"]
    if top_versions and rest_versions and max(top_versions) > max(rest_versions):
        reasons.append(f"highest version number (v{'.'.join(map(str, max(top_versions)))})")
        return "high", reasons
    top_dates = [d.signals.date for d in top if d.signals.date_source in ("filename", "frontmatter")]
    rest_dates = [d.signals.date for d in rest if d.signals.date_source in ("filename", "frontmatter")]
    if top_dates and (not rest_dates or max(top_dates) > max(rest_dates)):
        reasons.append(f"newest date in the name or metadata ({max(top_dates)})")
        return "medium", reasons
    if max(d.signals.marker for d in top) > max(d.signals.marker for d in rest):
        reasons.append("name markers (" + ", ".join(sorted({m for d in top for m in d.signals.markers})) + ")")
        return "medium", reasons
    top_doc_dates = [d.signals.date for d in top if d.signals.date_source == "docx-properties"]
    if top_doc_dates:
        reasons.append(f"newest saved date in the document properties ({max(top_doc_dates)})")
        return "medium", reasons
    reasons.append("only file modification dates to go on")
    return "low", reasons


def build_families(docs: list[Doc], settings: Settings) -> list[Family]:
    pairs, variant_pairs = find_pairs(docs)
    uf = _UnionFind(len(docs))
    for i, j, _, _ in pairs:
        uf.union(i, j)
    clusters = defaultdict(list)
    for i in range(len(docs)):
        clusters[uf.find(i)].append(i)

    variant_of = defaultdict(set)
    for i, j in variant_pairs:
        variant_of[uf.find(i)].add(docs[j].rel)
        variant_of[uf.find(j)].add(docs[i].rel)

    families: list[Family] = []
    for root_index, idxs in clusters.items():
        if len(idxs) < 2:
            continue
        members = [docs[i] for i in idxs]
        # near-identical members form one version
        inner = _UnionFind(len(members))
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                if _jaccard(members[x].shingles, members[y].shingles) >= SAME_VERSION_JACCARD:
                    inner.union(x, y)
        groups_map = defaultdict(list)
        for x, d in enumerate(members):
            groups_map[inner.find(x)].append(d)
        # The newest group is chosen with authority markers; the older ones are ordered by
        # version and date only (an old "canonical" copy must not rank above a newer draft).
        groups = sorted(groups_map.values(), key=_group_key, reverse=True)
        groups = [groups[0], *sorted(groups[1:], key=_history_key, reverse=True)]
        groups = [sorted(g, key=_member_rank) for g in groups]
        canonical = groups[0][0]
        confidence, reasons = _confidence(groups)

        source_doc = str(canonical.meta.get("source_doc") or "")
        out_members = []
        for g_number, group in enumerate(groups, start=1):
            for d in group:
                lower_version = bool(d.signals.version and canonical.signals.version and d.signals.version < canonical.signals.version)
                is_original = d is not canonical and (
                    markdown_twin(d.rel, settings.root) == canonical.rel
                    or (source_doc and d.rel.endswith(source_doc) and "/_source/" in d.rel))
                role = ("canonical" if d is canonical else "original" if is_original
                        else "near-copy" if g_number == 1 and not lower_version else "superseded")
                s = d.signals
                out_members.append(Member(
                    rel=d.rel, role=role, version_group=g_number,
                    version=".".join(map(str, s.version)) if s.version else None,
                    date=s.date, date_source=s.date_source, markers=s.markers, copies=d.copies,
                    superseded_by=None if d is canonical else canonical.rel,
                ))
        kind = "version-chain" if len(groups) > 1 else "near-copies"
        fam_id = hashlib.sha1("|".join(sorted(d.sha for d in members)).encode()).hexdigest()[:10]
        families.append(Family(
            id=fam_id, subject=str(canonical.meta.get("title") or Path(canonical.rel).stem.replace("_", " ").replace("-", " ").strip()), kind=kind, canonical=canonical.rel,
            confidence=confidence, reasons=reasons, members=out_members,
            action="accept" if confidence == "high" else "review",
            variants=sorted(variant_of.get(root_index, set()) - {d.rel for d in members})[:8],
            corrections_log=_find_corrections_log(canonical, docs),
        ))

    order = {"high": 0, "medium": 1, "low": 2}
    families.sort(key=lambda f: (0 if _is_key_document(f) else 1, f.kind != "version-chain", order[f.confidence], f.subject.lower()))
    return families


def _find_corrections_log(canonical: Doc, docs: list[Doc]) -> str | None:
    folder = canonical.rel.rsplit("/", 1)[0]
    for d in docs:
        name = Path(d.rel).stem.lower().replace("_", " ")
        if d.rel.startswith(folder + "/") and re.search(r"correction|changelog|change log", name) and d.rel != canonical.rel:
            return d.rel
    meta_source = str(canonical.meta.get("source_doc") or "")
    if meta_source:
        for d in docs:
            if d.rel.endswith(Path(meta_source).parent.as_posix() + "/" + Path(meta_source).stem.split("_Smooth")[0] + "_Corrections_Log.docx"):
                return d.rel
    return None


KEY_WORDS = ("terms", "t&c", "tcs", "fee", "agreement", "policy", "rules", "contract", "guarantee", "memorandum", "schedule", "legal")


def _is_key_document(f: Family) -> bool:
    text = (f.subject + " " + f.canonical).lower()
    return any(w in text for w in KEY_WORDS)


# --------------------------------------------------------------------------- output


def summarise_copies(store: Store) -> list[dict]:
    """Exact copies grouped by folder pair, e.g. a whole tree copied somewhere else."""
    pairs = defaultdict(int)
    for row in store.db.execute("SELECT sha256, GROUP_CONCAT(rel, '\u0001') AS rels FROM files WHERE sha256 IS NOT NULL AND kind='content' GROUP BY sha256 HAVING COUNT(*) > 1"):
        rels = sorted(row["rels"].split("\u0001"))
        base = rels[0].rsplit("/", 1)[0] if "/" in rels[0] else "."
        for other in rels[1:]:
            pairs[(base, other.rsplit("/", 1)[0] if "/" in other else ".")] += 1
    top = sorted(pairs.items(), key=lambda kv: -kv[1])[:25]
    return [{"folder": a, "copied_in": b, "identical_files": n} for (a, b), n in top]


def write_proposal(settings: Settings, families: list[Family], copies: list[dict]) -> tuple[Path, Path]:
    out_dir = settings.jarvis_dir / "versions"
    out_dir.mkdir(parents=True, exist_ok=True)
    previous = out_dir / "proposal.yaml"
    if previous.exists():  # keep decisions already made: a rescan must never undo a review
        kept = {f["id"]: f.get("action") for f in (yaml.safe_load(previous.read_text()) or {}).get("families", [])}
        for f in families:
            if kept.get(f.id) and kept[f.id] != "review":
                f.action = kept[f.id]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {
        "generated_at": stamp,
        "how_to_use": "Edit each family's 'action': accept | override:<path of the file that should be canonical> | skip. "
                      "Then run: uv run jarvis versions accept",
        "families": [_family_dict(f) for f in families],
        "exact_copy_folders": copies,
    }
    yaml_path = out_dir / "proposal.yaml"
    yaml_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=140))
    md_path = out_dir / "proposal.md"
    md_path.write_text(_markdown(families, copies, stamp))
    return yaml_path, md_path


def _family_dict(f: Family) -> dict:
    d = asdict(f)
    d["members"] = [{k: v for k, v in asdict(m).items() if v not in (None, [], "")} for m in f.members]
    return {k: v for k, v in d.items() if v not in (None, [], "")}


def _markdown(families: list[Family], copies: list[dict], stamp: str) -> str:
    chains = [f for f in families if f.kind == "version-chain"]
    near = [f for f in families if f.kind == "near-copies"]
    counts = {c: sum(1 for f in families if f.confidence == c) for c in ("high", "medium", "low")}
    lines = [
        "# Version proposal",
        "",
        f"Generated {stamp} by `jarvis versions scan`. **Nothing has been moved or changed.**",
        "",
        f"- **{len(chains)} version chains** (different versions of one document) and **{len(near)} near-copy groups** "
        f"(same content, different file or format).",
        f"- Confidence: {counts['high']} high (pre-set to `accept`), {counts['medium']} medium and {counts['low']} low (pre-set to `review`).",
        "- To decide: edit `action:` in `proposal.yaml` (`accept`, `override:<path>`, or `skip`), then run `uv run jarvis versions accept`.",
        "  Accepting writes the registry Jarvis uses for ranking. It still moves no files.",
        "",
        "## Key documents (legal, fees, agreements, policies)",
        "",
    ]
    key = [f for f in families if _is_key_document(f)]
    for f in key:
        lines += _family_md(f)
    lines += ["", "## Other documents", ""]
    for f in families:
        if not _is_key_document(f):
            lines += _family_md(f, compact=True)
    lines += ["", "## Whole folders copied elsewhere (byte-identical files)", "", "| Folder | Also copied in | Identical files |", "|---|---|---|"]
    lines += [f"| `{c['folder']}` | `{c['copied_in']}` | {c['identical_files']} |" for c in copies]
    return "\n".join(lines) + "\n"


def _family_md(f: Family, compact: bool = False) -> list[str]:
    badge = {"high": "🟢 high", "medium": "🟡 medium", "low": "🔴 low"}[f.confidence]
    out = [f"### {f.subject}", f"`{f.id}` · {f.kind} · confidence {badge} · action **{f.action}**", "",
           f"**Canonical:** `{f.canonical}`  ", f"Why: {'; '.join(f.reasons)}", ""]
    if f.corrections_log:
        out += [f"Corrections log: `{f.corrections_log}`", ""]
    if not compact or len(f.members) <= 6:
        out += ["| # | Role | File | Version | Date (source) | Markers |", "|---|---|---|---|---|---|"]
        for m in f.members:
            copies = f" (+{len(m.copies)} identical)" if m.copies else ""
            out.append(f"| {m.version_group} | {m.role} | `{m.rel}`{copies} | {m.version or ''} | {m.date or ''} ({m.date_source}) | {', '.join(m.markers)} |")
        out.append("")
    if f.variants:
        out += ["Variants (kept separate, not versions): " + ", ".join(f"`{v}`" for v in f.variants), ""]
    if f.change_notes:
        out += ["**What changed:**", *[f"- {n}" for n in f.change_notes], ""]
    return out


def run_scan(settings: Settings) -> tuple[list[Family], Path, Path]:
    store = Store(settings.data_dir)
    docs = load_docs(settings, store)
    families = build_families(docs, settings)
    copies = summarise_copies(store)
    yaml_path, md_path = write_proposal(settings, families, copies)
    return families, yaml_path, md_path
