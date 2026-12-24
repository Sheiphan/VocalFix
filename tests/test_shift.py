"""Pitch and stereo for percussion and mixed recordings."""
import io

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from vocalfix import tracks
from vocalfix.app import server
from vocalfix.render import shift

SR = server.SR
HITS = (.25, .75, 1.25, 1.75)


def drums(hz=110, seconds=2.4):
    t = np.arange(int(.4 * SR)) / SR
    x = np.zeros(int(seconds * SR))
    for at in HITS:
        i = int(at * SR)
        x[i:i + len(t)] += .5 * np.exp(-9 * t) * np.sin(2 * np.pi * hz * t)
    return x


def peak(x, a, b):
    part = x[int(a * SR):int(b * SR)] * np.hanning(int(b * SR) - int(a * SR))
    return np.argmax(np.abs(np.fft.rfft(part, 8 * len(part)))) * SR / (8 * len(part))


def cents(a, b):
    return 1200 * np.log2(a / b)


@pytest.fixture
def stereo(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "_onsets", lambda audio: list(HITS))

    def start(source="percussive", image=(1, .5), hz=110):
        y = drums(hz)
        body = io.BytesIO()
        sf.write(body, np.stack([y * image[0], y * image[1]], 1), SR, format="WAV", subtype="FLOAT")
        d = client.post("/api/session", files={"take": ("kit.wav", body.getvalue())}, data={"source": source}).json()
        client.sid, client.root = d["sid"], f"/api/session/{d['sid']}"
        return d
    client.start = start
    client.out = lambda *edits: server._render_full(server.SESSIONS[client.sid], [server.Edit(**e) for e in edits])["out"]
    return client


def notes(shapes, **kw):
    return {"id": "note-shape", "start": 0, "end": 2.4, "method": "notes", "strength": 1, "shapes": shapes, **kw}


