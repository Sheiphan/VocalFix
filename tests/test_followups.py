"""Eased spots inside a fix, and the backing track kept with a desktop session."""
import asyncio
import io
import json
from types import SimpleNamespace

import numpy as np
import pytest
from starlette.datastructures import UploadFile

from vocalfix import core
from vocalfix.app import server


def flat_session(n=300, cents=5740.0):
    track = SimpleNamespace(f0=core.cents_to_hz(np.full(n, cents)), times=np.arange(n) / 100)
    return SimpleNamespace(an=SimpleNamespace(track=track, notes=[]), orig=None)


def test_a_spot_uses_its_own_strength_and_eases_in_and_out():
    s = flat_session()
    line = [[0.2, 5700.0], [2.8, 5700.0]]
    base = dict(id="d", start=0.1, end=2.9, method="curve", curves=[line], strength=1.0, humanize=0.0)
    plain = core.hz_to_cents(server._edit_f0(s, server.Edit(**base)))
    eased = core.hz_to_cents(server._edit_f0(s, server.Edit(**base, spots=[{"start": 1.0, "end": 1.6, "strength": 0.0}])))
    np.testing.assert_allclose(eased[:100], plain[:100])          # outside the spot: unchanged
    np.testing.assert_allclose(eased[161:], plain[161:])
    assert np.allclose(eased[110:150], 5740.0)                     # inside: strength 0 = as sung
    assert np.all(np.abs(np.diff(eased[95:165])) < 15)             # eased in and out, no step


@pytest.fixture
def desktop_session(tmp_path, monkeypatch):
    folder = tmp_path / "sid"
    folder.mkdir()
    (folder / "session.json").write_text(json.dumps({"take_name": "t.wav", "take_path": "input-take.wav",
                                                      "reference_name": None, "reference_path": None}))
    s = SimpleNamespace(dir=folder, take=np.zeros(4410), beats=None)
    monkeypatch.setitem(server.SESSIONS, "sid", s)
    monkeypatch.setattr(server, "DESKTOP", True)
    monkeypatch.setattr(server, "APP_DIR", tmp_path)
    monkeypatch.setattr(server, "LAST_SESSION", tmp_path / "last.json")
    (tmp_path / "last.json").write_text(json.dumps({"sid": "sid", "take_name": "t.wav"}))
    monkeypatch.setattr(server, "_session_json", lambda s: {})
    return folder


def test_backing_is_kept_with_the_session_and_restored_on_reopen(desktop_session):
    upload = UploadFile(file=io.BytesIO(b"RIFF....WAVE"), filename="Song Backing.WAV")
    assert asyncio.run(server.set_backing("sid", upload)) == {"saved": True, "beats": None}   # not real audio: no beats
    assert (desktop_session / "backing.wav").read_bytes() == b"RIFF....WAVE"
    resumed = server.resume_desktop_session()
    assert resumed["backing"] == {"name": "Song Backing.WAV", "url": "/api/session/sid/audio/backing.wav", "beats": None}
    assert str(server.audio("sid", "backing.wav").path) == str(desktop_session / "backing.wav")

    assert asyncio.run(server.set_backing("sid", None)) == {"saved": False, "beats": None}      # removing it forgets it
    assert not list(desktop_session.glob("backing.*"))
    assert server.resume_desktop_session()["backing"] is None


def test_backing_must_be_audio(desktop_session):
    with pytest.raises(server.HTTPException):
        asyncio.run(server.set_backing("sid", UploadFile(file=io.BytesIO(b"x"), filename="notes.txt")))
