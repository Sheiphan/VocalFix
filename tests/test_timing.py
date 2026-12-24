"""Timing anchors: the time map, the voiced-only WSOLA stretch, and timing edits in the render pipeline."""
from types import SimpleNamespace

import numpy as np
import pytest

from vocalfix.analysis.pitch import PitchTrack
from vocalfix.app import server
from vocalfix.render import stretch

SR = stretch.SR


def syllables():
    """Tone A, silence, a noise burst (consonant) into tone B, silence, tone C. Pitch 220 Hz where tones play."""
    n = 2 * SR
    t = np.arange(n) / SR
    rng = np.random.default_rng(0)
    y = np.zeros(n)
    tone = lambda a, b: (t >= a) & (t < b)                       # noqa: E731
    for a, b in [(0.2, 0.6), (0.84, 1.2), (1.5, 1.8)]:
        y[tone(a, b)] = 0.4 * np.sin(2 * np.pi * 220 * t[tone(a, b)])
    burst = tone(0.8, 0.84)
    y[burst] = 0.3 * rng.standard_normal(burst.sum())
    frames = np.arange(200) / 100
    f0 = np.where(((frames >= 0.2) & (frames < 0.6)) | ((frames >= 0.84) & (frames < 1.2)) | ((frames >= 1.5) & (frames < 1.8)), 220.0, 0.0)
    return y.astype(np.float32), f0


def first_loud(y, after, level=0.1):
    i = int(after * SR)
    return (i + int(np.argmax(np.abs(y[i:]) > level))) / SR


def test_knots_hold_the_ends_and_scale_with_timing_strength():
    assert stretch.knots(1.0, 2.0, [(1.4, 1.6)]) == [(1.0, 1.0), (1.4, 1.6), (2.0, 2.0)]
    half = stretch.knots(1.0, 2.0, [(1.4, 1.6)], amount=0.5)
    assert half[1] == pytest.approx((1.4, 1.5))
    assert stretch.knots(1.0, 2.0, [(0.5, 0.7), (1.5, 1.5)])[1:-1] == [(1.5, 1.5)]   # outside the range: ignored
    with pytest.raises(ValueError):
        stretch.knots(1.0, 2.0, [(1.3, 1.7), (1.5, 1.55)])                          # reversed order


def test_unmoved_audio_comes_back_unchanged():
    y, f0 = syllables()
    spans = [[(0.5, 0.5), (1.0, 1.0), (1.5, 1.5)]]
    bp = stretch.time_map(spans, y, f0, len(y) / SR)
    out = stretch.warp_audio(y, bp, spans)
    np.testing.assert_allclose(out, y, atol=1e-5)


def test_moving_a_consonant_later_keeps_it_whole_and_holds_the_neighbours():
    y, f0 = syllables()
    spans = [stretch.knots(0.65, 1.4, [(0.8, 0.9)])]
    bp = stretch.time_map(spans, y, f0, len(y) / SR)
    out = stretch.warp_audio(y, bp, spans, f0=f0)
    assert first_loud(out, 0.65) == pytest.approx(0.9, abs=0.012)          # the attack lands where it was dragged
    # the burst keeps its length: still noise for ~40 ms, then the tone
    assert stretch.forward(bp, 0.84) - stretch.forward(bp, 0.8) == pytest.approx(0.04, abs=0.011)
    a, b = int((0.65 - 0.06) * SR), int((1.4 + 0.06) * SR)
    np.testing.assert_array_equal(out[:a], y[:a])                          # neighbours untouched
    np.testing.assert_array_equal(out[b:], y[b:])
    seg = out[int(1.0 * SR):int(1.15 * SR)]                                # the shortened vowel keeps its pitch
    spectrum = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    assert abs(np.argmax(spectrum) * SR / len(seg) - 220) < 8


def test_the_change_goes_into_vowels_and_silence_not_consonants():
    y, f0 = syllables()
    bp = stretch.time_map([stretch.knots(0.65, 1.4, [(0.8, 0.9)])], y, f0, 2.0)
    before = stretch.forward(bp, 0.8) - stretch.forward(bp, 0.65)          # silence before the burst stretches
    assert before == pytest.approx(0.25, abs=0.005)


def test_pitch_tracks_move_with_the_audio():
    _, f0 = syllables()
    bp = (np.array([0.0, 0.65, 0.8, 1.4, 2.0]), np.array([0.0, 0.65, 0.9, 1.4, 2.0]))
    moved = stretch.warp_frames(f0, bp)
    onset = np.flatnonzero(moved[70:] > 0)[0] + 70
    assert abs(onset / 100 - stretch.forward(bp, 0.84)) <= 0.011
    assert set(np.unique(moved)) <= {0.0, 220.0}


