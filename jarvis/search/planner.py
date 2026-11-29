"""Turn a spoken-style question into search queries, filters and intent.

1. Filters are parsed with plain rules (fast, predictable): "in the legal folder", "spreadsheets only".
2. The local brain rewrites the question into 1-3 short searches in the documents' own vocabulary
   ("changes their mind… joining fee back" → "cooling-off cancellation refund of joining fee"),
   splits comparisons into one search per side, and resolves follow-ups against recent history.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from jarvis.brain import llm
from jarvis.config import Settings

TYPE_FILTERS = {
    r"\bspreadsheets?\b|\bexcel\b|\bxlsx?\b": [".xlsx", ".csv"],
    r"\bpdfs?\b": [".pdf"],
    r"\bword (documents?|files?|docs?)\b|\bdocx\b": [".docx", ".doc"],
    r"\bpresentations?\b|\bslides?\b|\bdecks?\b|\bpowerpoints?\b": [".pptx"],
    r"\bimages?\b|\blogos?\b|\bpictures?\b|\bphotos?\b": [".png", ".jpg", ".jpeg", ".svg", ".ai", ".eps"],
}
SMALL_TALK = re.compile(
    r"^\s*(hi|hello|hey|good (morning|afternoon|evening|night)|thanks?( you)?|cheers|how are you|who are you|"
    r"what can you do|are you there|you there)\b[\s\w,!?.']{0,30}$", re.I)

PLANNER_PROMPT = """You turn a user's question about a company's documents into search queries for a document search engine.
The company is Silvatree, a UK mutual-credit business network (SILVA, members, fees, T&Cs, SPRs, Trading Headroom). The folder also holds reference rules from other barter exchanges (BBX, Bartercard).

Return JSON: {"queries": ["...", "..."], "standalone_question": "..."}
Rules:
- 1 to 3 queries, each 3-10 words, using the vocabulary a formal document would use (e.g. "cooling-off period cancellation refund joining fee" for "can they change their mind and get their money back").
- If the question compares two things, write one query for each side.
- If the question depends on the conversation so far, make standalone_question self-contained; otherwise repeat the question.
- Never answer the question."""


@dataclass
class Plan:
    question: str
    standalone: str
    queries: list[str]
    folder: str | None = None
    exts: list[str] = field(default_factory=list)
    small_talk: bool = False

    def where(self) -> str | None:
        clauses = []
        if self.folder:
            clauses.append(f"top_folder = '{self.folder.replace(chr(39), chr(39) * 2)}'")
        if self.exts:
            clauses.append("ext IN (" + ", ".join(f"'{e}'" for e in self.exts) + ")")
        return " AND ".join(clauses) or None


def parse_filters(question: str, folders: list[str]) -> tuple[str | None, list[str], str]:
    """(top folder, extensions, question with the filter words removed)."""
    exts: list[str] = []
    cleaned = question
    for pattern, values in TYPE_FILTERS.items():
        if re.search(rf"(only|just)\s+({pattern})|({pattern})\s+only|in\s+(the\s+)?({pattern})", question, re.I):
            exts += values
            cleaned = re.sub(rf"\s*(,\s*)?((only|just)\s+)?(in\s+(the\s+)?)?({pattern})(\s+only)?", " ", cleaned, flags=re.I)
    folder = None
    match = re.search(r"\bin (?:the |my |our )?([\w&\- ]{2,40}?) folder\b", question, re.I)
    if match:
        wanted = re.sub(r"[^a-z0-9]", "", match.group(1).lower())
        for name in folders:
            simple = re.sub(r"[^a-z0-9]", "", name.lower())
            if simple == wanted or simple.startswith(wanted) or wanted in simple:
                folder = name
                cleaned = cleaned.replace(match.group(0), " ")
                break
    return folder, exts, re.sub(r"\s+", " ", cleaned).strip(" ,")


def plan(settings: Settings, question: str, history: list[dict], folders: list[str], use_brain: bool = True) -> Plan:
    if SMALL_TALK.match(question) and not history:
        return Plan(question, question, [], small_talk=True)
    folder, exts, cleaned = parse_filters(question, folders)
    queries: list[str] = []
    standalone = cleaned
    if use_brain:
        recent = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in history[-4:])
        user = (f"Conversation so far:\n{recent}\n\n" if recent else "") + f"Question: {cleaned}"
        raw = llm.chat(settings, [{"role": "system", "content": PLANNER_PROMPT}, {"role": "user", "content": user}],
                       max_tokens=200, temperature=0.0, json_mode=True)
        try:
            data = json.loads(raw)
            queries = [q.strip() for q in data.get("queries", []) if isinstance(q, str) and q.strip()][:3]
            standalone = str(data.get("standalone_question") or cleaned).strip()
        except (json.JSONDecodeError, AttributeError):
            pass
    return Plan(question, standalone, queries, folder, exts)