@pytest.mark.parametrize("by", [-1200, -350, 300, 700])
def test_shift_moves_every_tone_and_keeps_the_image(by):
    t = np.arange(2 * SR) / SR
    x = sum(np.sin(2 * np.pi * f * t) for f in (110, 277.2, 554.4)) * .1
    y = shift.shift(np.stack([x, .4 * x], 1), by)
    assert y.shape == (len(x), 2)
    np.testing.assert_allclose(y[:, 1], .4 * y[:, 0], atol=1e-6)
    spec = np.abs(np.fft.rfft(y[SR // 2:3 * SR // 2, 0] * np.hanning(SR), 8 * SR))
    for f in (110, 277.2, 554.4):
        want = f * 2 ** (by / 1200)
        near = np.arange(int(want * .97 * 8), int(want * 1.03 * 8))
        assert cents(near[np.argmax(spec[near])] / 8, want) == pytest.approx(0, abs=2)


def test_shift_keeps_attacks_sharp():
    x = drums()
    for by in (-500, 500):
        y = shift.shift(x, by, HITS)
        for at in HITS[1:]:
            i = int(at * SR)
            assert np.sqrt(np.mean(y[i - 1300:i - 180] ** 2)) < .06 * np.sqrt(np.mean(y[i:i + 1300] ** 2))


def test_hits_name_the_note_they_ring_at():
    assert shift.hit_pitch(drums(110), .25, .65) == pytest.approx(4500, abs=15)
    noise = np.random.default_rng(0).normal(size=SR) * np.exp(-np.arange(SR) / SR * 15)
    assert shift.hit_pitch(noise, 0, .4) is None


def test_a_start_marked_early_is_moved_to_the_attack():
    x = drums()
    assert shift.attack(x, .21, .65) == pytest.approx(.25, abs=.004) and shift.attack(x, .25, .65) == .25
    assert shift.hit_pitch(x, .2, .6) == pytest.approx(4500, abs=15)


def test_one_hit_changes_pitch_and_the_rest_stay(stereo):
    d = stereo.start()
    assert d["channels"] == 2 and [n["rings"] for n in d["notes"]] == pytest.approx([4500] * 4, abs=20)
    was, out = stereo.out(), stereo.out(notes({"1": {"pitch": 400}}))
    assert out.shape == was.shape and out.ndim == 2
    assert cents(peak(out[:, 0], .8, 1.05), 110) == pytest.approx(400, abs=15)
    np.testing.assert_array_equal(out[:int(.74 * SR)], was[:int(.74 * SR)])
    np.testing.assert_array_equal(out[int(1.25 * SR):], was[int(1.25 * SR):])
    np.testing.assert_allclose(out[:, 1], .5 * out[:, 0], atol=1e-5)
    half = stereo.out(notes({"1": {"pitch": 400}}, strength=.5))
    assert cents(peak(half[:, 0], .8, 1.05), 110) == pytest.approx(200, abs=15)


def test_transposing_adds_to_hits_and_newer_ranges_win(stereo):
    stereo.start()
    whole = {"id": "t", "start": 0, "end": 2.4, "method": "transpose", "transpose": 300}
    part = {"id": "u", "start": 1.2, "end": 1.7, "method": "transpose", "transpose": -200}
    out = stereo.out(whole, part, notes({"3": {"pitch": 200}}))[:, 0]
    assert [cents(peak(out, a + .05, a + .3), 110) for a in HITS] == pytest.approx([300, 300, -200, 500], abs=15)
    take = server.SESSIONS[stereo.sid]
    np.testing.assert_allclose(take.take, take.wide.mean(1), atol=1e-6)          # the recording itself never changes
    np.testing.assert_array_equal(stereo.out(), take.wide)


def test_tune_hits_to_a_note(stereo):
    stereo.start(hz=113)
    r = stereo.post(stereo.root + "/macro", json={"kind": "tune", "ids": [0, 1]}).json()["shapes"]
    assert [s["pitch"] for s in r.values()] == pytest.approx([-46.6] * 2, abs=15)
    r = stereo.post(stereo.root + "/macro", json={"kind": "tune", "ids": [0], "note": 0}).json()["shapes"]
    out = stereo.out(notes(r))[:, 0]
    assert cents(peak(out, .3, .55), 130.81) == pytest.approx(0, abs=20)


@pytest.mark.parametrize("source", ["percussive", "complex"])
def test_stereo_survives_timing_tone_length_and_export(stereo, source):
    d = stereo.start(source)
    pin = {"id": "p", "method": "timing", "start": .5, "end": 1.2, "timing": 1, "anchors": [[.75, .85]]}
    up = {"id": "t", "start": 0, "end": 2.4, "method": "transpose", "transpose": 200}
    edits = [pin, up] + ([notes({"3": {"gain_db": -6, "eq_2": 6, "fade_out": .1}})] if d["notes"] else [])
    r = stereo.post(stereo.root + "/render", json={"edits": edits, "review": True}).json()
    y, _ = sf.read(server.APP_DIR / stereo.sid / r["url"].split("/")[-1])
    assert y.shape[1] == 2 and r["timed"]
    np.testing.assert_allclose(y[:, 1], .5 * y[:, 0], atol=2e-4)
    assert np.argmax(np.abs(y[int(.6 * SR):int(1.1 * SR), 0]) > .1) / SR + .6 == pytest.approx(.85, abs=.02)
    assert sf.info(server.APP_DIR / stereo.sid / "take.wav").channels == 2
    e = stereo.post(stereo.root + "/export", json={"edits": edits}).json()
    assert sf.info(e["local"]).channels == 2 and sf.info(e["local"]).subtype == "PCM_24"
    assert stereo.post(stereo.root + "/export", json={"edits": edits, "parts": "stems"}).status_code == 400
    assert stereo.post(f"/api/desktop/session/{stereo.sid}/save", json={"edits": edits}).status_code == 200
    longer = stereo.post(stereo.root + "/arrange", json={"kind": "insert", "at": 1.0, "seconds": 1.0, "edits": edits})
    assert longer.status_code == 200, longer.text
    s = server.SESSIONS[stereo.sid]
    assert s.wide.shape == (len(s.take), 2) and len(s.take) == pytest.approx(3.4 * SR, abs=2)


def test_vocals_and_matching_channels_stay_mono(stereo):
    assert stereo.start("vocal")["channels"] == 1
    assert stereo.start("complex", image=(1, 1))["channels"] == 1
    assert stereo.out({"id": "t", "start": 0, "end": 2.4, "method": "transpose", "transpose": 200}).ndim == 1


def test_older_mono_copies_are_replaced_on_opening(stereo):
    stereo.start("complex")
    path = server.APP_DIR / stereo.sid / "take.wav"
    sf.write(path, server.SESSIONS[stereo.sid].take, SR)
    server.SESSIONS.clear()
    assert stereo.post(f"/api/sessions/{stereo.sid}/open").json()["channels"] == 2 and sf.info(path).channels == 2


def test_a_stereo_track_keeps_its_image_in_the_mix():
    y = np.array([[1., .5]])
    np.testing.assert_allclose(tracks.place(y, 0, 0), y)
    np.testing.assert_allclose(tracks.place(y, 0, 1), [[0, .5]])