@pytest.fixture
def session():
    y, f0 = syllables()
    n = len(f0)
    track = PitchTrack(times=np.arange(n) / 100, f0=f0, conf=np.ones(n), f0_swift=f0.copy(), uncertain=np.zeros(n, bool))
    return SimpleNamespace(source="vocal", take=y, an=SimpleNamespace(track=track, notes=[]), orig=None)


def test_a_timing_only_edit_re_times_without_a_pitch_render(session, monkeypatch):
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda *a: (_ for _ in ()).throw(AssertionError("no pitch render"))})
    edit = server.Edit(id="t", start=0.65, end=1.4, method="timing", anchors=[(0.8, 0.9)])
    r = server._render_full(session, [edit])
    assert r["timed"] == [(0.65, 1.4)] and r["rendered"] == [] and r["regions"] == [(0.65, 1.4)]
    assert first_loud(r["out"], 0.65) == pytest.approx(0.9, abs=0.012)
    onset = np.flatnonzero(r["track"].f0[70:] > 0)[0] + 70                # the editor's "sung" line moves too
    assert onset / 100 == pytest.approx(0.95, abs=0.02)


def test_pitch_fixes_follow_their_syllable(session, monkeypatch):
    calls = []

    def renderer(audio, times, f0_new, a, b):
        calls.append((a / SR, b / SR))
        return audio[a:b]

    monkeypatch.setattr(server, "RENDERERS", {"hifigan": renderer})
    monkeypatch.setattr(server, "_edit_f0", lambda s, e: np.where(s.an.track.f0 > 0, 230.0, 0.0))
    edit = server.Edit(id="t", start=0.65, end=1.4, method="auto", anchors=[(0.8, 0.9)], timing=0.5)
    r = server._render_full(session, [edit])
    assert r["rendered"] == [(0.65, 1.4)]                                  # the edit's ends hold, so its region does
    assert len(calls) == 1
    voiced = np.flatnonzero(r["f0"][70:140] > 0) + 70
    assert voiced[0] / 100 == pytest.approx(0.89, abs=0.02)                 # half-way: 50 ms later, not 100
    assert np.allclose(r["f0"][voiced], 230.0)


def test_overlapping_timing_edits_and_crossed_anchors(session):
    a = server.Edit(id="a", start=0.1, end=1.0, method="timing", anchors=[(0.3, 0.35), (0.8, 0.85)])
    b = server.Edit(id="b", start=0.7, end=1.4, method="timing", anchors=[(0.9, 0.95)])
    spans = server._timing_spans([a, b], 2.0)
    assert spans[0][-1] == (0.7, 0.7) and (0.8, 0.85) not in spans[0]      # cut where the later edit begins
    assert spans[1][0] == (0.7, 0.7)
    bad = server.Edit(id="c", start=0.1, end=1.0, method="timing", anchors=[(0.3, 0.6), (0.5, 0.55)])
    with pytest.raises(server.HTTPException):
        server._render_full(session, [bad])


def test_backing_beats_give_the_click_and_the_grid(tmp_path):
    import soundfile as sf
    sr, bpm = 44100, 96
    y = np.zeros(8 * sr)
    for b in np.arange(0.1, 8, 60 / bpm):
        i, n = int(b * sr), int(0.05 * sr)
        y[i:i + n] += np.exp(-np.arange(n) / (0.01 * sr)) * np.sin(2 * np.pi * 80 * np.arange(n) / sr)
    sf.write(tmp_path / "backing.wav", y, sr)
    found = server._beats(tmp_path / "backing.wav", duration=6.0)
    assert abs(found["tempo"] - bpm) < 3
    assert np.allclose(np.diff(found["beats"]), 60 / bpm, atol=0.03)
    assert found["beats"][-1] <= 7.0 and found["beats"][0] < 0.2


def test_checks_belong_to_a_pitch_fix_never_to_a_timing_only_one():
    pitch = server.Edit(id="p", start=1.6, end=2.7, method="auto")
    timing = server.Edit(id="t", start=1.7, end=4.1, method="timing", anchors=[(3.5, 3.6)])
    assert server._owner([pitch, timing], 1.8) == "p"
    assert server._owner([pitch, timing], 3.0) is None
