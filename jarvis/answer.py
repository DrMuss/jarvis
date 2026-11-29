"""Ask a question, get a short spoken-style answer with numbered sources.

question → plan (filters, searches) → hybrid retrieval (version-aware) → labelled sources →
persona (stable prefix) + history + sources + question → local brain → answer + citations.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator

from jarvis.brain import llm
from jarvis.brain.persona import ASIDE_PROMPT, PERSONA, SMALL_TALK_PERSONA, first_turn_note
from jarvis.config import Settings
from jarvis.index.store import Store
from jarvis.search.planner import Plan, plan
from jarvis.search.retrieve import Hit, search
from jarvis.versions import registry

SOURCES_K = 6
MAX_SOURCE_CHARS = 7600     # a whole chunk (≤3.6k) or a whole short note (≤7.5k): never cut mid-passage
CONTEXT_BUDGET_CHARS = 24000  # ~6k tokens of sources; lowest-ranked sources are dropped first
HISTORY_TURNS = 3
ORG_REFERENCE = {"bbx": "BBX", "bartercard": "Bartercard", "barter traders": "Barter Traders", "hmrc": "HMRC (external guidance)"}


@dataclass
class Source:
    number: int
    hit: Hit
    label: str


@dataclass
class Answer:
    question: str
    text: str
    sources: list[Source]
    cited: list[int]
    plan: Plan | None
    seconds: dict = field(default_factory=dict)

    @property
    def cited_sources(self) -> list[Source]:
        return [s for s in self.sources if s.number in self.cited]


def _org(hit: Hit) -> str | None:
    """Whose rules a source describes: from frontmatter (era), the knowledgebase's per-organisation
    folders (00_source_of_truth/bbx/…), or the file's own name; never from an arbitrary parent folder
    (a Silvatree business plan in 'SubmittedtoHMRC/' is still Silvatree's)."""
    if hit.era == "silvatree":
        return None
    stem = Path(hit.rel).stem.lower().replace("_", " ").replace("-", " ")
    org_folder = re.search(r"00_source_of_truth/([^/]+)/", hit.rel.lower())
    for key, name in ORG_REFERENCE.items():
        if key in hit.era.lower() or (org_folder and key == org_folder.group(1)) or stem.startswith(key) or f" {key} " in f" {stem} ":
            return name
    return None


def is_official(hit: Hit) -> bool:
    """The curated repo and canonical notes: what the company itself calls its source of truth."""
    return (hit.authority.endswith("canonical")
            or hit.rel.startswith("silvatree-docs/company/")
            or hit.rel.startswith("silvatree-docs/knowledgebase/00_source_of_truth/silvatree/"))


@lru_cache(maxsize=4096)
def document_date(root: str, rel: str, last_reviewed: str) -> str:
    from jarvis.versions.signals import date_from_name, docx_modified

    if last_reviewed[:10] and re.match(r"\d{4}-\d{2}-\d{2}$", last_reviewed[:10]):
        return last_reviewed[:10]
    path = Path(root) / rel
    return date_from_name(path.stem) or docx_modified(path) or ""


def label_for(hit: Hit, versions: dict, root: Path | None = None) -> str:
    """The tag the brain sees in front of each source, e.g. [Silvatree · OFFICIAL · LATEST VERSION · v7.1 · 2026-05-27]."""
    entry = versions.get(hit.rel, {})
    parts = []
    org = _org(hit)
    parts.append(f"REFERENCE: {org} rules, not Silvatree's" if org else "Silvatree")
    if not org and is_official(hit):
        parts.append("OFFICIAL source of truth")
    status = entry.get("status")
    if status in ("canonical", "copy", "original"):
        parts.append("LATEST VERSION of this document")
    elif status == "superseded":
        parts.append(f"SUPERSEDED by {entry.get('superseded_by', 'a newer version').split('/')[-1]}")
    elif status == "near-copy":
        parts.append("copy of the current version")
    if entry.get("based_on_superseded"):
        parts.append("WRITTEN FROM AN OUT-OF-DATE SOURCE: " + "; ".join(entry["based_on_superseded"])
                     + ". Its explanations still stand; where a figure differs from the newer document, the newer one wins")
    if entry.get("version"):
        parts.append(f"v{entry['version']}")
    date = entry.get("date") or (document_date(str(root), hit.rel, hit.last_reviewed) if root else "")
    if date:
        parts.append(f"dated {date}")
    return " · ".join(parts)


SECRET_ASSIGNMENT = re.compile(
    r"((?:pass(?:word|wd|code)?|pwd|api[_ -]?key|secret[_ -]?key|access[_ -]?key|token|pin)\s*[:=]\s*['\"]?)([^\s'\"<>,;]{6,})", re.I)
SECRET_TOKEN = re.compile(r"\b(AKIA[0-9A-Z]{16}|sk_(?:live|test)_[0-9a-zA-Z]{16,}|sl_[0-9a-zA-Z_\\]{20,}|xox[bap]-[0-9A-Za-z-]{10,}|SG\.[\w-]{20,}\.[\w-]{20,})")


def redact(text: str) -> str:
    """Jarvis speaks aloud: credential-shaped values never reach the brain (the files are untouched)."""
    text = SECRET_ASSIGNMENT.sub(lambda m: m.group(1) + "[redacted]", text)
    return SECRET_TOKEN.sub("[redacted]", text)


def _format_source(source: Source) -> str:
    hit = source.hit
    where = hit.rel + (f", page {hit.page}" if hit.page else "") + (f", section: {hit.heading}" if hit.heading else "")
    text = redact(hit.text if len(hit.text) <= MAX_SOURCE_CHARS else hit.text[:MAX_SOURCE_CHARS] + " …")
    return f"[{source.number}] [{source.label}] {hit.title}\n({where})\n{text}"


def build_messages(question: str, sources: list[Source], history: list[dict]) -> list[dict]:
    messages = [{"role": "system", "content": PERSONA}]           # stable prefix, first, every turn
    messages += history[-HISTORY_TURNS * 2:]                     # short memory for follow-ups
    blocks, used = [], 0
    for s in sources:                                            # sources arrive best-first
        block = _format_source(s)
        if blocks and used + len(block) > CONTEXT_BUDGET_CHARS:
            break
        blocks.append(block)
        used += len(block)
    body = "\n\n".join(blocks) or "(no sources found)"
    messages.append({"role": "user", "content": f"SOURCES:\n\n{body}\n\nQUESTION: {first_turn_note(history)}{question}"})
    return messages


def parse_citations(text: str, available: int) -> list[int]:
    found = []
    for group in re.findall(r"\[(\d+(?:\s*[,–-]\s*\d+)*)\]", text):
        for n in re.split(r"\s*[,–-]\s*", group):
            if n.isdigit() and 1 <= int(n) <= available and int(n) not in found:
                found.append(int(n))
    return found


CLAUSE_REF = re.compile(r"\b(?:clause|section|paragraph|schedule)\s+(\d{1,2}(?:\.\d{1,2})?)", re.I)
MAX_FOLLOWED = 2


def follow_clause_references(store: Store, hits: list[Hit], limit: int = MAX_FOLLOWED) -> list[Hit]:
    """Legal text points elsewhere ("save under Clause 50.4"). Fetch the clause it points to
    from the same document, so the answer has the clause itself, not just the reference."""
    have = {(h.sha256, h.heading) for h in hits}
    extra: list[Hit] = []
    for hit in hits[:4]:
        for number in dict.fromkeys(CLAUSE_REF.findall(hit.text)):
            if len(extra) >= limit:
                return extra
            safe = number.replace("'", "")
            rows = (store.chunks.search().where(f"sha256 = '{hit.sha256}' AND (heading LIKE '%{safe} %' OR heading LIKE '%> {safe}%' "
                                                f"OR text LIKE '### {safe} %' OR text LIKE '{safe} %')", prefilter=True)
                    .select(["rel", "title", "heading", "page", "text", "authority", "era", "sha256"]).limit(1).to_list())
            for row in rows:
                if (row["sha256"], row["heading"]) in have:
                    continue
                have.add((row["sha256"], row["heading"]))
                extra.append(Hit(row["rel"], row["title"], row["heading"], row["page"], row["text"], 0.0,
                                 row["authority"], row["era"], hit.status, hit.superseded_by, row["sha256"], family=hit.family))
    return extra


SHORT_DOC_CHARS = 6000   # notes up to this size are read whole (most canonical_facts notes are 2-5k)
SHORT_DOC_MAX_CHUNKS = 12


def expand_short_documents(store: Store, hits: list[Hit]) -> list[Hit]:
    """A short note (e.g. canonical_facts/transaction_fee.md) is better read whole than as one section:
    the section that matched may not be the one that holds the answer."""
    out, seen = [], set()
    for hit in hits:
        if hit.sha256 in seen:
            continue
        doc = store.doc(hit.sha256)
        if doc and doc["n_chunks"] and doc["n_chunks"] > 1 and (doc["chars"] or 0) <= SHORT_DOC_CHARS:
            rows = sorted(store.chunks.search().where(f"sha256 = '{hit.sha256}'", prefilter=True)
                          .select(["chunk_index", "text", "heading"]).limit(SHORT_DOC_MAX_CHUNKS).to_list(), key=lambda r: r["chunk_index"])
            whole = "\n\n".join((f"{r['heading'].split(' > ')[-1]}\n" if r["heading"] else "") + r["text"] for r in rows)[:SHORT_DOC_CHARS + 1500]
            out.append(Hit(hit.rel, hit.title, "", hit.page, whole, hit.score, hit.authority, hit.era,
                           hit.status, hit.superseded_by, hit.sha256, hit.last_reviewed, hit.family))
            seen.add(hit.sha256)
        else:
            out.append(hit)
    return out


def short_label(label: str) -> str:
    """The label for the screen: the long out-of-date explanation is for the brain."""
    return label.split(". Its explanations")[0].replace("WRITTEN FROM AN OUT-OF-DATE SOURCE: ", "based on ")


def top_folders(store: Store) -> list[str]:
    return sorted({r[0] for r in store.db.execute("SELECT DISTINCT substr(rel, 1, instr(rel, '/') - 1) FROM files WHERE instr(rel, '/') > 0")})


ASIDE_STARTS = re.compile(r"^(one\b|it appears|ah\b|certainly|well\b)", re.I)


def make_aside(settings: Settings, question: str, first_turn: bool) -> str:
    """Jarvis's opening line of wit, from the question alone. Never facts: anything with a figure,
    a citation or a stock opener is discarded (better no joke than a wrong or stale one)."""
    marker = "[FIRST TURN] " if first_turn else ""
    for attempt in range(2):
        raw = llm.chat(settings, [{"role": "system", "content": ASIDE_PROMPT}, {"role": "user", "content": marker + question}],
                       max_tokens=60, temperature=0.8 if attempt == 0 else 1.0)
        line = re.split(r"(?<=[.!?])\s", raw.strip().strip('"\'“”').split("\n")[0], maxsplit=1)[0].strip()
        if line and len(line) <= 170 and not re.search(r"[0-9£$%\[]", line) and not ASIDE_STARTS.match(line):
            if not first_turn:
                line = re.sub(r",?\s*\bsir\b(?=[.!?]?$)", "", line, flags=re.I).rstrip(" ,")
                line = line if line.endswith((".", "!", "?")) else line + "."
            return line
    return ""


def ask(settings: Settings, question: str, history: list[dict] | None = None, store: Store | None = None,
        on_token: Callable[[str], None] | None = None, only_rel: str | None = None, aside: bool = True) -> Answer:
    """only_rel: answer from that one file ("ask about this file"), skipping small talk and other files.
    aside: Jarvis opens with a separately written line of wit (never facts), generated while he searches."""
    from concurrent.futures import ThreadPoolExecutor

    from jarvis.search.planner import SMALL_TALK

    history = history or []
    store = store or Store(settings.data_dir)
    timings: dict[str, float] = {}
    pool = None
    aside_future = None
    if aside and (only_rel or not SMALL_TALK.match(question) or history):
        pool = ThreadPoolExecutor(max_workers=1)
        aside_future = pool.submit(make_aside, settings, question, not history)

    t0 = time.perf_counter()
    p = plan(settings, question, history, top_folders(store))
    timings["plan"] = time.perf_counter() - t0

    if only_rel:
        p.small_talk = False
    if p.small_talk:
        if aside_future is not None:
            aside_future.cancel()
            pool.shutdown(wait=False)
        t1 = time.perf_counter()
        text = _generate(settings, [{"role": "system", "content": SMALL_TALK_PERSONA},
                                    {"role": "user", "content": first_turn_note(history) + question}], on_token, 120)
        timings["think"] = time.perf_counter() - t1
        return Answer(question, text, [], [], p, timings)

    t1 = time.perf_counter()
    where = f"rel = '{only_rel.replace(chr(39), chr(39) * 2)}'" if only_rel else p.where()  # the file wins over folder/type words
    hits = search(settings, p.standalone or question, k=SOURCES_K, store=store, extra_queries=p.queries, where=where,
                  per_doc=SOURCES_K if only_rel else 2)
    timings["search"] = time.perf_counter() - t1
    hits = expand_short_documents(store, hits)
    hits += follow_clause_references(store, hits)
    # (Tried 2026-11-29: reordering sources official-first. It made answers worse on the golden set; removed.)
    versions = registry.load(settings)
    sources = [Source(i, h, label_for(h, versions, settings.root)) for i, h in enumerate(hits, start=1)]

    opener = ""
    if aside_future is not None:
        try:
            opener = aside_future.result(timeout=4)
        except Exception:
            opener = ""
        pool.shutdown(wait=False)
        if opener and on_token:
            on_token(opener + " ")
    t2 = time.perf_counter()
    facts = _generate(settings, build_messages(p.standalone or question, sources, history), on_token, 500)
    timings["think"] = time.perf_counter() - t2
    text = f"{opener} {facts}".strip() if opener else facts
    return Answer(question, text, sources, parse_citations(text, len(sources)), p, timings)


def _generate(settings: Settings, messages: list[dict], on_token: Callable[[str], None] | None, max_tokens: int) -> str:
    if on_token is None:
        return llm.chat(settings, messages, max_tokens=max_tokens)
    parts = []
    for piece in llm.stream(settings, messages, max_tokens=max_tokens):
        parts.append(piece)
        on_token(piece)
    text = "".join(parts).strip()
    return text or llm.chat(settings, messages, max_tokens=max_tokens * 2)  # retry once if empty


def for_history(text: str) -> str:
    """What a later turn sees of this answer: the facts, without the witty opener. Small models copy
    their own previous openers, so feeding them back makes every answer start the same way."""
    parts = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)
    return parts[1] if len(parts) == 2 and len(parts[1]) > 20 else text


