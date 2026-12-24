"""Several tracks of one song: sharing, following the lead, and the mix."""
import io
import json
import zipfile

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from vocalfix import tracks
from vocalfix.app import server

SR = server.SR


def wav(y):
    out = io.BytesIO()
    sf.write(out, y, SR, format="WAV", subtype="FLOAT")
    return out.getvalue()


def add(client, name="Double", y=None, sid=None, **data):  # noqa: F811
    files = {"take": ("double.wav", wav(y))} if y is not None else {"unused": ("x", b"")}
    r = client.post(f"/api/session/{sid or client.sid}/tracks", data={"name": name, **data}, files=files)
    assert r.status_code == 200, r.text
    return r.json()


def bursts(times, seconds=8, seed=0):
    y, rng = np.zeros(int(seconds * SR), np.float32), np.random.default_rng(seed)
    for t in times:
        n = int(.2 * SR)
        y[int(t * SR):int(t * SR) + n] += (np.sin(np.arange(n) * .05) + .1 * rng.standard_normal(n)) * np.exp(-np.arange(n) / 4000)
    return y


def test_lining_up_finds_the_offset_and_admits_when_it_cannot():
    times = np.array([.5, .9, 1.7, 2.0, 3.1, 3.3, 4.4, 5.2, 5.5, 6.4])
    lead = bursts(times)
    for lag in (1.3, -.4):
        found = tracks.find_lag(bursts(times + lag, 10, seed=1), lead, SR)
        assert found == pytest.approx(lag, abs=.02)
    moved = tracks.shift_start(bursts(times + 1.3, 10, seed=1), SR, 1.3)
    assert abs(tracks.find_lag(moved, lead, SR)) < .02
    assert tracks.find_lag(bursts(np.arange(.5, 7, .5)), bursts(np.arange(.5, 7, .5)), SR) is None        # a steady pulse fits anywhere
    assert tracks.find_lag(np.zeros(4 * SR, np.float32), lead, SR) is None


def test_intervals_follow_the_scale():
    c_major = [0, 2, 4, 5, 7, 9, 11]
    assert [tracks.interval(6010, s, c_major) for s in (2, 4, -2, 0)] == [6400, 6700, 5700, 6010]
    assert tracks.interval(6200, 2, c_major) == 6500 and tracks.interval(6010, 7, [0, 5, 7]) == 7210


def test_the_middle_of_the_mix_is_full_level_and_solo_wins():
    y = np.full(10, .5)
    np.testing.assert_allclose(tracks.place(y, 0, 0), np.full((10, 2), .5))
    assert tracks.place(y, 0, -1)[0, 1] == pytest.approx(0, abs=1e-9)
    assert np.abs(tracks.add([tracks.place(y, 6, 0), tracks.place(np.ones(20), 0, 0)])).max() == pytest.approx(.98)
    mix = [{"mute": True, "solo": False}, {"mute": False, "solo": False}, {"mute": True, "solo": True}]
    assert tracks.audible(mix) == [mix[2]] and tracks.audible(mix[:2]) == [mix[1]]


