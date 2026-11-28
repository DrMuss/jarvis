"""Walk the folder and decide, for every file, whether and how it is indexed.

Every decision carries a reason, so the run report can show exactly what was skipped and why.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from jarvis.config import (
    CONTENT_EXT, CREDENTIAL_GLOBS, CREDENTIAL_WORD_EXT, CREDENTIAL_WORD_GLOBS, FORBIDDEN_DIRS, NAME_ONLY_EXT, SKIP_DIR_GLOBS, SKIP_DIRS,
    SKIP_EXT, SKIP_FILES, Settings,
)


class ForbiddenFolderError(RuntimeError):
    """A folder that must never be indexed sits inside the searched folder."""


@dataclass(frozen=True)
class Entry:
    path: Path
    rel: str          # path relative to root, with forward slashes
    kind: str         # "content" | "name_only" | "skip"
    reason: str = ""  # why it was skipped (kind == "skip"), else ""
    size: int = 0
    mtime_ns: int = 0


def is_credential_name(name: str) -> bool:
    lowered = name.lower()
    if any(fnmatch.fnmatch(lowered, pattern) for pattern in CREDENTIAL_GLOBS):
        return True
    ext = os.path.splitext(lowered)[1]
    return ext in CREDENTIAL_WORD_EXT and any(fnmatch.fnmatch(lowered, p) for p in CREDENTIAL_WORD_GLOBS)


def _skip_dir(name: str, extra: list[str]) -> bool:
    if name in SKIP_DIRS or name.startswith("."):
        return True
    return any(fnmatch.fnmatch(name, pattern) for pattern in [*SKIP_DIR_GLOBS, *extra])


def classify(path: Path, rel: str, settings: Settings) -> tuple[str, str]:
    name = path.name
    ext = path.suffix.lower()
    if name in SKIP_FILES or name.startswith("~$") or name.startswith("._"):
        return "skip", "system or temporary file"
    if is_credential_name(name):
        return "skip", "credential safety net"
    if ext in SKIP_EXT:
        return "skip", f"not content ({ext})"
    if ext in CONTENT_EXT:
        return "content", ""
    if ext in NAME_ONLY_EXT:
        return "name_only", ""
    return "skip", f"unsupported type ({ext or 'no extension'})"


def check_forbidden(scope: Path) -> None:
    for dirpath, dirnames, _ in os.walk(scope, followlinks=False):
        found = FORBIDDEN_DIRS.intersection(dirnames)
        if found:
            raise ForbiddenFolderError(
                f"'{Path(dirpath) / sorted(found)[0]}' is inside the folder Jarvis searches. Move it "
                f"outside '{scope}' before indexing (everything in the folder is searchable by design)."
            )
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]


def walk(settings: Settings, subdir: str | None = None) -> Iterator[Entry]:
    """Yield one Entry per file under root (or root/subdir). Symlinks are not followed."""
    root = settings.root
    scope = (root / subdir).resolve() if subdir else root
    if not scope.is_dir():
        raise FileNotFoundError(f"Folder not found: {scope}")
    check_forbidden(scope)

    for dirpath, dirnames, filenames in os.walk(scope, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(root).as_posix()
        keep = []
        for d in sorted(dirnames):
            if rel_dir == "." and d == "_jarvis":
                continue  # Jarvis's own files; captures are handled in a later phase
            if not _skip_dir(d, settings.extra_skip_dirs):
                keep.append(d)
        dirnames[:] = keep

        for name in sorted(filenames):
            path = current / name
            if path.is_symlink():
                continue
            rel = path.relative_to(root).as_posix()
            kind, reason = classify(path, rel, settings)
            try:
                stat = path.stat()
            except OSError as exc:
                yield Entry(path, rel, "skip", f"unreadable: {exc.strerror}")
                continue
            if kind == "content" and stat.st_size > settings.max_file_mb * 1024 * 1024:
                kind, reason = "skip", f"larger than {settings.max_file_mb} MB"
            if kind == "content" and stat.st_size == 0:
                kind, reason = "skip", "empty file"
            yield Entry(path, rel, kind, reason, stat.st_size, stat.st_mtime_ns)


def markdown_twin(rel: str, root: Path) -> str | None:
    """silvatree-docs convention: `<repo>/_source/<rest>.docx` is the original of `<repo>/<rest>.md`.

    Returns the twin's relative path if it exists, else None.
    """
    parts = rel.split("/")
    if "_source" not in parts or not rel.lower().endswith((".docx", ".pdf", ".pptx", ".xlsx")):
        return None
    i = parts.index("_source")
    rest = "/".join(parts[i + 1:])
    stem = rest.rsplit(".", 1)[0]
    candidate = "/".join([*parts[:i], f"{stem}.md"])
    return candidate if (root / candidate).is_file() else None