def strip_citations(text: str) -> str:
    """For speech: '[2]' markers are for the screen, not the ear."""
    return re.sub(r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]", "", text).strip()


ABOUT_CHARS = 140
READ_CHARS = 1200   # about a minute and a half of speech: the passage, not the whole file


def _plain(text: str, headings: bool = True) -> str:
    """Passage text without markup: html tags, tables, comments, bullets and emphasis. Headings are
    dropped, or kept as sentences of their own (for reading aloud)."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<table.*?</table>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    lines: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if re.fullmatch(r"[=\-]{3,}", line) and lines:           # setext underline: the line above is a heading
            lines[-1] = _sentence(lines[-1]) if headings else ""
            continue
        if not line or line.startswith("|") or re.fullmatch(r"[=\-*_#\s]{3,}", line):
            continue
        if line.startswith("#"):
            if not headings:
                continue
            line = _sentence(line.lstrip("#").strip())
        line = re.sub(r"^([-*+]|\d+[.)])\s+", "", line)
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"[*_`]{1,3}([^*_`]+)[*_`]{1,3}", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _sentence(line: str) -> str:
    return line if line[-1:] in ".!?:" else line + "."


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def about(hit: Hit) -> str:
    """One short sentence saying what the file holds, taken from the passage that matched."""
    text = redact(_plain(hit.text, headings=False))
    first = next((s for s in re.split(r"(?<=[.!?])\s+", text) if len(s) >= 30), text)
    return _clip(first, ABOUT_CHARS) or hit.heading.split(" > ")[-1]


def readable(hit: Hit) -> str:
    """The matched passage, cleaned for speech and cut at a sentence end."""
    text = redact(_plain(hit.text))
    if len(text) <= READ_CHARS:
        return text
    cut = text[:READ_CHARS]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > READ_CHARS // 3 else _clip(text, READ_CHARS)


@dataclass
class ScreenFile:
    """One numbered link on the page: the best file of a version family, with its other versions folded under it."""
    source: Source
    versions: list[Source] = field(default_factory=list)
    current: str = ""     # the current version's path, when this file is an older version or a copy of it

    @property
    def hit(self) -> Hit:
        return self.source.hit


def screen_files(answer: Answer) -> list[ScreenFile]:
    """The files to put on screen: those the answer cited first, then the rest, each in retrieval order.
    One entry per file, and one per version family (older versions and copies fold under the first).
    Position in this list is the number the user sees and says ("open 2", "read 2")."""
    ordered: list[ScreenFile] = []
    by_key: dict[str, ScreenFile] = {}
    seen: set[str] = set()
    for source in sorted(answer.sources, key=lambda s: (s.number not in answer.cited, s.number)):
        hit = source.hit
        if hit.rel in seen:
            continue
        seen.add(hit.rel)
        key = hit.family or hit.rel
        if key in by_key:
            by_key[key].versions.append(source)
            continue
        current = hit.superseded_by if hit.status in ("superseded", "near-copy") else ""
        by_key[key] = ScreenFile(source, current=current)
        ordered.append(by_key[key])
    return ordered
