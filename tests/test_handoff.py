"""Clips handed over by a DAW: opened from their path, reopened with their fixes, and sent back beside the original."""
import json

import numpy as np
import pytest
import soundfile as sf

from tests.test_cli import ask  # noqa: F401
from tests.test_note_session import client  # noqa: F401
from vocalfix.app import handoff, server

EDIT = {"id": "note-shape", "start": 0, "end": 2, "method": "notes", "strength": 1, "shapes": {"0": {"gain_db": -6}}}


@pytest.fixture
def clip(tmp_path):
    folder = tmp_path / "My Song"
    folder.mkdir()
    y = .2 * np.sin(np.arange(2 * 48000) * .03)
    sf.write(folder / "Take é 1.wav", np.stack([y, y], 1), 48000, subtype="PCM_24")
    return folder / "Take é 1.wav"


def opened(client, path):  # noqa: F811
    r = client.post("/api/desktop/open-file", json={"path": str(path)})
    assert r.status_code == 200, r.text
    return r.json()


def send(client, sid, edits=(EDIT,)):  # noqa: F811
    return client.post(f"/api/session/{sid}/send-back", json={"edits": list(edits)})


def test_a_clip_goes_out_and_back_beside_the_original(client, clip):  # noqa: F811
    before = clip.read_bytes()
    d = opened(client, clip)
    assert d["from_file"] == str(clip) and d["take_name"] == clip.name
    r = send(client, d["sid"]).json()
    made = clip.with_name("Take é 1 tuned.wav")
    assert r == {"saved_to": str(made), "updated": False, "made_mono": False}
    was, now = sf.info(clip), sf.info(made)
    assert (now.samplerate, now.frames, now.channels) == (was.samplerate, was.frames, was.channels) == (48000, 96000, 2)
    a, b = sf.read(clip)[0], sf.read(made)[0]
    part = slice(4000, 40000)
    assert np.sqrt(np.mean(b[part] ** 2) / np.mean(a[part] ** 2)) == pytest.approx(10 ** (-6 / 20), abs=.02)
    late = slice(60000, 90000)
    assert np.abs(b[late] - a[late]).max() < 2e-3                   # the untouched note sits exactly where it was
    assert clip.read_bytes() == before
    assert sorted(f.name for f in clip.parent.iterdir()) == ["Take é 1 tuned.wav", "Take é 1.wav"]


def test_the_same_clip_or_its_result_comes_back_with_its_fixes(client, clip):  # noqa: F811
    d = opened(client, clip)
    client.post(f"/api/desktop/session/{d['sid']}/save", json={"edits": [EDIT]})
    made = send(client, d["sid"]).json()["saved_to"]
    server.SESSIONS.clear()
    for path in (clip, made):
        again = opened(client, path)
        assert again["sid"] == d["sid"] and len(again["edits"]) == 1 and again["from_file"] == str(clip)
    sf.write(clip, .1 * np.sin(np.arange(48000) * .05), 48000)      # recorded over: the old fixes no longer belong to it
    assert opened(client, clip)["sid"] != d["sid"]


def test_sending_again_updates_our_file_but_never_someone_elses(client, clip):  # noqa: F811
    theirs = clip.with_name("Take é 1 tuned.wav")
    theirs.write_bytes(b"not ours")
    d = opened(client, clip)
    first = send(client, d["sid"]).json()
    assert first["saved_to"].endswith("tuned 2.wav") and theirs.read_bytes() == b"not ours"
    second = send(client, d["sid"], [{**EDIT, "shapes": {"0": {"gain_db": 3}}}]).json()
    assert second["updated"] and second["saved_to"] == first["saved_to"]
    sf.write(first["saved_to"], np.zeros(100), 48000)               # changed in the DAW since
    third = send(client, d["sid"]).json()
    assert not third["updated"] and third["saved_to"].endswith("tuned 3.wav") and sf.info(first["saved_to"]).frames == 100


def test_what_cant_be_done_is_explained(client, clip):  # noqa: F811
    r = send(client, client.sid)
    assert r.status_code == 400 and "nowhere to send it back" in r.json()["detail"]
    r = client.post("/api/desktop/open-file", json={"path": str(clip) + ".gone"})
    assert r.status_code == 404 and "no file" in r.json()["detail"]
    d = opened(client, clip)
    clip.unlink()
    assert send(client, d["sid"]).status_code == 200                # the clip itself can be gone, its folder can't
    for f in clip.parent.iterdir():
        f.unlink()
    clip.parent.rmdir()
    r = send(client, d["sid"])
    assert r.status_code == 400 and "folder this clip came from is gone" in r.json()["detail"]


def test_a_really_stereo_clip_is_reported(client, clip):  # noqa: F811
    y = .2 * np.sin(np.arange(2 * 48000) * .03)
    sf.write(clip, np.stack([y, .3 * y], 1), 48000)
    assert send(client, opened(client, clip)["sid"]).json()["made_mono"] is True


def test_a_session_file_does_not_carry_the_path(client, clip):  # noqa: F811
    d = opened(client, clip)
    data = client.get(f"/api/sessions/{d['sid']}/package").content
    assert str(clip.parent).encode() not in data
    got = client.post("/api/sessions/import", files={"file": ("a.zip", data)}).json()
    assert got["from_file"] is None and handoff.read(server.APP_DIR / got["sid"]) is None


def test_the_command_sends_back_too(ask, clip):  # noqa: F811
    sid = ask("open", clip)["session"]
    ask("shape", sid, "gain_db=-6", "--notes", 0)
    got = ask("send-back", sid)
    assert got["wrote"].endswith("Take é 1 tuned.wav") and got["fixes"] == 1 and not got["replaced_earlier_version"]
    assert ask("send-back", sid)["replaced_earlier_version"]
    assert "nowhere to send" in ask("send-back", ask.sid, code=1)
    assert json.loads((server.APP_DIR / sid / handoff.RECORD).read_text())["file"] == str(clip)


def test_a_take_dropped_into_the_window_goes_to_the_music_folder(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(handoff, "LOOSE", tmp_path / "Music" / "VocalFix")
    url, body = f"/api/session/{client.sid}/send-back", {"edits": [EDIT], "loose": True}
    first = client.post(url, json=body).json()
    assert first["saved_to"] == str(tmp_path / "Music/VocalFix/in tuned.wav") and not first["updated"]
    assert sf.info(first["saved_to"]).frames == sf.info(tmp_path / "in.wav").frames
    assert client.post(url, json=body).json() == {**first, "updated": True}
    assert opened(client, first["saved_to"])["sid"] == client.sid
    assert client.post(f"/api/sessions/{client.sid}/open").json()["from_file"] is None
