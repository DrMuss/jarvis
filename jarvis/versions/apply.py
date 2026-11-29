"""`jarvis versions apply` / `undo`: optionally move superseded files into `_superseded/` folders.

Level 2 of plan.md 6c. Opt-in per family, dry-run first, never deletes, always reversible.

- Superseded versions and near-copies move into `_superseded/` NEXT TO the canonical file, with a
  HISTORY.md there saying what each version was and what changed.
- If the canonical file is inside a git repository (e.g. silvatree-docs), files outside the repo
  are not moved into it: their `_superseded/` folder is created next to the file itself instead.
- Files inside a git repository are never moved by Jarvis (listed as `git mv` suggestions instead).
- A Word lock file (~$name.docx) means the document is open: that file is skipped.
- Every run writes a manifest; `undo <id>` restores every file, checking content hashes.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

from jarvis.config import Settings
from jarvis.versions import registry


@dataclass
class Move:
    src: str
    dst: str
    sha256: str


@dataclass
class Plan:
    family: str
    subject: str
    canonical: str
    moves: list[Move] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)    # (rel, reason)
    git_suggestions: list[str] = field(default_factory=list)
    history_files: list[str] = field(default_factory=list)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _git_root(path: Path, root: Path) -> Path | None:
    for parent in [path.parent, *path.parent.parents]:
        if (parent / ".git").exists():
            return parent
        if parent == root:
            break
    return None


def _free_name(folder: Path, name: str, origin: str, taken: set[Path]) -> Path:
    candidate = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 1
    while candidate.exists() or candidate in taken:
        tag = f" (from {origin})" if n == 1 else f" (from {origin} {n})"
        candidate = folder / f"{stem}{tag}{suffix}"
        n += 1
    return candidate


def plan_family(settings: Settings, family_id: str) -> Plan:
    docs = registry.load(settings)
    members = {rel: e for rel, e in docs.items() if e.get("family") == family_id}
    if not members:
        raise ValueError(f"family {family_id} is not in the registry (accept it first: jarvis versions accept)")
    canonical = next(rel for rel, e in members.items() if e["status"] == "canonical")
    root = settings.root
    canonical_path = root / canonical
    canonical_repo = _git_root(canonical_path, root)
    plan = Plan(family_id, members[canonical]["subject"], canonical)
    taken: set[Path] = set()

    for rel, entry in sorted(members.items()):
        if entry["status"] in ("canonical", "copy", "original"):
            continue  # the current version, identical copies of it, and its source blob all stay put
        src = root / rel
        if not src.exists():
            plan.skipped.append((rel, "file no longer exists"))
            continue
        if "/_superseded/" in f"/{rel}":
            plan.skipped.append((rel, "already in a _superseded folder"))
            continue
        if (src.parent / f"~${src.name[2:] if len(src.name) > 2 else src.name}").exists() or (src.parent / f"~${src.name}").exists():
            plan.skipped.append((rel, "open in Word (lock file present)"))
            continue
        if _git_root(src, root):
            target = canonical_path.parent / "_superseded" / src.name
            plan.git_suggestions.append(f'git mv "{rel}" "{target.relative_to(root)}"')
            continue
        folder = canonical_path.parent / "_superseded"
        if canonical_repo is not None:  # don't move files into someone else's git repo
            folder = src.parent / "_superseded"
        dst = _free_name(folder, src.name, src.parent.name, taken)
        taken.add(dst)
        plan.moves.append(Move(rel, dst.relative_to(root).as_posix(), _sha(src)))
    plan.history_files = sorted({str(Path(m.dst).parent / "HISTORY.md") for m in plan.moves})
    return plan


def _history_text(plan: Plan, docs: dict, folder: str, existing: str | None) -> str:
    moves = [m for m in plan.moves if str(Path(m.dst).parent) == folder]
    canon = docs.get(plan.canonical, {})
    section = [
        f"## {plan.subject}",
        "",
        f"**Current version:** `{plan.canonical}`" + (f" (v{canon['version']})" if canon.get("version") else ""),
        "",
        "| File here | Version | Date | Originally at |",
        "|---|---|---|---|",
        *[f"| {Path(m.dst).name} | {docs.get(m.src, {}).get('version', '')} | {docs.get(m.src, {}).get('date', '')} | `{m.src}` |" for m in moves],
        "",
    ]
    if canon.get("change_notes"):
        section += ["What changed between versions:", "", *[f"- {n}" for n in canon["change_notes"]], ""]
    if canon.get("corrections_log"):
        section += [f"Corrections log: `{canon['corrections_log']}`", ""]
    marker = f"<!-- family {plan.family} -->"
    block = f"{marker}\n" + "\n".join(section) + f"\n<!-- /family {plan.family} -->\n"
    header = ("# Superseded versions\n\nOlder versions moved here by Jarvis (`jarvis versions apply`). Nothing was deleted; "
              "`jarvis versions undo <id>` puts files back. The current version of each document is linked below.\n\n")
    if existing and marker in existing:
        start = existing.index(marker)
        end = existing.index(f"<!-- /family {plan.family} -->") + len(f"<!-- /family {plan.family} -->\n")
        return existing[:start] + block + existing[end:]
    return (existing or header) + "\n" + block


def apply(settings: Settings, plan: Plan) -> str:
    """Execute a plan. Returns the manifest id."""
    root = settings.root
    docs = registry.load(settings)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest = {"id": stamp, "family": plan.family, "subject": plan.subject, "moves": [], "history": []}
    manifest_dir = settings.jarvis_dir / "versions" / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / f"{stamp}.json"

    for history in plan.history_files:
        path = root / history
        manifest["history"].append({"path": history, "previous": path.read_text() if path.exists() else None})
    for move in plan.moves:
        src, dst = root / move.src, root / move.dst
        if _sha(src) != move.sha256:
            raise RuntimeError(f"{move.src} changed since the plan was made; re-run the dry run")
        if dst.exists():
            raise RuntimeError(f"{move.dst} already exists; refusing to overwrite")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        manifest["moves"].append(asdict(move))
        manifest_path.write_text(json.dumps(manifest, indent=1))  # written as we go: undo works even after a crash
    for history in plan.history_files:
        path = root / history
        path.write_text(_history_text(plan, docs, str(Path(history).parent), path.read_text() if path.exists() else None))
    manifest_path.write_text(json.dumps(manifest, indent=1))
    _rename_in_registry(settings, {m.src: m.dst for m in plan.moves})
    return stamp


def undo(settings: Settings, manifest_id: str) -> int:
    root = settings.root
    manifest_path = settings.jarvis_dir / "versions" / "manifests" / f"{manifest_id}.json"
    manifest = json.loads(manifest_path.read_text())
    restored = 0
    for move in reversed(manifest["moves"]):
        src, dst = root / move["src"], root / move["dst"]
        if not dst.exists():
            raise RuntimeError(f"{move['dst']} is missing; cannot restore {move['src']}")
        if _sha(dst) != move["sha256"]:
            raise RuntimeError(f"{move['dst']} was edited after the move; restore it by hand")
        if src.exists():
            raise RuntimeError(f"{move['src']} exists again; refusing to overwrite it")
        src.parent.mkdir(parents=True, exist_ok=True)
        dst.rename(src)
        restored += 1
    for history in manifest["history"]:
        path = root / history["path"]
        if history["previous"] is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(history["previous"])
    for move in manifest["moves"]:  # remove now-empty _superseded folders we created
        folder = (root / move["dst"]).parent
        if folder.name == "_superseded" and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    _rename_in_registry(settings, {m["dst"]: m["src"] for m in manifest["moves"]})
    manifest_path.rename(manifest_path.with_suffix(".undone.json"))
    return restored


def _rename_in_registry(settings: Settings, renames: dict[str, str]) -> None:
    path = registry.registry_path(settings)
    data = yaml.safe_load(path.read_text())
    documents = data["documents"]
    for old, new in renames.items():
        if old in documents:
            documents[new] = documents.pop(old)
        for entry in documents.values():
            for key in ("superseded_by", "copy_of"):
                if entry.get(key) == old:
                    entry[key] = new
    data["documents"] = dict(sorted(documents.items()))
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=140))
    registry.load.cache_clear()


def time_machine_warning() -> str | None:
    try:
        out = subprocess.run(["tmutil", "latestbackup"], capture_output=True, text=True, timeout=10)
    except Exception:
        return "Could not check Time Machine."
    if out.returncode != 0 or not out.stdout.strip():
        return "No Time Machine backup found. Jarvis can undo its own moves, but a backup is still wise."
    return None
