"""Word matching regressions without downloading or running the optional model."""
import numpy as np
import pytest

from vocalfix.analysis import lyrics
from vocalfix.app import server


def recognized(*words):
    return [lyrics.RecognizedWord(word, i + 0.1, i + 0.8, 0.9) for i, word in enumerate(words)]


def test_matches_hindi_scripts_and_english_in_order():
    pasted = lyrics.tokenize("मेरा, dil! aaj tumhare साथ है। Stay with me.")
    words, extras = lyrics.align_words(
        pasted, recognized("मेरा", "दिल", "आज", "तुम्हारे", "saath", "है", "stay", "with", "me"), "auto",
    )
    assert [word["status"] for word in words] == ["matched"] * len(pasted)
    assert [word["start"] for word in words] == [i + 0.1 for i in range(len(pasted))]
    assert extras == []


def test_keeps_changed_lyrics_and_ad_libs_for_review():
    words, extras = lyrics.align_words(
        lyrics.tokenize("Fly straight home"), recognized("Fly", "oh", "home"), "en",
    )
    assert [word["status"] for word in words] == ["matched", "unmatched", "matched"]
    assert "start" not in words[1]
    assert [word["heard"] for word in extras] == ["oh"]


def test_repeat_matches_are_ambiguous_only_if_the_occurrence_is_unclear():
    repeated = recognized("go", "go", "home")
    words, _ = lyrics.align_words(["go", "home"], repeated, "en")
    assert words[0] == {"status": "ambiguous"}
    assert words[1]["start"] == 2.1
    words, _ = lyrics.align_words(["go", "go", "home"], repeated, "en")
    assert [word["start"] for word in words] == [0.1, 1.1, 2.1]
    words, _ = lyrics.align_words(["go", "go"], recognized("go"), "en")
    assert words == [{"status": "ambiguous"}, {"status": "ambiguous"}]


def test_low_confidence_match_is_auditionable_and_labeled():
    words, _ = lyrics.align_words(["stay"], [lyrics.RecognizedWord("stay", 0.1, 0.6, 0.2)], "en")
    assert words[0]["status"] == "low_confidence"
    assert words[0]["start"] == 0.1


def test_lyrics_endpoint_returns_separate_take_and_reference_times(monkeypatch, tmp_path):
    session = server.Session("lyric-test", tmp_path, "take.wav")
    session.take = np.zeros(1)
    session.orig = np.zeros(2)
    monkeypatch.setitem(server.SESSIONS, session.sid, session)
    monkeypatch.setattr(lyrics.core, "MODELS", tmp_path)
    checkpoint = tmp_path / lyrics.CHECKPOINT
    checkpoint.parent.mkdir()

    with pytest.raises(server.HTTPException) as empty:
        server.align_lyrics(session.sid, server.LyricsReq(text=" ! "))
    assert empty.value.status_code == 400
    request = server.LyricsReq(text="dil", language="hi")
    with pytest.raises(server.HTTPException) as unavailable:
        server.align_lyrics(session.sid, request)
    assert unavailable.value.status_code == 503
    checkpoint.touch()

    def recognize(audio, sr, language):
        assert sr == server.SR
        assert language == "hi"
        return recognized("दिल") if audio is session.take else recognized("ओह", "दिल")

    monkeypatch.setattr(lyrics, "recognize", recognize)
    data = server.align_lyrics(session.sid, request)
    assert data["words"][0]["take"]["start"] == 0.1
    assert data["words"][0]["reference"]["start"] == 1.1
    assert data["extra_reference"][0]["heard"] == "ओह"


def test_short_hindi_aligns_the_supplied_words_directly(monkeypatch):
    audio = np.ones(16000, dtype=np.float32)
    expected = [{"status": "matched", "start": 0.1, "end": 0.8, "forced": True}]

    def force_window(words, samples, language):
        assert words == ["बिना"]
        assert language == "hi"
        np.testing.assert_array_equal(samples, audio)
        return expected

    def recognize(*args):
        pytest.fail("Short Devanagari lyrics should be aligned directly.")

    monkeypatch.setattr(lyrics, "_force_window", force_window)
    monkeypatch.setattr(lyrics, "recognize", recognize)
    result = lyrics.align(["बिना"], audio, None, 16000, "auto")
    assert result["words"] == [{"word": "बिना", "take": expected[0]}]
    assert result["extra_take"] == []


def test_pause_refinement_preserves_the_gap_between_words():
    from vocalfix.analysis.lyric_timing import refine_word_boundaries

    samples = np.ones(16000, dtype=np.float32)
    samples[6400:9600] = 0
    timings = [{"start": 0.1, "end": 0.46}, {"start": 0.46, "end": 0.8}]
    refine_word_boundaries(timings, samples, 16000, "hi")

    assert timings[0]["end"] == pytest.approx(0.4, abs=0.04)
    assert timings[1]["start"] == pytest.approx(0.6, abs=0.04)
    assert timings[0]["end"] < timings[1]["start"]


def test_leading_pause_moves_the_word_start_on_the_recording_clock():
    from vocalfix.analysis.lyric_timing import refine_word_boundaries

    samples = np.r_[np.zeros(8000), np.ones(8000)]
    timings = [{"start": 0.0, "end": 0.8}]
    refine_word_boundaries(timings, samples, 16000, "hi")

    assert timings[0]["start"] == pytest.approx(0.5, abs=0.04)
    assert timings[0]["end"] == 0.8


def test_word_timing_suggestions_remove_recording_offset_and_hold_adjacent_words():
    from vocalfix.analysis.lyric_timing import suggest_word_timing
    from vocalfix.render import stretch

    take_times = [0.4, 0.9, 1.4, 1.9, 2.4, 2.9, 3.4]
    reference_times = [0.1, 0.6, 0.98, 1.6, 2.1, 2.45, 3.1]
    words = [
        {"word": str(i), "take": {"status": "matched", "start": take},
         "reference": {"status": "low_confidence" if i == 5 else "matched", "start": ref}}
        for i, (take, ref) in enumerate(zip(take_times, reference_times))
    ]
    suggestions = suggest_word_timing(words, 4.0)

    assert suggestions == [{"index": 2, "word": "2", "start": 0.9, "end": 1.9,
                            "source": 1.4, "target": 1.28, "delta_ms": -120}]
    suggestion = suggestions[0]
    assert stretch.knots(suggestion["start"], suggestion["end"], [(suggestion["source"], suggestion["target"])]) == [
        (0.9, 0.9), (1.4, 1.28), (1.9, 1.9),
    ]
    words[1]["take"]["status"] = "unmatched"
    assert suggest_word_timing(words, 4.0) == []


def test_word_timing_suggestions_skip_large_or_cramped_moves():
    from vocalfix.analysis.lyric_timing import suggest_word_timing

    words = [{"word": str(i), "take": {"status": "matched", "start": take},
              "reference": {"status": "matched", "start": ref}}
             for i, (take, ref) in enumerate(zip([0.5, 1.0, 1.5, 1.65, 2.5], [0.5, 0.6, 1.62, 1.65, 2.5]))]
    assert suggest_word_timing(words, 3.0) == []