def test_tracks_share_the_song_and_key(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    client.post(root + "/song", json={"source": "tempo", "tempo": 105, "chords": [{"start": 0, "end": 2, "name": "Fm"}]})
    client.post(root + "/key", json={"tonic": 5, "scale": "minor"})
    r = add(client, y=np.zeros(SR))
    other = r["sid"]
    assert [t["name"] for t in r["project"]["tracks"]] == ["Lead", "Double"]
    d = client.post(f"/api/sessions/{other}/open", json={}).json()
    assert d["key"]["name"] == "F minor" and d["song"]["tempo"] == 105 and d["project"] == r["project"]
    # changed from the short track: the lead follows, and keeps its longer chords
    client.post(f"/api/session/{other}/song", json={"source": "tempo", "tempo": 90, "chords": d["song"]["chords"]})
    client.post(f"/api/session/{other}/key", json={"tonic": 0, "scale": "minor"})
    sf.write(server.APP_DIR / "b.wav", np.zeros(SR), SR)
    client.post(f"/api/session/{other}/backing", files={"backing": ("b.wav", (server.APP_DIR / "b.wav").read_bytes())})
    for restart in (False, True):
        if restart:
            server.SESSIONS.clear()
        d = client.post(f"/api/sessions/{client.sid}/open", json={}).json()
        assert d["key"]["name"] == "C minor" and d["song"]["tempo"] == 90 and d["song"]["chords"][0]["end"] == 2
        assert d["backing"]["name"] == "b.wav"
    assert [s["tracks"] for s in client.get("/api/sessions").json()] == [2]


def test_harmony_and_timing_follow_the_lead_as_it_sounds(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    client.post(root + "/key", json={"tonic": 0, "scale": "major", "reference_hz": 440})
    shapes = {"0": {"pitch": 60}, "1": {"dt_start": .06, "dt_end": .0}, }       # A3 + 40 c + 60 c = 5800
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "transition_ms": 20, "shapes": shapes}
    other = add(client, "Harmony")["sid"]
    client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": [edit]})
    mine = [{**edit, "shapes": {"0": {"pitch": 500, "gain_db": -3}}}]
    body = {"kind": "harmony", "ids": [0, 1], "track": client.sid, "steps": 2, "edits": mine}
    r = client.post(f"/api/session/{other}/macro", json=body).json()["shapes"]
    # lead 5800 is nearest A or B in C major; B3 (5920) goes to D4. The pitch already set on my note is replaced, not added to
    assert r["1"]["pitch"] == 6200 - 5920 and 5740 + r["0"]["pitch"] in (6000, 6200)
    r = client.post(f"/api/session/{other}/macro", json={"kind": "quantize", "grid": "track", "ids": [1], "track": client.sid}).json()["shapes"]
    assert r["1"]["dt_start"] == pytest.approx(.06, abs=.005)
    for bad in (None, other, "nope"):
        assert client.post(f"/api/session/{other}/macro", json={**body, "track": bad}).status_code == 400


def test_copy_keeps_fixes_and_track_audio_refreshes(client):  # noqa: F811
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"0": {"mute": True}}}
    client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": [edit]})
    other = add(client, "Copy")["sid"]
    info = client.get(f"/api/session/{client.sid}/tracks/{other}").json()
    y, _ = sf.read(io.BytesIO(client.get(info["url"]).content))
    assert len(info["notes"]) == 1 and np.abs(y[SR // 4:SR // 2]).max() < 1e-4 < np.abs(y[int(1.5 * SR):]).max()
    client.post(f"/api/desktop/session/{other}/save", json={"edits": []})
    again = client.get(f"/api/session/{client.sid}/tracks/{other}").json()
    assert again["version"] != info["version"] and len(again["notes"]) == 2
    assert len(list((server.APP_DIR / other).glob("track-*"))) == 2      # the one before it may still be on its way to an editor


def test_mixer_export_and_leaving_the_song(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    assert client.post(root + "/tracks/export", json={}).status_code == 400
    r = add(client, "Low/High", y=np.full(3 * SR, .1, np.float32))
    lead, other = r["project"]["tracks"]
    mix = client.post(root + "/mix", json={"tracks": [{**lead, "mute": True}, {**other, "pan": -1, "gain_db": -6}]}).json()
    assert mix["tracks"][0]["mute"]
    y, _ = sf.read(io.BytesIO(client.get(client.post(root + "/tracks/export", json={}).json()["download"]).content))
    assert y.shape == (3 * SR, 2) and np.abs(y[:, 1]).max() < 1e-5
    assert y[SR, 0] == pytest.approx(.1 * 10 ** (-6 / 20) * 2 ** .5, abs=1e-3)
    z = zipfile.ZipFile(io.BytesIO(client.get(client.post(root + "/tracks/export", json={"parts": "tracks"}).json()["download"]).content))
    assert z.namelist() == ["1 Lead.wav", "2 Low-High.wav"] and {len(sf.read(io.BytesIO(z.read(n)))[0]) for n in z.namelist()} == {3 * SR}
    assert client.post(root + "/mix", json={"tracks": [lead, {**other, "sid": "../x"}]}).status_code == 400
    assert client.post(root + "/mix", json={"tracks": [lead]}).json() is None
    d = client.post(f"/api/sessions/{other['sid']}/open", json={}).json()
    assert d["project"] is None and len(client.get("/api/sessions").json()) == 2


def test_a_bad_file_leaves_nothing_behind(client):  # noqa: F811
    before = sorted(p.name for p in server.APP_DIR.iterdir())
    r = client.post(f"/api/session/{client.sid}/tracks", data={"name": "x"}, files={"take": ("a.wav", b"junk")})
    assert r.status_code == 400 and sorted(p.name for p in server.APP_DIR.iterdir()) == before
    assert "project" not in json.loads((server.APP_DIR / client.sid / "session.json").read_text())
