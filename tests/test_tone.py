"""Per-note EQ and overtone levels."""
import time

import numpy as np
import pytest

from test_note_session import client  # noqa: F401 - fixture
from test_notetools import shaped, take  # noqa: F401 - fixture
from test_together import song  # noqa: F401 - fixture
from vocalfix import notetools
from vocalfix.app import server

SR = server.SR


def voice(f0=200, seconds=3.4, count=30):
    t = np.arange(int(seconds * SR)) / SR
    return sum(np.sin(2 * np.pi * k * f0 * t + k) / 60 for k in range(1, count + 1)).astype(np.float32)


def level(x, hz, a, b):
    part = np.asarray(x[int(a * SR):int(b * SR)], dtype=float) * np.hanning(int(b * SR) - int(a * SR))
    at = round(hz * len(part) / SR)
    return 20 * np.log10(np.abs(np.fft.rfft(part))[at - 2:at + 3].max())


def flat(take, f0=200):  # noqa: F811
    take.take = voice(f0)
    take.an.track.f0[:] = f0
    return take


def test_eq_changes_its_band_on_its_note_only(take):  # noqa: F811
    flat(take)
    out = server._render_full(take, [shaped({"1": {"eq_6": 12}})])["out"]
    change = lambda hz, a, b: level(out, hz, a, b) - level(take.take, hz, a, b)      # noqa: E731
    assert change(2400, 1.2, 1.8) == pytest.approx(12, abs=.8) and change(200, 1.2, 1.8) == pytest.approx(0, abs=.1)
    np.testing.assert_array_equal(out[:int(.8 * SR)], take.take[:int(.8 * SR)])
    np.testing.assert_array_equal(out[int(2.3 * SR):], take.take[int(2.3 * SR):])


def test_each_overtone_moves_alone_and_strength_scales_it(take):  # noqa: F811
    flat(take)
    edit = shaped({"1": {"over_3": -18, "over_9": 6}}).model_copy(update={"strength": .5})
    out = server._render_full(take, [edit])["out"]
    change = [level(out, 200 * k, 1.2, 1.8) - level(take.take, 200 * k, 1.2, 1.8) for k in range(1, 13)]
    assert change == pytest.approx([0, 0, -9, 0, 0, 0, 0, 0, 3, 3, 3, 3], abs=.5)


def test_low_voice_overtones_follow_the_pitch(take):  # noqa: F811
    flat(take, 90)
    out = server._render_full(take, [shaped({"1": {"over_2": 12}})])["out"]
    change = [level(out, 90 * k, 1.2, 1.8) - level(take.take, 90 * k, 1.2, 1.8) for k in range(1, 5)]
    assert change == pytest.approx([0, 12, 0, 0], abs=1.5)


def test_overtones_leave_unvoiced_sound_alone():
    x = np.random.default_rng(1).normal(0, .1, SR).astype(np.float32)
    rows = lambda n, v: lambda t: np.full((n, len(t)), float(v))      # noqa: E731
    y = notetools.shape_tone(x, rows(8, 0), rows(9, 12), lambda t: np.zeros(len(t)))
    np.testing.assert_allclose(y, x, atol=1e-5)


def test_profile_names_the_loud_band_and_overtone():
    note = [notetools.notesmod.Note(0., 1., 57, centre=5700.)]
    t = np.arange(SR) / SR
    x = (.02 * np.sin(2 * np.pi * 220 * t) + .3 * np.sin(2 * np.pi * 660 * t)).astype(np.float32)
    p = notetools.tone_profile(x, note, np.full(100, 220.))
    assert np.argmax(p["bands"]) == 3 and np.argmax(p["overtones"]) == 2 and len(p["hz"]) == len(p["db"])
    assert p["overtones"][2] - p["overtones"][0] == pytest.approx(20 * np.log10(15), abs=1)
    assert notetools.tone_profile(x, [], np.full(100, 220.)) is None


def test_long_take_stays_quick(take):  # noqa: F811
    x = np.tile(voice(), 18)
    row = lambda n: lambda t: np.full((n, len(t)), 3.0)      # noqa: E731
    start = time.time()
    y = notetools.shape_tone(x, row(8), row(9), lambda t: np.full(len(t), 200.0))
    assert len(y) == len(x) and time.time() - start < 6


def test_tone_is_saved_measured_and_shared_across_tracks(song):  # noqa: F811
    root = f"/api/session/{song.sid}"
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"0": {"eq_2": 4.5, "over_1": -3}}}
    assert song.post(root + "/render", json={"edits": [edit], "review": True}).status_code == 200
    assert song.post(root + "/render", json={"edits": [{**edit, "shapes": {"0": {"eq_2": 99}}}]}).status_code == 422
    assert song.post(f"/api/desktop/session/{song.sid}/save", json={"edits": [edit]}).status_code == 200
    server.SESSIONS.clear()
    kept = song.post("/api/desktop/resume", json={}).json()["edits"][0]["shapes"]["0"]
    assert (kept["eq_2"], kept["over_1"], kept["eq_1"]) == (4.5, -3, 0)
    both = song.post(root + "/tone", json={"tracks": {song.sid: [0], song.a: [1]}}).json()
    assert len(both["chosen"]["bands"]) == 8 and len(both["rest"]["overtones"]) == 9
    assert song.post(root + "/tone", json={"tracks": {song.sid: [0, 1]}}).json()["rest"] is None
    done = song.post(root + "/together", json={"tracks": {song.a: [1]}, "set": {"eq_7": 6}}).json()
    assert server._accepted(server.APP_DIR / song.a)[0].shapes["1"].eq_7 == 6
    assert song.post(root + "/together/undo", json=done).status_code == 200 and not server._accepted(server.APP_DIR / song.a)
