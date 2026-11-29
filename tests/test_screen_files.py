"""The page's file links: one per file, cited first, a one-line 'about', and the 'read 2' command."""
from jarvis.actions import parse_open, parse_read
from jarvis.answer import Answer, Source, about, readable, screen_files
from jarvis.search.retrieve import Hit


def hit(rel, text="x", heading=""):
    return Hit(rel, title=rel, heading=heading, page=None, text=text, score=1.0, authority="", era="")


def test_one_link_per_file_cited_first_in_rank_order():
    sources = [Source(1, hit("a.md"), ""), Source(2, hit("b.md"), ""), Source(3, hit("a.md"), ""), Source(4, hit("c.md"), "")]
    answer = Answer("q", "t [4] [2]", sources, [4, 2], None)
    assert [s.hit.rel for s in screen_files(answer)] == ["b.md", "c.md", "a.md"]


def test_about_is_one_clean_sentence():
    text = "## Fees\n\n**Commission** is charged at 5% on every sale. It is paid monthly by direct debit."
    assert about(hit("a.md", text)) == "Commission is charged at 5% on every sale."
    long = "word " * 80
    assert len(about(hit("a.md", long))) <= 141
    assert about(hit("a.md", '<table><tr><td>1</td></tr></table>', "Tier > Rates")) == "Rates"


def test_readable_skips_markup_and_redacts():
    text = "<table><tr><td>x</td></tr></table>\n| a | b |\nThe password: hunter2secret is on file."
    out = readable(hit("a.md", text))
    assert "table" not in out and "|" not in out and "hunter2secret" not in out


def test_read_commands():
    assert parse_read("read it") == (None,)
    assert parse_read("read number two") == (2,)
    assert parse_read("can you read 3 aloud please") == (3,)
    assert parse_read("read me the first one") == (1,)
    assert parse_read("read the contract and tell me the fee") is None
    assert parse_open("open file 2") == (2, False)


def test_versions_fold_under_one_numbered_link():
    old = Hit("v1.docx", "Agreement v1", "", None, "x", 1.0, "", "", status="near-copy", superseded_by="signed.pdf", family="f1")
    older = Hit("v0.docx", "Agreement v0", "", None, "x", 1.0, "", "", status="superseded", superseded_by="signed.pdf", family="f1")
    other = hit("other.md")
    answer = Answer("q", "t", [Source(1, old, ""), Source(2, other, ""), Source(3, older, "")], [1], None)
    files = screen_files(answer)
    assert [f.hit.rel for f in files] == ["v1.docx", "other.md"], "the family takes one number"
    assert [v.hit.rel for v in files[0].versions] == ["v0.docx"]
    assert files[0].current == "signed.pdf", "an older version points to the current one"
    assert files[1].current == "" and files[1].versions == []


def test_focus_commands():
    from jarvis.actions import parse_focus
    assert parse_focus("focus on 2") == (2,)
    assert parse_focus("let's focus on the first one") == (1,)
    assert parse_focus("ask about number three") == (3,)
    assert parse_focus("focus on growth this year") is None


def test_summary_cleaning_and_who_owns_it():
    from types import SimpleNamespace

    from jarvis.summaries import _needs_summary, clean
    assert clean('"Summary: Signed agreement with BNX covering commission. It also lists fees."') == "Signed agreement with BNX covering commission."
    assert len(clean("word " * 100)) <= 161
    assert "hunter2secret" not in clean("Login notes, password: hunter2secret for the portal.")
    person = SimpleNamespace(metadata={"summary": "Written by Adam."})
    stale = SimpleNamespace(metadata={"summary": "Old.", "summary_by": "jarvis", "summary_sha256": "aaa"})
    fresh = SimpleNamespace(metadata={"summary": "New.", "summary_by": "jarvis", "summary_sha256": "bbb"})
    assert not _needs_summary(person, "bbb"), "a person's summary is never replaced"
    assert _needs_summary(stale, "bbb") and not _needs_summary(fresh, "bbb")
    assert _needs_summary(SimpleNamespace(metadata={}), "bbb")
