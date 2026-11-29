"""End-to-end on a throwaway folder: needs the local Ollama server with bge-m3."""
from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.index.indexer import run_index
from jarvis.search.retrieve import search


@pytest.fixture
def settings(tmp_path, monkeypatch):
    import jarvis.config as config
    monkeypatch.setattr(config, "APP_SUPPORT", tmp_path / "appsupport")
    root = tmp_path / "company"
    (root / "Legal").mkdir(parents=True)
    (root / "Legal/spr.md").write_text("---\ntitle: SPR mechanism\nauthority: silvatree_canonical\n---\n# Silva Purchase Requests\n\nAn SPR enters a three-stage matching workflow: internal, standby list, external prospecting.\n")
    (root / "Legal/bbx.md").write_text("# BBX rules\n\nOverdue fees accrue interest at 2% above HSBC base rate per calendar month.\n")
    (root / "Legal/copy-of-bbx.md").write_text((root / "Legal/bbx.md").read_text())
    (root / "logo.png").write_bytes(b"\x89PNG fake")
    return Settings(root=root, workers=2)


def test_index_search_and_incremental(settings):
    first = run_index(settings)
    assert first.by_kind["content"] == 3 and first.by_kind["name_only"] == 1
    assert first.duplicate_groups == 1 and first.redundant_copies == 1
    assert first.chunks_written >= 3 and not first.failed

    hits = search(settings, "BBX interest above HSBC base rate on overdue fees", k=3)
    assert hits[0].rel in {"Legal/bbx.md", "Legal/copy-of-bbx.md"}
    hits = search(settings, "how does a purchase request get matched", k=3)
    assert hits[0].rel == "Legal/spr.md" and hits[0].authority == "silvatree_canonical"

    second = run_index(settings)
    assert second.hashed == 0 and second.docs_parsed == 0 and second.chunks_written == 0

    (settings.root / "Legal/spr.md").unlink()
    third = run_index(settings)
    assert third.docs_removed == 1
    assert all(h.rel != "Legal/spr.md" for h in search(settings, "purchase request matching", k=5))
