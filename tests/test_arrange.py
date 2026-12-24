"""Longer, shorter and re-timed takes: everything that belongs to a sound moves with it, and undo brings it back."""
import io
import json
import zipfile

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from test_tracks import add, wav
from vocalfix import arrange, notetools, song
from vocalfix.analysis import key
from vocalfix.analysis.notes import Note
from vocalfix.app import server

SR = server.SR
TEMPO = {"source": "tempo", "tempo": 120, "first": 0, "meter": 4, "downbeat": 0, "changes": [], "chords": []}


def post(c, path, body, sid=None, status=200):
    r = c.post(f"/api/session/{sid or c.sid}/{path}", json=body)
    assert r.status_code == status, r.text
    return r.json()


def take(c, sid=None):
    return sf.read(io.BytesIO(c.get(f"/api/session/{sid or c.sid}/audio/take.wav").content))[0]


def spans(d):
    return [(n["i"], round(n["start"], 3), round(n["end"], 3)) for n in d["notes"]]


def test_steps_move_sounds_and_leave_silence():
    step = arrange.insert(4, 1.02, 2, [(0, 1, 0), (1, 2, 1)])
    assert step["pieces"][0][0][-1] == 1                                    # gives way to the note it would clip
    assert arrange.forward(step, 1) == 3 and arrange.forward(step, 1, end=True) == 1
    assert arrange.place(step, 1.02) == pytest.approx(3.02)
    y = np.arange(4 * SR, dtype=float)
    out = arrange.audio(step, y, np.zeros(400))
    assert len(out) == 6 * SR and not out[int(1.01 * SR):int(2.99 * SR)].any()
    np.testing.assert_array_equal(out[int(3.1 * SR):], y[int(1.1 * SR):])
    cut = arrange.remove(4, 1, 2)
    assert cut["length"] == 3 and arrange.span(cut, 1.2, 1.8) is None and arrange.span(cut, 0.5, 2.5) == (0.5, 1.5)
    back = arrange.undone(step)
    assert arrange.forward(back, arrange.forward(step, 3.3)) == pytest.approx(3.3)
    with pytest.raises(ValueError):
        arrange.room(3599, 10)


def test_a_cut_goes_by_what_is_heard():
    at = lambda *notes: arrange.insert(4, 2, 1, notes)["pieces"][0][0][-1]       # noqa: E731
    assert at((1, 1.5, 1), (2.3, 3, 2.3)) == 2                              # nothing near it
    assert at((1, 1.5, 1), (2.03, 3, 2.03)) == pytest.approx(1.95)          # the consonant goes with its note
    assert at((1, 1.7, 1), (1.8, 3, 1.97)) == pytest.approx(1.72)           # moved onto the beat by a fix, so it is after
    assert at((1, 2.5, 1), (2.5, 3, 2.5)) == 2.5                            # a held note stays whole
    fix = {"method": "notes", "start": 1, "end": 3, "shapes": {"1": {"dt_start": -.05}}}
    moved = arrange.edit(arrange.insert(4, 2, 1, [(2, 3, 1.95)]), fix, {1: 2})
    assert moved["shapes"]["1"]["dt_start"] == -.05                         # and is never stretched across the silence


def test_a_new_tempo_lands_each_note_and_keeps_consonants_short():
    rng, n = np.random.default_rng(0), 4 * SR
    y, f0 = np.zeros(n), np.zeros(400)
    starts = [.5, 1.5, 2.5]
    for t in starts:
        y[int(t * SR) - int(.1 * SR):int(t * SR)] = .2 * rng.standard_normal(int(.1 * SR))
        y[int(t * SR):int(t * SR) + int(.6 * SR)] = .3 * np.sin(2 * np.pi * 220 * np.arange(int(.6 * SR)) / SR)
        f0[round(t * 100):round((t + .6) * 100)] = 220
    from vocalfix.render import stretch
    kinds = stretch.frame_kinds(y, f0)
    old, new = np.arange(0, 4.5, .5), np.arange(0, 4.5, .5) * 1.25
    step = arrange.fit(4, old, new, starts, kinds)
    assert step["length"] == pytest.approx(5)
    for t in starts:
        assert arrange.forward(step, t) == pytest.approx(1.25 * t, abs=1e-6)
        hiss = arrange.forward(step, t) - arrange.forward(step, t - .08)
        assert hiss == pytest.approx(.08, abs=.012)
    out = arrange.audio(step, y, f0)
    assert len(out) == 5 * SR
    voiced = out[int(1.95 * SR):int(2.45 * SR)]
    assert np.argmax(np.abs(np.fft.rfft(voiced))) / (len(voiced) / SR) == pytest.approx(220, abs=3)        # same pitch


