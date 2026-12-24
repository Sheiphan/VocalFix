"""Bars, chords, marked breaths and the extra exports."""
import io
import zipfile

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from vocalfix import notetools, song
from vocalfix.app import server

SR = 22050


def _chords(names, seconds=2.0):
    t = np.arange(int(seconds * SR)) / SR
    out = []
    for name in names:
        root, bass, pcs = song.parse(name)
        freqs = [440 * 2 ** ((48 + pc - 69) / 12) for pc in pcs] + [440 * 2 ** ((36 + bass - 69) / 12)]
        out.append(sum(np.sin(2 * np.pi * f * h * t) / h for f in freqs for h in (1, 2, 3)) * .05 * np.exp(-t / 2))
    return np.concatenate(out).astype(np.float32)


def test_chord_names():
    assert song.parse("F#m7") == (6, 6, [1, 4, 6, 9])
    assert song.parse("Bb") == (10, 10, [2, 5, 10])
    assert song.parse("C/E") == (0, 4, [0, 4, 7])
    assert song.parse("Cmin")[2] == song.parse("Cm")[2]
    for bad in ("H", "", "Cfoo", "c"):
        with pytest.raises(ValueError):
            song.parse(bad)


@pytest.mark.parametrize("names", [["C", "Am", "F", "G"], ["Fm", "G#", "C#7", "A#m"], ["Fm", "G#", "C#maj7", "A#m7"]])
def test_chords_are_found_and_change_on_the_beat(names):
    found = song.detect(_chords(names), SR, np.arange(0, 8.5, .5), 8.0)
    assert [c["name"] for c in found] == names
    assert [c["start"] for c in found] == [0, 2, 4, 6]
    assert song.detect(np.zeros(4 * SR, np.float32), SR, None, 4.0) == []


def test_tempo_grid_counts_bars_from_the_first_beat():
    g = song.grid({**song.DEFAULT, "source": "tempo", "tempo": 120, "first": 1.25}, None, 4.0)
    assert g["beats"][:3] == [.25, .75, 1.25] and g["bar"] == 2 and g["beats"][-1] >= 4
    assert song.grid({**song.DEFAULT, "source": "off"}, {"tempo": 90, "beats": [0, 1]}, 4.0) is None


def test_marking_events_carves_and_restores():
    found = [{"kind": "breath", "start": 1.0, "end": 2.0}]
    marked = notetools.mark_events(found, found, "sibilant", 1.4, 1.6)
    assert [(e["kind"], e["start"], e["end"]) for e in marked] == [("breath", 1, 1.4), ("sibilant", 1.4, 1.6), ("breath", 1.6, 2)]
    assert notetools.mark_events(marked, found, "auto", 1.4, 1.6) == found
    assert notetools.mark_events(found, found, "none", 0, 3) == []


def test_song_and_events_survive_reopening_and_drive_the_tools(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    r = client.post(root + "/song", json={"source": "tempo", "tempo": 100, "first": .1, "meter": 3,
                                          "chords": [{"start": 0, "end": 1, "name": "Am"}, {"start": 1, "end": 9, "name": "F"}]}).json()
    assert r["grid"]["beats"][0] == .1 and r["chords"][1]["end"] == 2
    assert client.post(root + "/song", json={"chords": [{"start": 0, "end": 1, "name": "Q"}]}).status_code == 400
    assert client.post(root + "/chords/detect", json={}).status_code == 400          # no backing track
    r = client.post(root + "/events", json={"kind": "breath", "start": .2, "end": .4}).json()
    assert r["events"] == [{"kind": "breath", "start": .2, "end": .4}]
    client.post(root + "/song", json={"source": "tempo", "tempo": 60, "first": .1})
    shapes = client.post(root + "/macro", json={"kind": "quantize", "ids": [0, 1], "grid": "beats", "division": 1}).json()["shapes"]
    assert shapes["1"]["dt_start"] == pytest.approx(.1, abs=.01)
    server.SESSIONS.clear()
    d = client.post("/api/desktop/resume", json={}).json()
    assert d["song"]["tempo"] == 60 and d["events"][0]["kind"] == "breath"
    d = client.post(root + "/events", json={"start": 0, "end": 2}).json()
    assert d["events"] == server.SESSIONS[client.sid].auto_events


def test_centering_on_chords(client):  # noqa: F811
    s = server.SESSIONS[client.sid]             # sung at 5740 and 5920
    s.song["chords"] = song.tidy([{"start": 0, "end": 1, "name": "F"}, {"start": 1, "end": 2, "name": "C"}], 2)
    edit = server.Edit(id="c", start=0, end=2, method="center", strength=1, transition_ms=20,
                       centering={"notes": [0, 1], "grid": "chord"})
    _, f0, _ = server._render(s, [edit])
    cents = server.core.hz_to_cents(f0)
    assert np.median(cents[20:80]) == pytest.approx(5700, abs=2)         # A, the third of F
    assert np.median(cents[120:180]) == pytest.approx(6000, abs=2)       # up to C: B is not in the chord
    moved = server.Edit(id="m", start=0, end=1, method="manual", strength=1, targets={"0": 5830.0})
    again = edit.model_copy(update={"centering": edit.centering.model_copy(update={"include_edited": True})})
    _, f0, _ = server._render(s, [moved, again])
    assert np.median(server.core.hz_to_cents(f0)[20:80]) == pytest.approx(5700, abs=3)      # the fixed note too


def test_stems_add_up_and_the_mix_does_not_clip(client, tmp_path):  # noqa: F811
    root, s = f"/api/session/{client.sid}", server.SESSIONS[client.sid]
    client.post(root + "/events", json={"kind": "sibilant", "start": .5, "end": .7})
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"0": {"gain_db": 3}}}
    take, _ = sf.read(client.post(root + "/export", json={"edits": [edit]}).json()["local"])
    folder = tmp_path / "daw"
    folder.mkdir()
    r = client.post(root + "/export", json={"edits": [edit], "parts": "stems", "folder": str(folder)}).json()
    body = client.get(r["download"])
    assert body.headers["content-type"] == "application/zip" and len(list(folder.glob("*.wav"))) == 2
    z = zipfile.ZipFile(io.BytesIO(body.content))
    voice, noise = (sf.read(io.BytesIO(z.read(n)))[0] for n in z.namelist())
    np.testing.assert_allclose(voice + noise, take, atol=1e-5)
    at = lambda t: slice(int((t - .02) * server.SR), int((t + .02) * server.SR))      # noqa: E731
    assert np.abs(voice[at(.6)]).max() < 1e-5 and np.abs(noise[at(1.0)]).max() < 1e-5
    assert client.post(root + "/export", json={"edits": [edit], "parts": "mix"}).status_code == 400
    sf.write(tmp_path / "b.wav", np.full((3 * server.SR, 2), .95), server.SR)
    with open(tmp_path / "b.wav", "rb") as f:
        client.post(root + "/backing", files={"backing": ("b.wav", f)})
    mix, _ = sf.read(client.post(root + "/export", json={"edits": [edit], "parts": "mix", "backing_gain": 1}).json()["local"])
    assert mix.shape == (3 * server.SR, 2) and np.abs(mix).max() < 1
    assert s.dir.joinpath("song.json").exists() is False
