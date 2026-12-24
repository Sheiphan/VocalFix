"""Note, key and MIDI endpoints, and what a reopened session remembers."""
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from vocalfix import core
from vocalfix.analysis.notes import Note
from vocalfix.app import server


@pytest.fixture
def client(monkeypatch, tmp_path):
    n = 200
    f0 = core.cents_to_hz(np.r_[np.full(100, 5740.0), np.full(100, 5920.0)])
    track = server.pitchmod.PitchTrack(np.arange(n) / 100, f0, np.ones(n), f0.copy(), np.zeros(n, bool))

    def fake(audio, sr, cfg=None):
        notes = [Note(0., 1., 57, centre=5740.), Note(1., 2., 59, centre=5920.)]
        key = {"name": "C major", "tonic": 0, "scale_pcs": [0, 2, 4, 5, 7, 9, 11], "offset": 0.0, "candidates": []}
        flags = server.flagmod.number(server.flagmod.flag_take(notes, track, key, cfg))
        return SimpleNamespace(track=track, notes=notes, key=key, flags=flags)

    monkeypatch.setattr(server, "analyze", fake)
    monkeypatch.setattr(server, "APP_DIR", tmp_path)
    monkeypatch.setattr(server, "LAST_SESSION", tmp_path / "last-session.json")
    monkeypatch.setattr(server, "SESSIONS", {})
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b].copy()})
    sf.write(tmp_path / "in.wav", .2 * np.sin(np.arange(2 * server.SR) * .03), server.SR)
    c = TestClient(server.app)
    with open(tmp_path / "in.wav", "rb") as f:
        c.sid = c.post("/api/session", files={"take": ("in.wav", f)}).json()["sid"]
    return c


def test_split_key_and_shapes_survive_reopening(client):
    root = f"/api/session/{client.sid}"
    r = client.post(root + "/notes", json={"op": "split", "ids": [1], "at": 1.5, "edits": []}).json()
    assert [n["i"] for n in r["notes"]] == [0, 1, 2]
    r = client.post(root + "/key", json={"tonic": 9, "scale": "minor pentatonic", "reference_hz": 442}).json()
    assert r["key"]["name"] == "A minor pentatonic" and r["key"]["offset"] == pytest.approx(7.85, abs=.01)
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"2": {"gain_db": -6}}}
    assert client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": [edit]}).status_code == 200
    server.SESSIONS.clear()
    d = client.post("/api/desktop/resume", json={}).json()
    assert [n["i"] for n in d["notes"]] == [0, 1, 2] and d["key"]["name"] == "A minor pentatonic"
    assert d["edits"][0]["shapes"]["2"]["gain_db"] == -6 and d["auto_key"]["name"] == "C major"
    d = client.post(root + "/notes", json={"op": "reset", "edits": []}).json()
    assert len(d["notes"]) == 2


def test_issue_ids_stay_with_their_issue_when_the_key_changes(client):
    root = f"/api/session/{client.sid}"
    before = client.post(root + "/key", json={"reset": True}).json()["flags"]
    after = client.post(root + "/key", json={"tonic": 0, "scale": "chromatic"}).json()["flags"]
    ids = {(f["kind"], round(f["start"], 2)): f["id"] for f in before}
    assert before and all(ids.get((f["kind"], round(f["start"], 2)), f["id"]) == f["id"] for f in after)


@pytest.mark.parametrize("source", ["percussive", "complex"])
def test_timing_sources_skip_pitch_analysis_and_survive_reopen(client, monkeypatch, source):
    def no_pitch(*args, **kwargs):
        pytest.fail("Timing-only sources should never call a pitch model")

    monkeypatch.setattr(server, "analyze", no_pitch)
    monkeypatch.setattr(server, "_measure", no_pitch)
    monkeypatch.setattr(server, "_onsets", lambda audio: [.25, .75, 1.25, 1.75])
    with (server.APP_DIR / "in.wav").open("rb") as audio:
        session = client.post("/api/session", files={"take": ("in.wav", audio)}, data={"source": source}).json()
    sid = session["sid"]
    assert session["source"] == source and all(c is None for c in session["pitch"]) and session["flags"] == []
    assert bool(session["notes"]) == (source == "percussive") and all(n["centre"] is None for n in session["notes"])
    if source == "percussive":
        edit = {"id": "hit", "method": "notes", "start": .25, "end": 1.25, "strength": 1,
                "shapes": {"2": {"dt_start": .08, "dt_end": .08, "gain_db": -3}}}
    else:
        edit = {"id": "pin", "method": "timing", "start": .25, "end": 1.25, "timing": 1, "anchors": [[.75, .85]]}
    rendered = client.post(f"/api/session/{sid}/render", json={"edits": [edit], "review": True}).json()
    assert rendered["timed"] and all(c is None for c in rendered["plan"]) and rendered["measured"] is None
    assert client.post(f"/api/desktop/session/{sid}/save", json={"edits": [edit]}).status_code == 200
    server.SESSIONS.clear()
    resumed = client.post(f"/api/sessions/{sid}/open").json()
    assert resumed["source"] == source and resumed["notes"] == session["notes"] and resumed["edits"][0]["id"] == edit["id"]


