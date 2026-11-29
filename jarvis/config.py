"""Settings: defaults here, overridden by the machine file and the folder's own jarvis.toml.

Precedence (lowest → highest):
  1. defaults in this module
  2. <root>/_jarvis/jarvis.toml   (shared with the team, travels with the folder)
  3. .jarvis-machine.env          (this machine only, written by steps/phase-0/install.sh)
  4. environment variables JARVIS_ROOT / JARVIS_BRAIN_MODEL
"""

from __future__ import annotations

import hashlib
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[1]
MACHINE_ENV = REPO_DIR / ".jarvis-machine.env"
APP_SUPPORT = Path("~/Library/Application Support/jarvis").expanduser()

# File types whose text is indexed.
CONTENT_EXT = {".md", ".markdown", ".txt", ".docx", ".doc", ".rtf", ".pdf", ".pptx", ".xlsx", ".csv", ".html", ".htm"}
# File types indexed by name and folder only (no readable text).
NAME_ONLY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ai", ".eps", ".psd", ".mp4", ".mov", ".mp3", ".m4a"}

# Never content: tooling, caches, packaging.
SKIP_DIRS = {"node_modules", ".git", "__MACOSX", ".venv", "venv", "__pycache__", ".idea", ".vscode", ".obsidian"}
# Backups and archives: their content lives in the live files (plan decision 3).
SKIP_DIR_GLOBS = ["_tidy-archive-*", "silvatree-backups", "*-backups"]
SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
SKIP_EXT = {".map", ".lock", ".zip", ".tmp", ".bak", ".log"}

# Credential safety net: never indexed, always listed in the run report (plan section 1).
# Keys and certificates by extension; obvious secret stores by name.
CREDENTIAL_GLOBS = [
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks", "id_rsa*", "id_ed25519*",
    ".env", ".env.*", "*password*", "*passwd*", "*pwds*", "*2fa*", "*.backup",
    "*rootkey*", "*accesskey*", "*access_key*", "*recovery*code*", "*recovery.*", "*sendgridrecovery*",
]
# "credential"/"secret" are common words in documents (a person's credentials, a blog about a
# "secret reserve"), so they only count for data-style files that typically hold the actual secret.
CREDENTIAL_WORD_GLOBS = ["*credential*", "*secret*", "*apikey*", "*api_key*", "*token*"]
CREDENTIAL_WORD_EXT = {".csv", ".json", ".txt", ".env", ".yaml", ".yml", ".ini", ".conf", ".cfg", ""}

# Folders that must not be inside the searched folder at all; indexing refuses to start.
FORBIDDEN_DIRS = {"_SECURITY-DO-NOT-SHARE"}


@dataclass
class Settings:
    root: Path
    embed_model: str = "bge-m3"
    brain_model: str = "gemma4:26b"
    voice: str = "bm_george"
    chunk_chars: int = 3200       # about 800 tokens
    chunk_overlap: int = 400      # about 100 tokens
    max_file_mb: int = 50
    max_doc_chars: int = 400_000  # very large spreadsheets are truncated (and flagged)
    workers: int = 6
    extra_skip_dirs: list[str] = field(default_factory=list)

    # ---- derived locations
    @property
    def root_id(self) -> str:
        digest = hashlib.sha1(str(self.root.resolve()).encode()).hexdigest()[:8]
        return f"{re.sub(r'[^a-z0-9]+', '-', self.root.name.lower()).strip('-')}-{digest}"

    @property
    def data_dir(self) -> Path:
        """Machine-local: index, state, logs. Never inside the (possibly synced) folder."""
        return APP_SUPPORT / self.root_id

    @property
    def jarvis_dir(self) -> Path:
        """Folder-local: travels with the folder and is shared with the team."""
        return self.root / "_jarvis"

    @property
    def library_dir(self) -> Path:
        return self.jarvis_dir / "library"


def _read_machine_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if MACHINE_ENV.exists():
        for line in MACHINE_ENV.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def load_settings(root: str | Path | None = None) -> Settings:
    machine = _read_machine_env()
    root_value = root or os.environ.get("JARVIS_ROOT") or machine.get("JARVIS_ROOT") or "~/silvatree"
    settings = Settings(root=Path(root_value).expanduser().resolve())

    folder_toml = settings.jarvis_dir / "jarvis.toml"
    if folder_toml.exists():
        data = tomllib.loads(folder_toml.read_text())
        index = data.get("index", {})
        settings.extra_skip_dirs = list(index.get("skip_dirs", []))
        settings.chunk_chars = int(index.get("chunk_chars", settings.chunk_chars))
        settings.chunk_overlap = int(index.get("chunk_overlap", settings.chunk_overlap))

    settings.brain_model = os.environ.get("JARVIS_BRAIN_MODEL") or machine.get("JARVIS_BRAIN_MODEL") or settings.brain_model
    settings.voice = os.environ.get("JARVIS_VOICE") or machine.get("JARVIS_VOICE") or settings.voice
    return settings
