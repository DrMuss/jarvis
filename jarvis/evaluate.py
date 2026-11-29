"""`jarvis eval`: score retrieval against eval/golden.yaml.

A hit is any top-k result that is the expected document *or an equivalent of it*:
an identical copy, its Markdown twin / original, or another member of the same version family
(so "found the current T&Cs instead of the superseded copy named in the question" counts).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from jarvis.config import REPO_DIR, Settings
from jarvis.index.store import Store
from jarvis.search.retrieve import search
from jarvis.versions import registry

KB = "silvatree-docs/knowledgebase/00_source_of_truth/"


@dataclass
class Result:
    id: str
    hit: bool
    rank: int | None
    seconds: float
    top: list[str]
    canonical_first: bool | None   # for questions whose expected source is canonical


def _proposal_families(settings: Settings) -> dict[str, set[str]]:
    """rel → all members (and their copies) of its proposed family, accepted or not."""
    path = settings.jarvis_dir / "versions" / "proposal.yaml"
    if not path.exists():
        return {}
    out: dict[str, set[str]] = {}
    for fam in (yaml.safe_load(path.read_text()) or {}).get("families", []):
        members = {m["rel"] for m in fam["members"]} | {c for m in fam["members"] for c in m.get("copies", [])}
        for rel in members:
            out[rel] = members
    return out


def _equivalents(rel: str, store: Store, versions: dict, proposed: dict[str, set[str]] | None = None) -> set[str]:
    out = {rel}
    row = store.file_row(rel)
    if row and row["sha256"]:
        out |= set(store.paths_for(row["sha256"]))
        doc = store.doc(row["sha256"])
        if doc and doc["original_of"]:
            out.add(doc["original_of"])
    for twin_row in store.db.execute("SELECT primary_rel FROM docs WHERE original_of = ?", (rel,)):
        out.add(twin_row["primary_rel"])
    family = versions.get(rel, {}).get("family")
    if family:
        out |= {r for r, e in versions.items() if e.get("family") == family}
    for member in list(out):
        out |= (proposed or {}).get(member, set())
    return out


def run_eval(settings: Settings, k: int = 5, path: Path | None = None, use_planner: bool = True) -> list[Result]:
    questions = yaml.safe_load((path or REPO_DIR / "eval" / "golden.yaml").read_text())
    store = Store(settings.data_dir)
    versions = registry.load(settings)
    proposed = _proposal_families(settings)
    results = []
    for q in questions:
        expected = [e.replace("KB/", KB) for e in q.get("expected_sources") or []]
        if not expected:
            continue
        wanted = set().union(*(_equivalents(e, store, versions, proposed) for e in expected))
        started = time.perf_counter()
        extra, where = [], None
        if use_planner:
            from jarvis.search.planner import plan

            p = plan(settings, q["question"], [], folders=[])
            extra, where = p.queries, p.where()
        hits = search(settings, q["question"], k=k, store=store, extra_queries=extra, where=where)
        seconds = time.perf_counter() - started
        rank = next((i for i, h in enumerate(hits, start=1) if h.rel in wanted), None)
        canonical_first = None
        if any(versions.get(e, {}).get("status") == "canonical" for e in expected) and hits:
            first_in_family = next((h for h in hits if h.rel in wanted), None)
            canonical_first = bool(first_in_family and first_in_family.status in ("canonical", ""))
        results.append(Result(q["id"], rank is not None, rank, seconds, [h.rel for h in hits], canonical_first))
    return results


# --------------------------------------------------------------------------- answers

JUDGE_PROMPT = """You are a careful examiner checking an ANSWER against a marking scheme.
For each REQUIRED point, find the words in the answer that state it (same meaning counts; figures, periods and names must match). Quote them as evidence, or use "" if the answer does not state it.
For each FORBIDDEN point, quote the words in the answer that contain it, or "" if none.
Return JSON only: {"required": [{"evidence": "...", "present": true/false}, ...], "forbidden": [{"evidence": "...", "present": true/false}, ...]} with one entry per point, in order."""


@dataclass
class AnswerResult:
    id: str
    passed: bool              # every core fact present, nothing forbidden
    missing: list[str]
    violations: list[str]
    answer: str
    seconds: float
    details_total: int = 0    # should_include points
    details_found: int = 0
    details_missing: list[str] = field(default_factory=list)


def judge(settings: Settings, answer: str, required: list[str], forbidden: list[str]) -> tuple[list[bool], list[bool]]:
    import json

    from jarvis.brain import llm

    scheme = "REQUIRED:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(required, 1))
    scheme += "\n\nFORBIDDEN:\n" + ("\n".join(f"{i}. {f}" for i, f in enumerate(forbidden, 1)) or "(none)")
    raw = llm.chat(settings, [{"role": "system", "content": JUDGE_PROMPT},
                              {"role": "user", "content": f"{scheme}\n\nANSWER:\n{answer}"}],
                   max_tokens=200, temperature=0.0, json_mode=True)
    try:
        data = json.loads(raw)
        def flags(items):
            return [bool(x.get("present")) and bool(str(x.get("evidence", "")).strip()) if isinstance(x, dict) else bool(x) for x in items]

        req = flags(data.get("required", []))[:len(required)]
        forb = flags(data.get("forbidden", []))[:len(forbidden)]
    except (json.JSONDecodeError, AttributeError):
        req, forb = [], []
    req += [False] * (len(required) - len(req))
    forb += [False] * (len(forbidden) - len(forb))
    return req, forb


def run_answer_eval(settings: Settings, path: Path | None = None, only: str | None = None) -> list[AnswerResult]:
    from jarvis.answer import ask

    questions = yaml.safe_load((path or REPO_DIR / "eval" / "golden.yaml").read_text())
    store = Store(settings.data_dir)
    results = []
    for q in questions:
        if only and q["id"] != only:
            continue
        started = time.perf_counter()
        answer = ask(settings, q["question"], store=store)
        seconds = time.perf_counter() - started
        required, forbidden = list(q.get("must_include") or []), list(q.get("must_not") or [])
        details = list(q.get("should_include") or [])
        req, forb = judge(settings, answer.text, required + details, forbidden)
        core, extra = req[:len(required)], req[len(required):]
        missing = [r for r, ok in zip(required, core) if not ok]
        violations = [f for f, bad in zip(forbidden, forb) if bad]
        results.append(AnswerResult(q["id"], not missing and not violations, missing, violations, answer.text, seconds,
                                    len(details), sum(extra), [d for d, ok in zip(details, extra) if not ok]))
    return results