def test_inserted_time_carries_notes_fixes_and_chords_and_undoes(client):  # noqa: F811
    song_was = post(client, "song", {**TEMPO, "chords": [{"start": 0, "end": 1, "name": "C"}, {"start": 1, "end": 2, "name": "F"}],
                                     "changes": [{"bar": 3, "tempo": 90}]})
    post(client, "key", {"tonic": 7, "scale": "major", "at": 1.5})
    before = client.post(f"/api/sessions/{client.sid}/open").json()
    edits = [{"id": "note-shape", "start": 1, "end": 2, "method": "notes", "strength": 1, "shapes": {"1": {"gain_db": -6, "dt_start": .1}}},
             {"id": "t", "start": 1.0, "end": 2.0, "method": "timing", "anchors": [[1.5, 1.6]]},
             {"id": "a", "start": .2, "end": .8}]
    d = post(client, "arrange", {"kind": "insert", "at": 1, "beats": 4, "edits": edits, "protected": [{"start": 1.2, "end": 1.4}]})
    assert d["duration"] == pytest.approx(4) and spans(d) == [(0, 0, 1), (1, 3, 4)]
    assert [(c["name"], c["start"], c["end"]) for c in d["song"]["chords"]] == [("C", 0, 1), ("F", 3, 4)]
    assert d["song"]["changes"][0]["bar"] == 4 and d["key"]["changes"][0]["start"] == 3.5
    by = {e["id"]: e for e in d["edits"]}
    assert by["note-shape"]["shapes"]["1"]["dt_start"] == pytest.approx(.1) and by["note-shape"]["start"] == 3
    assert by["t"]["anchors"] == [[3.5, 3.6]] and by["a"]["start"] == .2 and d["protected"] == [{"start": 3.2, "end": 3.4}]
    y = take(client)
    assert len(y) == 4 * SR and not y[int(1.1 * SR):int(2.9 * SR)].any() and y[int(3.1 * SR):].any()
    server.SESSIONS.clear()                                                 # and all of it is there after a restart
    again = client.post(f"/api/sessions/{client.sid}/open").json()
    assert again["notes"] == d["notes"] and again["arranged"] == d["arranged"] and again["edits"] == d["edits"]
    back = post(client, "arrange/undo", {})
    assert back["notes"] == before["notes"] and back["song"] == before["song"] == {**song_was, "key_hint": back["song"]["key_hint"]}
    assert back["key"] == before["key"] and back["duration"] == 2 and back["arranged"] is None and len(back["edits"]) == 3
    post(client, "arrange/undo", {}, status=400)


