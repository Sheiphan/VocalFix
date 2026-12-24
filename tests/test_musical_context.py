"""Key changes, tunings, musical onsets, tempo maps, detection settings and moving sessions."""
import io
import json
import zipfile

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from vocalfix import notetools, song
from vocalfix.analysis import key as keymod
from vocalfix.analysis.notes import Note
from vocalfix.app import server


def test_tunings_and_relative_keys():
    just = keymod.bend("just", 0)
    assert keymod.nearest_scale_cents(6420, [0, 4, 7], 0, just) == pytest.approx(6386.3)
    assert keymod.nearest_scale_cents(6420, [0, 4, 7], 0) == 6400
    names = [o["name"] for o in keymod.options({"name": "G# major", "tonic": 8, "candidates": [("G# major", 1, 1)]})]
    assert names == ["G# major", "F minor"]
    chords = song.tidy([{"start": k, "end": k + 1, "name": c} for k, c in enumerate(["Fm", "G#", "C#maj7", "A#m"])], 4)
    assert song.key_hint(chords)["name"] == "F minor"
    chords = song.tidy([{"start": k, "end": k + 1, "name": c} for k, c in enumerate(["C", "Am", "F", "G"])], 4)
    assert song.key_hint(chords)["name"] == "C major"


def test_key_change_applies_from_its_start(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    client.post(root + "/key", json={"tonic": 0, "scale": "major", "reference_hz": 440})
    r = client.post(root + "/key", json={"tonic": 1, "scale": "major", "at": 1.0}).json()
    assert [n["target"] for n in r["notes"]] == [5700, 6000]          # A in C major, then C (B is not in C# major)
    assert r["key"]["name"] == "C major" and r["key"]["changes"][0]["name"] == "C# major"
    edit = {"id": "c", "start": 0, "end": 2, "method": "center", "strength": 1, "transition_ms": 20, "centering": {"notes": [0, 1], "grid": "key"}}
    plan = client.post(root + "/render", json={"edits": [edit]}).json()["plan"]
    assert np.median(plan[120:180]) == pytest.approx(6000, abs=2)
    saved = r["key"]
    server.SESSIONS.clear()
    assert client.post("/api/desktop/resume", json={}).json()["key"]["changes"] == saved["changes"]
    r = client.post(root + "/key", json={"drop": 1.0}).json()
    assert r["key"]["changes"] == [] and r["notes"][1]["target"] == 5900
    assert client.post(root + "/key", json={"restore": saved}).json()["key"] == saved


def test_stretch_tuning_targets_render_and_reopen(client):  # noqa: F811
    offsets = [-32, -20, -11, -24, 0, 4, 11, 21, 35]
    assert keymod.grid_pitch(57, stretch=offsets) == 5676
    assert keymod.grid_pitch(59, stretch=offsets) == 5880
    assert keymod.grid_pitch(69, stretch=offsets) == 6900
    root = f"/api/session/{client.sid}"
    req = {"tonic": 0, "scale": "major", "stretch": offsets, "at": 1, "reference_hz": 440}
    result = client.post(root + "/key", json=req).json()
    assert result["key"]["changes"][0]["stretch"] == offsets
    assert [n["target"] for n in result["notes"]] == [5700, 5880]
    edit = {"id": "c", "start": 0, "end": 2, "method": "center", "strength": 1,
            "centering": {"notes": [0, 1], "grid": "key", "tuning": "take"}}
    plan = client.post(root + "/render", json={"edits": [edit]}).json()["plan"]
    assert plan[150] == pytest.approx(5880, abs=.1)
    edit["centering"]["grid"] = "chromatic"
    plan = client.post(root + "/render", json={"edits": [edit]}).json()["plan"]
    assert plan[150] == pytest.approx(5900, abs=.1)
    assert client.post(root + "/key", json={**req, "stretch": [1] * 9}).status_code == 400
    server.SESSIONS.clear()
    resumed = client.post("/api/desktop/resume", json={}).json()
    assert resumed["key"] == result["key"]
    restored = client.post(root + "/key", json={"restore": resumed["key"]}).json()
    assert restored["key"]["changes"] == result["key"]["changes"] and "stretch" not in restored["key"]


def test_musical_onset_skips_the_consonant():
    f0 = np.r_[np.zeros(12), np.full(60, 220.0)]
    audio = .2 * np.ones(int(.72 * notetools.SR))
    n = Note(0.0, .72, 57)
    assert notetools.musical_onset(n, f0, audio) == pytest.approx(.12)
    assert notetools.quantize([n], {0}, [.2], onsets={0: .12})[0]["dt_start"] == pytest.approx(.08)
    n.onset = .3
    assert notetools.musical_onset(n, f0, audio) == .3


def test_onset_can_be_set_and_cleared(client):  # noqa: F811
    root = f"/api/session/{client.sid}/notes"
    note = client.post(root, json={"op": "onset", "ids": [1], "at": 1.2, "edits": []}).json()["notes"][1]
    assert note["onset"] == 1.2 and note["onset_set"]
    server.SESSIONS.clear()
    assert client.post("/api/desktop/resume", json={}).json()["notes"][1]["onset"] == 1.2
    assert client.post(root, json={"op": "onset", "ids": [1], "at": 5, "edits": []}).status_code == 400
    assert not client.post(root, json={"op": "onset", "ids": [1], "edits": []}).json()["notes"][1]["onset_set"]


@pytest.mark.parametrize("first", [0, 1.15])
def test_tempo_map_survives_a_midi_round_trip(first):
    setup = {**song.DEFAULT, "source": "tempo", "tempo": 105, "first": first, "changes": [{"bar": 3, "tempo": 90}]}
    g = song.grid(setup, None, 14)
    k = g["bar"]
    assert g["beats"][k] == first and g["beats"][k + 9] - g["beats"][k + 8] == pytest.approx(60 / 90, abs=1e-3)
    back = notetools.read_tempo_map(notetools.midi_file([(first, 2, 60, 90)], grid=g))
    again = song.grid({**song.DEFAULT, "source": "tempo", **back}, None, 14)
    beats = np.array(again["beats"])
    assert all(np.abs(beats - b).min() < .002 for b in g["beats"][k:k + 16])
    for bad in (b"", b"MThd", b"RIFF" + bytes(40), b"MThd" + bytes([0, 0, 0, 6, 0, 0, 0, 1, 1, 224]) + b"MTrk\x00\x00\x00\x09\x00\xff\x51"):
        with pytest.raises(ValueError):
            notetools.read_tempo_map(bad)


def test_settings_change_the_issues_and_are_kept(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    before = client.post(root + "/settings", json={}).json()
    loose = client.post(root + "/settings", json={"off_pitch": 60}).json()
    count = lambda d: sum(f["kind"] == "off_pitch" for f in d["flags"])           # noqa: E731
    assert count(before) == 1 and count(loose) == 0
    server.SESSIONS.clear()
    d = client.post("/api/desktop/resume", json={}).json()
    assert d["settings"]["off_pitch"] == 60 and count(d) == 0


def test_a_session_moves_as_one_file(client):  # noqa: F811
    root = f"/api/session/{client.sid}"
    client.post(root + "/notes", json={"op": "split", "ids": [1], "at": 1.5, "edits": []})
    client.post(root + "/song", json={"source": "tempo", "tempo": 105})
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"2": {"gain_db": -6}}}
    client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": [edit]})
    data = client.get(f"/api/sessions/{client.sid}/package").content
    d = client.post("/api/sessions/import", files={"file": ("s.zip", data)}).json()
    assert d["sid"] != client.sid and len(d["notes"]) == 3 and d["song"]["tempo"] == 105 and d["edits"][0]["shapes"]["2"]["gain_db"] == -6
    count = len(list(server.APP_DIR.glob("*/session.json")))

    def pack(**files):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for name, body in files.items():
                z.writestr(name.replace("__", "/").replace("_dot_", "."), body)
        return out.getvalue()
    outside = json.dumps({"take_name": "x", "take_path": "../../secret.wav"})
    for bad in (b"nope", pack(a="1"), pack(session_dot_json=outside), pack(session_dot_json="[]"),
                pack(session_dot_json=json.dumps({"take_name": "x", "take_path": "input-take.wav"}), **{"..__input-take_dot_wav": "x"})):
        r = client.post("/api/sessions/import", files={"file": ("s.zip", bad)})
        assert r.status_code == 400, r.text
    assert len(list(server.APP_DIR.glob("*/session.json"))) == count and len([p for p in server.APP_DIR.iterdir() if p.is_dir()]) == count