def test_export_matches_preview_and_takes_a_range(client):
    root = f"/api/session/{client.sid}"
    edit = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1,
            "shapes": {"0": {"gain_db": 6, "dt_end": .05}, "1": {"mute": True}}}
    preview = client.post(root + "/render", json={"edits": [edit]}).json()
    export = client.post(root + "/export", json={"edits": [edit]}).json()
    a, _ = sf.read(server.APP_DIR / client.sid / preview["url"].rsplit("/", 1)[1])
    b, _ = sf.read(export["local"])
    np.testing.assert_allclose(a, b, atol=1e-4)
    part = client.post(root + "/export", json={"edits": [edit], "start": .5, "end": 1.0, "name": "part"}).json()
    assert len(sf.read(part["local"])[0]) == server.SR // 2
    midi = client.get(client.post(root + "/midi", json={"edits": [edit]}).json()["download"])
    assert midi.content[:4] == b"MThd" and midi.headers["content-type"] == "audio/midi"


def test_a_reopened_session_accepts_the_new_pages_first_render(client):
    root = f"/api/session/{client.sid}"
    client.post(root + "/render", json={"edits": [], "seq": 9})
    client.post("/api/desktop/resume", json={})
    assert "superseded" not in client.post(root + "/render", json={"edits": [], "seq": 1}).json()


def test_pasted_notes_replace_what_was_there_and_reach_export_and_midi(client):
    root, sr = f"/api/session/{client.sid}", server.SR
    s = server.SESSIONS[client.sid]
    clip = {"id": "c", "start": .2, "end": .6, "at": 1.3}
    edit = server.Edit(id="note-paste", start=1.3, end=1.7, method="paste", clips=[clip])
    out = server._render_full(s, [edit])
    n = int(.02 * sr)
    a, b = int(.2 * sr), int(1.3 * sr)
    np.testing.assert_allclose(out["out"][b + n:b + int(.38 * sr)], s.take[a + n:a + int(.38 * sr)], atol=1e-6)
    np.testing.assert_array_equal(out["out"][:b], s.take[:b])
    assert core.hz_to_cents(out["f0"])[150] == pytest.approx(5740, abs=.1) and out["regions"] == [(1.3, 1.7)]
    # past the end of the take it is cut short, not wrapped or grown
    late = server._render_full(s, [edit.model_copy(update={"clips": [server.Clip(id="c", start=0, end=1, at=1.8)]})])
    assert len(late["out"]) == len(s.take) and late["regions"] == [(1.8, 2.0)]
    up = edit.model_copy(update={"clips": [server.Clip(id="c", start=0, end=1, at=1.0, pitch=500)]})
    midi = server._midi(s, server.MidiReq(edits=[up], tempo=60))
    ons = [midi[i + 1] for i in range(22, len(midi) - 2) if midi[i] == 0x90 and midi[i + 2]]
    assert ons == [57, 62]
    assert client.post(root + "/export", json={"edits": [edit.model_dump()]}).status_code == 200


def test_transposed_paste_moves_the_pitch(client):
    s = server.SESSIONS[client.sid]
    t = np.arange(2 * server.SR) / server.SR
    s.take = (.3 * np.sin(2 * np.pi * core.cents_to_hz(np.array([5740.0]))[0] * t)).astype(np.float32)
    edit = server.Edit(id="p", start=1, end=2, method="paste", clips=[server.Clip(id="c", start=.1, end=.9, at=1.1, pitch=700)])
    part = server._render_full(s, [edit])["out"][int(1.3 * server.SR):int(1.7 * server.SR)]
    hz = np.argmax(np.abs(np.fft.rfft(part * np.hanning(len(part))))) * server.SR / len(part)
    assert core.hz_to_cents(np.array([hz]))[0] == pytest.approx(6440, abs=30)


def test_session_list_rename_and_open(client):
    assert client.get("/api/sessions").json()[0]["take_name"] == "in.wav"
    client.post(f"/api/sessions/{client.sid}/title", json={"title": "Verse 2"})
    (server.APP_DIR / "20260101-000000-abcd").mkdir()
    (server.APP_DIR / "20260101-000000-abcd" / "session.json").write_text("{broken")
    rows = client.get("/api/sessions").json()
    assert [(r["sid"], r["title"], r["duration"]) for r in rows] == [(client.sid, "Verse 2", 2.0)]
    server.SESSIONS.clear()
    assert len(client.post(f"/api/sessions/{client.sid}/open", json={}).json()["notes"]) == 2
    assert client.post("/api/sessions/..%2F..%2Fetc/open", json={}).status_code in (404, 405)
    assert client.post("/api/sessions/20200101-000000-aaaa/open", json={}).status_code == 404
