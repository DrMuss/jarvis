from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.ingest.chunker import chunk_markdown
from jarvis.ingest.walker import ForbiddenFolderError, classify, markdown_twin, walk


def make(root: Path, rel: str, text: str = "hello world " * 10) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_classify_rules(tmp_path):
    s = Settings(root=tmp_path)
    assert classify(Path("a/Terms.docx"), "a/Terms.docx", s) == ("content", "")
    assert classify(Path("logo.png"), "logo.png", s) == ("name_only", "")
    assert classify(Path("server.pem"), "server.pem", s)[1] == "credential safety net"
    assert classify(Path("emailsandpwds"), "emailsandpwds", s)[1] == "credential safety net"
    assert classify(Path("Codecommit_credentials.csv"), "x", s)[1] == "credential safety net"
    assert classify(Path("credentials.md"), "x", s) == ("content", "")          # a person's credentials
    assert classify(Path("blog_secret_reserve.md"), "x", s) == ("content", "")  # a word in a title
    assert classify(Path("old-terms.doc"), "x", s) == ("content", "")
    assert classify(Path("~$Terms.docx"), "~$Terms.docx", s)[0] == "skip"
    assert classify(Path("bundle.js.map"), "bundle.js.map", s)[0] == "skip"


def test_walk_skips_tooling_backups_and_jarvis_dir(tmp_path):
    make(tmp_path, "Legal/terms.md")
    make(tmp_path, "app/node_modules/pkg/readme.md")
    make(tmp_path, "silvatree-backups/old.md")
    make(tmp_path, "_tidy-archive-2026-06-15/x.md")
    make(tmp_path, "_jarvis/library/Legal/x.docx.md")
    rels = {e.rel for e in walk(Settings(root=tmp_path)) if e.kind != "skip"}
    assert rels == {"Legal/terms.md"}


def test_forbidden_folder_refuses(tmp_path):
    make(tmp_path, "Docs/a.md")
    make(tmp_path, "_SECURITY-DO-NOT-SHARE/keys.txt")
    with pytest.raises(ForbiddenFolderError):
        list(walk(Settings(root=tmp_path)))
    # a sub-folder that doesn't contain it is fine
    assert [e.rel for e in walk(Settings(root=tmp_path), subdir="Docs")] == ["Docs/a.md"]


def test_markdown_twin(tmp_path):
    make(tmp_path, "silvatree-docs/company/legal/fees/fee-schedule.md")
    make(tmp_path, "silvatree-docs/_source/company/legal/fees/fee-schedule.docx")
    make(tmp_path, "silvatree-docs/_source/company/legal/fees/orphan.docx")
    assert markdown_twin("silvatree-docs/_source/company/legal/fees/fee-schedule.docx", tmp_path) == "silvatree-docs/company/legal/fees/fee-schedule.md"
    assert markdown_twin("silvatree-docs/_source/company/legal/fees/orphan.docx", tmp_path) is None
    assert markdown_twin("Legal/fee-schedule.docx", tmp_path) is None


def test_chunker_headings_pages_and_tables():
    table = "| Name | Fee |\n| --- | --- |\n" + "\n".join(f"| Member {i} | £{i} |" for i in range(400))
    text = "# Fees\n\n## Joining Fee\n\n2% of TAE.\n\n<!-- page 2 -->\n\n## Table\n\n" + table
    chunks = chunk_markdown(text, target=800, overlap=100)
    assert chunks[0].heading == "Fees > Joining Fee" and "2% of TAE" in chunks[0].text
    table_chunks = [c for c in chunks if "Member" in c.text]
    assert len(table_chunks) > 3
    assert all(c.page == 2 for c in table_chunks)
    assert all(c.text.startswith("| Name | Fee |") for c in table_chunks), "every table piece repeats the header"
    assert all(len(c.text) <= 900 for c in chunks)


def test_lenient_frontmatter_with_wikilinks(tmp_path):
    from jarvis.ingest.parsers import parse
    note = tmp_path / "monthly_subscription.md"
    note.write_text("---\ntitle: Monthly Subscription\nsource: fee_schedule_v7.1.md (Sections 2.2)\nauthority: silvatree_canonical\n"
                    "last_reviewed: 2026-05-27\nrelated: [[spr_mechanism]], [[tae_concept]]\n---\n# Monthly Subscription\n\nPlatform fee.\n")
    parsed = parse(note, 10000)
    assert parsed.meta["authority"] == "silvatree_canonical"
    assert parsed.meta["source"].startswith("fee_schedule_v7.1.md")
    assert str(parsed.meta["last_reviewed"]).startswith("2026-05-27")
    assert parsed.meta["related"] == ["spr_mechanism", "tae_concept"]
    assert parsed.title == "Monthly Subscription" and "Platform fee." in parsed.text