def test_removed_time_drops_only_what_was_in_it(client):  # noqa: F811
    edits = [{"id": "gone", "start": .2, "end": .8}, {"id": "stays", "start": 1.2, "end": 1.8},
             {"id": "m", "start": 0, "end": 2, "method": "manual", "targets": {"0": 5700, "1": 5900}},
             {"id": "p", "start": 0, "end": 2, "method": "paste", "clips": [{"id": "c", "start": 0.1, "end": .6, "at": 1.2}, {"id": "k", "start": 1.2, "end": 1.6, "at": 1.4}]}]
    d = post(client, "arrange", {"kind": "remove", "at": 0, "end": 1, "edits": edits})
    assert spans(d) == [(1, 0, 1)] and d["duration"] == 1
    by = {e["id"]: e for e in d["edits"]}
    assert set(by) == {"stays", "m", "p"} and by["stays"]["start"] == pytest.approx(.2) and by["m"]["targets"] == {"1": 5900}
    assert [c["id"] for c in by["p"]["clips"]] == ["k"] and by["p"]["clips"][0]["at"] == pytest.approx(.4)
    assert client.post(f"/api/session/{client.sid}/render", json={"edits": d["edits"]}).status_code == 200
    post(client, "arrange", {"kind": "remove", "at": 0, "end": 5, "edits": []}, status=400)      # nothing would be left
    post(client, "arrange", {"kind": "insert", "at": 0, "edits": []}, status=400)


def test_a_new_tempo_takes_the_song_along(client):  # noqa: F811
    post(client, "song", {**TEMPO, "first": .5, "chords": [{"start": .5, "end": 2, "name": "C"}]})
    d = post(client, "arrange", {"kind": "fit", "song": {**TEMPO, "tempo": 60, "first": .5}, "edits": []})
    assert d["duration"] == pytest.approx(4, abs=.01) and d["song"]["first"] == 1 and d["song"]["tempo"] == 60
    assert [(c["start"], c["end"]) for c in d["song"]["chords"]] == [(1, 4)] and d["song"]["grid"]["beats"][:3] == [0, 1, 2]
    assert spans(d)[1][1] == pytest.approx(2, abs=.02) and len(take(client)) == round(d["duration"] * SR)
    post(client, "arrange", {"kind": "fit", "song": {**TEMPO, "source": "off"}, "edits": []}, status=400)


def test_tracks_move_together_or_alone(client):  # noqa: F811
    y = .2 * np.sin(np.arange(2 * SR) * .02)
    other = add(client, y=y)["sid"]
    fix = [{"id": "x", "start": 1.2, "end": 1.6}]
    client.post(f"/api/desktop/session/{other}/save", json={"edits": fix})
    post(client, "arrange", {"kind": "insert", "at": 1, "seconds": 1, "edits": []})
    assert len(take(client)) == len(take(client, other) if client.post(f"/api/sessions/{other}/open").json() else []) == 3 * SR
    assert server._accepted(server.APP_DIR / other)[0].start == pytest.approx(2.2)
    late = [*fix, {"id": "new", "start": 2.5, "end": 2.8}]                  # a fix made after the change survives its undo
    client.post(f"/api/desktop/session/{other}/save", json={"edits": [{**late[0], "start": 2.2, "end": 2.6}, late[1]]})
    post(client, "arrange/undo", {})
    kept = server._accepted(server.APP_DIR / other)
    assert [round(e.start, 3) for e in kept] == [1.2, 1.5]
    post(client, "arrange", {"kind": "room", "seconds": 1, "edits": [], "track_only": True})
    assert client.post(f"/api/sessions/{other}/open").json()["duration"] == 2
    post(client, "arrange", {"kind": "insert", "at": 0, "seconds": 1, "edits": []})
    client.post(f"/api/sessions/{other}/open")
    post(client, "arrange", {"kind": "room", "seconds": 1, "edits": [], "track_only": True}, sid=other)
    client.post(f"/api/sessions/{client.sid}/open")
    assert "Undo that on Double" in post(client, "arrange/undo", {}, status=400)["detail"]


