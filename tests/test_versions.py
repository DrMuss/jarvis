"""Version curation: signals, family building guards, apply + undo round trip."""
import hashlib
from pathlib import Path

import pytest
import yaml

from jarvis.config import Settings
from jarvis.versions import registry
from jarvis.versions.apply import apply, plan_family, undo
from jarvis.versions.signals import date_from_name, name_key, parse_version, read_signals


def test_version_and_date_parsing():
    assert parse_version("Silvatree_TCs_v6.7_FINAL", "")[0] == (6, 7)
    assert parse_version("Silvatree_Fee_Schedule_v7.3_Smooth_CORRECTED", "")[0] == (7, 3)
    assert parse_version("Introducer Agreement_v3b", "")[0] == (3,)
    assert parse_version("Silvatree Introducer Agreement", "")[0] is None
    assert date_from_name("260504 Silvatree_Complete_Sales") == "2026-05-04"
    assert date_from_name("Fees_v7.1_Adam_Response_07May2026") == "2026-05-07"
    assert date_from_name("report 2025-10-15") == "2025-10-15"
    assert name_key("Silvatree_TCs_v6.7_FINAL") == name_key("Silvatree_TCs_v7.0")


def test_variants_records_and_orgs(tmp_path):
    sig = lambda rel, meta=None: read_signals(tmp_path, rel, "", meta or {}, None)  # noqa: E731
    assert sig("Legal/TermsUK.docx").variants != sig("Legal/TermsCanada.docx").variants
    assert sig("Legal/Terms And Conditions.docx").variants == frozenset()
    assert sig("BankStatements/2024/Aug 2024 - Current acc 1.pdf").is_record
    assert sig("R&D/invoicegen/invoices/3C-AU-04-22.html").is_record
    assert sig("kb/bbx/bbx_terms.md").org == "bbx"
    assert sig("x.md", {"authority": "silvatree_canonical", "precedence": 1}).canonical_authority


def _tree_digest(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "_jarvis" not in p.parts}


def test_apply_and_undo_round_trip(tmp_path):
    root = tmp_path / "company"
    for rel, text in {"Legal/Terms v7.1.docx": "new", "Ian/Terms v6.7.docx": "old", "Ian/Terms v6.2.docx": "older",
                      "Legal/_superseded/keep.txt": "x"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    settings = Settings(root=root)
    (settings.jarvis_dir / "versions").mkdir(parents=True)
    registry.registry_path(settings).write_text(yaml.safe_dump({"documents": {
        "Legal/Terms v7.1.docx": {"status": "canonical", "family": "f1", "subject": "Terms", "version": "7.1"},
        "Ian/Terms v6.7.docx": {"status": "superseded", "family": "f1", "subject": "Terms", "superseded_by": "Legal/Terms v7.1.docx"},
        "Ian/Terms v6.2.docx": {"status": "superseded", "family": "f1", "subject": "Terms", "superseded_by": "Legal/Terms v7.1.docx"},
    }}))
    registry.load.cache_clear()
    before = _tree_digest(root)

    plan = plan_family(settings, "f1")
    assert {m.dst for m in plan.moves} == {"Legal/_superseded/Terms v6.7.docx", "Legal/_superseded/Terms v6.2.docx"}
    manifest = apply(settings, plan)
    assert (root / "Legal/_superseded/Terms v6.7.docx").read_text() == "old"
    assert not (root / "Ian/Terms v6.7.docx").exists()
    history = (root / "Legal/_superseded/HISTORY.md").read_text()
    assert "Current version:" in history and "Ian/Terms v6.7.docx" in history
    assert "Legal/_superseded/Terms v6.7.docx" in registry.load(settings)

    assert undo(settings, manifest) == 2
    assert _tree_digest(root) == before, "undo restores the folder byte-for-byte"
    assert "Ian/Terms v6.7.docx" in registry.load(settings)


def test_git_repo_files_are_never_moved(tmp_path):
    root = tmp_path / "company"
    (root / "repo/.git").mkdir(parents=True)
    (root / "repo/terms.md").write_text("new")
    (root / "repo/_source/terms-v6.docx").parent.mkdir(parents=True)
    (root / "repo/_source/terms-v6.docx").write_text("old")
    (root / "Ian").mkdir()
    (root / "Ian/terms-v5.docx").write_text("older")
    settings = Settings(root=root)
    (settings.jarvis_dir / "versions").mkdir(parents=True)
    registry.registry_path(settings).write_text(yaml.safe_dump({"documents": {
        "repo/terms.md": {"status": "canonical", "family": "f2", "subject": "Terms"},
        "repo/_source/terms-v6.docx": {"status": "superseded", "family": "f2", "subject": "Terms"},
        "Ian/terms-v5.docx": {"status": "superseded", "family": "f2", "subject": "Terms"},
    }}))
    registry.load.cache_clear()
    plan = plan_family(settings, "f2")
    assert [m.dst for m in plan.moves] == ["Ian/_superseded/terms-v5.docx"], "outside files stay outside the repo"
    assert plan.git_suggestions and "repo/_source/terms-v6.docx" in plan.git_suggestions[0]
