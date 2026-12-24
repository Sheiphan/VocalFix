"""Editing notes on several tracks at once: each track keeps its own fixes, and one undo takes them all back."""
import numpy as np
import pytest

from test_arrange import TEMPO, post
from test_note_session import client  # noqa: F401 - fixture
from test_tracks import SR, add
from vocalfix.app import server


@pytest.fixture
def song(client):  # noqa: F811
    y = .2 * np.sin(np.arange(2 * SR) * .02)
    client.a, client.b = (add(client, name=n, y=y, sid=client.sid)["sid"] for n in ("Double", "High"))
    return client


def saved(sid):
    return {e.method: e for e in server._accepted(server.APP_DIR / sid)}


def heard(c, sid):
    return {n["i"]: n for n in c.get(f"/api/session/{c.sid}/tracks/{sid}").json()["notes"]}


def test_a_move_adds_to_each_tracks_own_settings_and_undoes(song):
    own = {"id": "note-shape", "start": 1, "end": 2, "method": "notes", "strength": .5, "shapes": {"1": {"pitch": 40, "gain_db": -3}}}
    song.post(f"/api/desktop/session/{song.a}/save", json={"edits": [own, {"id": "x", "start": .1, "end": .4}]})
    was = heard(song, song.a)
    by = {song.a: {"1": {"pitch": 100, "dt_start": .1}}, song.b: {"0": {"pitch": 100}, "1": {"pitch": 100}}}
    done = post(song, "together", {"tracks": {song.a: [1], song.b: [0, 1]}, "by": by})
    shape = saved(song.a)["notes"].shapes["1"]
    assert (shape.pitch, shape.dt_start, shape.gain_db) == (240, .2, -3) and set(saved(song.a)) == {"notes", "auto"}       # strength 0.5 still moves it all the way
    now = heard(song, song.a)
    assert now[1]["cents"] - was[1]["cents"] == pytest.approx(100, abs=.1) and now[1]["start"] - was[1]["start"] == pytest.approx(.1, abs=.002)
    assert heard(song, song.b)[0]["cents"] == pytest.approx(5840) and now[1]["shape"]["gain_db"] == -3 and was[0]["shape"] is None
    post(song, "together/undo", done)
    assert saved(song.a)["notes"].shapes["1"].pitch == 40 and not saved(song.b)
    assert heard(song, song.a) == was


def test_group_pitch_can_move_an_existing_drawn_line(song):
    draw = {"id": "draw", "start": 0, "end": 1, "method": "curve", "strength": 1,
            "curves": [[[.1, 5610], [.9, 5630]]]}
    song.post(f"/api/desktop/session/{song.a}/save", json={"edits": [draw]})
    was = heard(song, song.a)[0]["cents"]
    done = post(song, "together", {"tracks": {song.a: [0]}, "by": {song.a: {"0": {"pitch": 100}}}})
    assert heard(song, song.a)[0]["cents"] - was == pytest.approx(100, abs=.1)
    post(song, "together/undo", done)
    assert heard(song, song.a)[0]["cents"] == was


def test_undo_does_not_overwrite_newer_fixes(song):
    done = post(song, "together", {"tracks": {song.a: [0], song.b: [0]}, "set": {"gain_db": -6}})
    assert saved(song.b)["notes"].shapes["0"].gain_db == -6
    fixes = [e.model_dump() for e in server._accepted(server.APP_DIR / song.a)]
    song.post(f"/api/desktop/session/{song.a}/save", json={"edits": [*fixes, {"id": "new", "start": .1, "end": .4}]})
    assert "Double has newer fixes" in post(song, "together/undo", done, status=400)["detail"]
    assert saved(song.b)["notes"].shapes["0"].gain_db == -6                  # and nothing was half undone


def test_nothing_is_saved_when_one_track_cannot_take_it(song):
    by = {song.a: {"0": {"pitch": 100}}, song.b: {"0": {"pitch": 9000}}}
    assert post(song, "together", {"tracks": {song.a: [0], song.b: [0]}, "by": by}, status=400)["detail"].startswith("High:")
    assert not saved(song.a) and not saved(song.b)
    post(song, "together", {"tracks": {song.sid: [0]}, "set": {"mute": True}}, status=400)
    post(song, "together", {"tracks": {song.a: [0]}}, status=400)


def test_macros_run_on_each_track(song):
    post(song, "song", {**TEMPO, "first": .1})
    macro = {"kind": "quantize", "ids": [], "strength": 1, "division": 1, "track": song.a}         # named, but not followed
    post(song, "together", {"tracks": {song.a: [0, 1], song.b: [1]}, "macro": macro})
    onset = heard(song, song.a)[1]["onset"]
    assert min(abs(onset - b) for b in np.arange(.1, 2.2, .5)) < .02 and "1" in saved(song.b)["notes"].shapes
    done = post(song, "together", {"tracks": {song.a: [0]}, "macro": {"kind": "harmony", "ids": [], "track": song.a, "steps": 2}})
    assert done["tracks"] == {}                                             # it can't follow itself
    post(song, "together", {"tracks": {song.b: [0]}, "set": {"gain_db": 0, "dt_start": 0, "dt_end": 0}})
    assert "0" not in saved(song.b)["notes"].shapes


def test_correct_pitch_leaves_out_what_it_should(song):
    server._save_json(server.APP_DIR / song.b / "protected.json", [{"start": 1.2, "end": 1.4}])
    center = {"id": "c", "start": 0, "end": 2, "method": "center", "strength": 1, "drift": 1, "centering": {"notes": [], "grid": "chromatic"}}
    tracks = {song.a: [0, 1], song.b: [0, 1]}
    post(song, "together", {"tracks": tracks, "center": center})
    assert saved(song.a)["center"].centering.notes == [0, 1] and saved(song.b)["center"].centering.notes == [0]
    assert heard(song, song.a)[0]["cents"] == pytest.approx(5700, abs=1)
    post(song, "together", {"tracks": {song.a: [1]}, "center": {**center, "strength": .5}})
    passes = [e for e in server._accepted(server.APP_DIR / song.a) if e.method == "center"]
    assert [(e.strength, e.centering.notes) for e in passes] == [(1, [0]), (.5, [1])]