def test_a_song_file_brings_every_track(client):  # noqa: F811
    other = add(client, name="High/low", y=np.zeros(SR, np.float32) + .1)["sid"]
    client.post(f"/api/session/{client.sid}/mix", json={"tracks": [{"sid": client.sid, "name": "Lead", "gain_db": -3}, {"sid": other, "name": "High/low", "pan": .5}]})
    post(client, "arrange", {"kind": "insert", "at": 1, "seconds": 1, "edits": []})
    data = client.get(f"/api/sessions/{other}/package").content
    d = client.post("/api/sessions/import", files={"file": ("a.zip", data)}).json()
    tracks = d["project"]["tracks"]
    assert [(t["name"], t["gain_db"], t["pan"]) for t in tracks] == [("Lead", -3, 0), ("High/low", 0, .5)]
    assert d["sid"] == tracks[1]["sid"] and not {t["sid"] for t in tracks} & {client.sid, other}
    assert client.post(f"/api/sessions/{tracks[0]['sid']}/open").json()["duration"] == 3
    folders = {p.name for p in server.APP_DIR.iterdir()}
    broken = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as z, zipfile.ZipFile(broken, "w") as out:
        for i in z.infolist():
            if not i.filename.startswith("track1/"):
                out.writestr(i.filename, z.read(i))
    r = client.post("/api/sessions/import", files={"file": ("a.zip", broken.getvalue())})
    assert r.status_code == 400 and {p.name for p in server.APP_DIR.iterdir()} == folders          # nothing half-opened is left


def test_a_reference_stays_lined_up(client):  # noqa: F811
    folder = server.APP_DIR / client.sid
    sf.write(folder / "input-reference.wav", .2 * np.sin(np.arange(2 * SR) * .03), SR)
    info = json.loads((folder / "session.json").read_text())
    (folder / "session.json").write_text(json.dumps({**info, "reference_name": "r.wav", "reference_path": "input-reference.wav"}))
    server.SESSIONS.clear()
    before = client.post(f"/api/sessions/{client.sid}/open").json()["cover"]
    d = post(client, "arrange", {"kind": "insert", "at": 1, "seconds": 1, "edits": []})
    after = d["cover"]
    assert len(after["mapping"]) == len(d["pitch"]) == len(after["pitch_warped"])
    assert after["mapping"][250] == pytest.approx(before["mapping"][150], abs=1) and after["mapping"][50] == before["mapping"][50]
    assert after["pitch_warped"][150] is None


def test_ramps_custom_tuning_and_more_scales(client):  # noqa: F811
    ramped = {**TEMPO, "changes": [{"bar": 3, "tempo": 60, "ramp": True}]}
    tempos = [song.tempo_at(ramped, k) for k in range(10)]
    assert tempos[0] < 120 and all(a > b for a, b in zip(tempos, tempos[1:8])) and tempos[8:] == [60, 60]
    grid = song.grid(ramped, None, 12)
    m = notetools.read_tempo_map(notetools.midi_file([], grid=grid, meter=4))
    assert m["changes"][-1]["bar"] == 3 and m["changes"][-1]["tempo"] == pytest.approx(60, abs=.1)
    assert song.position(grid, grid["beats"][5]) == pytest.approx(5) and song.position(grid, -1) == pytest.approx(-1 / grid["beats"][1])
    cents = [0, 0, 5, 0, -14, 0, 0, 2, 0, 0, 0, -12]
    d = post(client, "key", {"tonic": 2, "scale": "major", "temperament": "custom", "cents": cents})
    assert d["key"]["bend"][6] == -14 and d["key"]["cents"] == cents
    assert post(client, "key", {"restore": d["key"]})["key"]["bend"] == d["key"]["bend"]
    post(client, "key", {"tonic": 2, "temperament": "custom"}, status=400)
    sung = [Note(i, i + w, 60, centre=100 * (60 + p)) for i, (p, w) in enumerate([(0, 3), (2, 1), (3, 2), (5, 1), (7, 2), (9, 1.5), (10, 1)])]
    found = key.detect(sung)
    assert "C dorian" in [o["name"] for o in key.scale_ideas(sung, found, server.SCALES)]
    five = [Note(i, i + 1, 60, centre=100 * (60 + p)) for i, p in enumerate([0, 2, 4, 7, 9, 0, 4, 7])]
    assert "C major pentatonic" in [o["name"] for o in key.scale_ideas(five, key.detect(five), server.SCALES)]
