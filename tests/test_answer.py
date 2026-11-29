"""Phase 2 pieces that don't need the brain: persona budget, labels, citations, filters, open commands, redaction."""
from jarvis.actions import parse_open
from jarvis.answer import Source, build_messages, label_for, parse_citations, redact, strip_citations
from jarvis.brain.persona import PERSONA, word_count
from jarvis.search.planner import SMALL_TALK, parse_filters
from jarvis.search.retrieve import Hit


def hit(rel, **kw):
    base = dict(title="T", heading="", page=None, text="x", score=1.0, authority="", era="")
    base.update(kw)
    return Hit(rel, **base)


def test_persona_is_lean_and_first():
    assert word_count(PERSONA) < 300
    msgs = build_messages("q?", [Source(1, hit("a.md"), "Silvatree")], [{"role": "user", "content": "earlier"}])
    assert msgs[0] == {"role": "system", "content": PERSONA}, "stable prefix first, every turn"
    assert msgs[-1]["content"].startswith("SOURCES:") and msgs[-1]["content"].endswith("QUESTION: q?")


def test_sir_only_on_the_first_turn():
    from jarvis.brain.persona import greeting
    first = build_messages("q?", [], [])
    later = build_messages("q?", [], [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "a"}])
    assert first[0] == later[0], "the persona (cached prefix) is identical on every turn"
    assert "FIRST TURN" in first[-1]["content"] and "FIRST TURN" not in later[-1]["content"]
    assert "sir" in greeting()


def test_labels():
    versions = {"old.docx": {"status": "superseded", "superseded_by": "x/new.md", "version": "6.7"},
                "new.md": {"status": "canonical", "version": "7.1"},
                "note.md": {"status": "derived-from-superseded", "based_on_superseded": ["fee_v7.1.md (now superseded by fee.md)"]}}
    assert "SUPERSEDED by new.md" in label_for(hit("old.docx"), versions)
    assert "LATEST VERSION" in label_for(hit("new.md"), versions)
    assert "OUT-OF-DATE SOURCE" in label_for(hit("note.md"), versions)
    assert label_for(hit("kb/bbx/rules.md", era="bbx"), {}).startswith("REFERENCE: BBX")
    assert "OFFICIAL" in label_for(hit("silvatree-docs/company/legal/fees/fee-schedule.md"), {})


def test_citations():
    assert parse_citations("Fee is £20 [3]. Also [1, 2] and [9].", 4) == [3, 1, 2]
    assert strip_citations("Fee is £20 [3]. Also [1, 2].") == "Fee is £20. Also."


def test_filters_and_small_talk():
    folder, exts, cleaned = parse_filters("what invoices are in the Finances folder, spreadsheets only", ["Finances", "Legal-and-Terms"])
    assert folder == "Finances" and ".xlsx" in exts and "spreadsheet" not in cleaned
    assert parse_filters("anything in the legal and terms folder", ["Legal-and-Terms"])[0] == "Legal-and-Terms"
    assert SMALL_TALK.match("Good morning Jarvis") and not SMALL_TALK.match("good morning, what is the joining fee for a £25k TAE member?")


def test_open_commands():
    assert parse_open("open it") == (None, False)
    assert parse_open("open number two") == (2, False)
    assert parse_open("show 3 in finder") == (3, True)
    assert parse_open("open the first one") == (1, False)
    assert parse_open("open the fee schedule please") is None


def test_redaction():
    text = "Login with email: sandbox@x.co Password = s3cretPass99 and apikey='sl_abcdefghijklmnopqrstuvwxyz12'"
    out = redact(text)
    assert "s3cretPass99" not in out and "sl_abcdefghijklmnopqrstuvwxyz12" not in out and "[redacted]" in out
    assert redact("The password policy requires 12 characters.") == "The password policy requires 12 characters."
