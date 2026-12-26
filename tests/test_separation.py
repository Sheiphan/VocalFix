import asyncio
import io
import json

import numpy as np
import pytest
from fastapi import UploadFile

from vocalfix.app import server
from vocalfix.cover import separate


def upload(name, content):
    return UploadFile(filename=name, file=io.BytesIO(content))


def test_reference_song_is_separated_before_analysis_and_saved_for_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "APP_DIR", tmp_path)
    monkeypatch.setattr(server, "LAST_SESSION", tmp_path / "last-session.json")
    seen = {}

    def extract(source, destination):
        assert source.read_bytes() == b"full song"
        destination.write_bytes(b"isolated vocal")

    def analyze(session, take, reference):
        seen["reference"] = reference.read_bytes()

    monkeypatch.setattr(server.separate, "extract_vocals", extract)
    monkeypatch.setattr(server, "_analyze_session", analyze)
    monkeypatch.setattr(server, "_session_json", lambda session: {"sid": session.sid})
    response = asyncio.run(server.new_session(upload("take.wav", b"take"), upload("song.wav", b"full song"), True))
    sid = json.loads(response.body)["sid"]
    assert seen["reference"] == b"isolated vocal"
    info = json.loads((tmp_path / sid / "session.json").read_text())
    assert info["reference_path"] == "reference-vocals.wav"
    assert (tmp_path / sid / "input-reference.wav").read_bytes() == b"full song"
    server.SESSIONS.pop(sid, None)


def test_isolated_reference_skips_separation(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "APP_DIR", tmp_path)
    monkeypatch.setattr(server, "LAST_SESSION", tmp_path / "last-session.json")
    monkeypatch.setattr(server.separate, "extract_vocals", lambda *_: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(server, "_analyze_session", lambda session, take, reference: reference.read_bytes() == b"vocal")
    monkeypatch.setattr(server, "_session_json", lambda session: {"sid": session.sid})
    response = asyncio.run(server.new_session(upload("take.wav", b"take"), upload("vocal.wav", b"vocal"), False))
    server.SESSIONS.pop(json.loads(response.body)["sid"], None)


def test_the_separator_gets_the_position_code_it_was_trained_with(monkeypatch):
    transformer = pytest.importorskip("mlx_audiogen.models.demucs.transformer")
    hub = pytest.importorskip("huggingface_hub")
    from mlx_audiogen.models.demucs.pipeline import DemucsPipeline
    monkeypatch.setattr(transformer, "create_2d_sin_embedding", transformer.create_2d_sin_embedding)
    monkeypatch.setattr(hub, "snapshot_download", lambda **_: "weights")
    monkeypatch.setattr(DemucsPipeline, "from_pretrained", lambda path: path)
    assert separate._pipeline.__wrapped__() == "weights"
    code = np.array(transformer.create_2d_sin_embedding(8, 3, 5))
    assert code.shape == (1, 8, 3, 5)
    for frequency in range(3):
        for moment in range(5):             # as in facebookresearch/demucs: sine, cosine, sine, cosine
            want = [f(at * rate) for at in (moment, frequency) for rate in (1, .01) for f in (np.sin, np.cos)]
            assert np.allclose(code[0, :, frequency, moment], want, atol=1e-5)
