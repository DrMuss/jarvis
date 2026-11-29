"""Voice text: normalisation, sentence-safe chunking, streaming packer. No audio is played."""
from jarvis.voice.speech_text import CHUNK_CHARS, StreamPacker, pack, sentences, speakable


def test_speakable():
    s = speakable("The fee is £20 [3]. **SILVA** under the T&Cs v7.3 — email info@silvatree.co, e.g. today.")
    assert "[3]" not in s and "**" not in s
    assert "Silva" in s and "SILVA" not in s
    assert "terms and conditions" in s and "version 7 point 3" in s
    assert "info at silvatree dot co" in s and "for example" in s


def test_sentences_respect_numbers_and_abbreviations():
    parts = sentences("Clause 50.4 gives 10 days. The fee is £3.50 per item. Dr Jones agreed. Done!")
    assert parts == ["Clause 50.4 gives 10 days.", "The fee is £3.50 per item.", "Dr Jones agreed.", "Done!"]


def test_pack_never_splits_a_sentence():
    text = ("One would hope so, sir. The joining fee is two percent of declared TAE. "
            "It has a minimum of two hundred pounds and a maximum of six thousand. It is paid once.")
    chunks = pack(sentences(text))
    assert " ".join(chunks) == text
    for chunk in chunks:
        assert chunk.endswith((".", "!", "?")), "every chunk ends on a sentence boundary"


def test_stream_packer_matches_batch_and_never_ships_a_short_first_chunk():
    answer = ("It appears you are inquiring about the cost of entry, sir [1]. The joining fee is 2% of the member's "
              "declared TAE [6]. This fee is subject to a minimum of £200 and a maximum of £6,000 [6]. Silvatree "
              "does not use membership tiers; instead the fee is scaled by throughput [5, 6].")
    packer, streamed = StreamPacker(), []
    for i in range(0, len(answer), 7):          # tokens arrive in small pieces, splitting "[6]" etc.
        streamed += packer.feed(answer[i:i + 7])
    streamed += packer.flush()
    assert " ".join(streamed) == " ".join(pack(sentences(speakable(answer))))
    assert len(streamed[0]) >= CHUNK_CHARS - 60 or len(streamed) == 1, "first chunk is not cut short to start sooner"
    assert all("[" not in c for c in streamed)


def test_first_whole_sentence_mode_never_splits_and_covers_everything():
    from jarvis.voice.speech_text import FIRST_CHUNK_MIN
    answer = ("One would think a simple figure would be easier to locate, sir [1]. The monthly Platform Fee is £20 per "
              "month [2]. This base fee is identical for every member and covers the directory listing [2, 4].")
    packer, out = StreamPacker(first_chunk_min=FIRST_CHUNK_MIN), []
    for i in range(0, len(answer), 5):
        out += packer.feed(answer[i:i + 5])
    out += packer.flush()
    assert out[0] == "One would think a simple figure would be easier to locate, sir."
    assert " ".join(out) == speakable(answer)
    assert all(c.endswith((".", "!", "?")) for c in out)


def test_muted_speaker_times_without_sound(tmp_path):
    """The mute law: a muted Speaker never opens an audio device but still reports real timings."""
    import numpy as np
    from jarvis.voice.tts import SAMPLE_RATE, Speaker

    class FakeVoice:
        def synth(self, text):
            return np.full(int(0.3 * SAMPLE_RATE), 0.1, dtype=np.float32)

    speaker = Speaker(FakeVoice(), mute=True)
    for chunk in ["First sentence.", "Second sentence.", "Third."]:
        speaker.say(chunk)
    stats = speaker.finish()
    assert speaker._stream is None, "no output stream was ever opened"
    assert stats.chunks == 3 and stats.first_audio_at is not None and stats.underruns == 0