def test_replacing_the_take_keeps_the_fixes(client, tmp_path):  # noqa: F811
    root = f"/api/session/{client.sid}"
    client.post(root + "/notes", json={"op": "split", "ids": [1], "at": 1.5, "edits": []})
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"2": {"mute": True}}}
    client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": [edit]})
    send = lambda y: client.post(root + "/replace-take", files={"take": ("clean.wav", wav(y))})        # noqa: E731

    def wav(y):
        out = io.BytesIO()
        sf.write(out, y, server.SR, format="WAV")
        return out.getvalue()
    assert send(np.zeros(server.SR)).status_code == 400
    assert client.post(root + "/replace-take", files={"take": ("clean.wav", b"junk")}).status_code == 400
    d = send(.1 * np.ones(2 * server.SR)).json()
    assert d["take_name"] == "clean.wav" and len(d["notes"]) == 3 and d["edits"][0]["shapes"]["2"]["mute"]
    assert server.SESSIONS[client.sid].take[1000] == pytest.approx(.1, abs=1e-3)
    assert (server.APP_DIR / client.sid / "previous-input-take.wav").exists()


def test_off_pitch_setting_also_judges_a_cover():
    s = server.Session("x", None, "take.wav")
    s.cover_errors = [(0, 1, 20.0, 6000), (1, 2, -35.0, 6000), (2, 3, 70.0, 6000)]
    ids = lambda: [f["id"] for f in server._cover_flags(s)]          # noqa: E731
    assert ids() == ["c000", "c001"]
    s.settings = {"off_pitch": 50}
    assert ids() == ["c001"]                                        # the same issue keeps its id
    s.settings = {"off_pitch": 15}
    assert ids() == ["c1000", "c000", "c001"]
