from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.app import server
from vocalfix.render import soulx_engine, td_psola


def test_soulx_tracks_the_target_window_and_keeps_voicing_gaps():
    times = np.arange(7) * 0.01
    f0 = np.array([210, 210, 0, 0, 240, 240, 240])
    np.testing.assert_allclose(soulx_engine.to_50hz(times, f0, 3, start=0.01), [210, 0, 240])


def test_soulx_overlaps_long_windows_without_changing_their_length(monkeypatch):
    starts = []

    def convert(audio, times, f0_new, start, prompt, prompt_f0):
        starts.append(start)
        return np.full_like(audio, len(starts))

    monkeypatch.setattr(soulx_engine, "CHUNK_SAMPLES", 8)
    monkeypatch.setattr(soulx_engine, "OVERLAP_SAMPLES", 3)
    monkeypatch.setattr(soulx_engine, "_convert_chunk", convert)
    audio = np.zeros(17)
    rendered = soulx_engine._render_window(audio, audio, audio, 1, 16, prompt=audio, prompt_f0=audio)
    assert starts == [1, 6, 11]
    np.testing.assert_array_equal(rendered, [1, 1, 1, 1, 1, 1, 1.5, 2, 2, 2, 2, 2.5, 3, 3, 3])


def test_psola_shifts_pitch_without_changing_timing():
    sr = server.SR
    t = np.arange(sr, dtype=np.float64) / sr
    audio = np.sin(2 * np.pi * 220 * t).astype(np.float32) / 2
    times = np.arange(100) / 100
    target = np.full_like(times, 245)
    output = td_psola.render_window(audio, times, target, 0, len(audio))
    assert output.shape == audio.shape
    assert np.all(np.isfinite(output))
    centre = output[sr // 4:3 * sr // 4]
    spectrum = np.abs(np.fft.rfft(centre * np.hanning(len(centre))))
    dominant_hz = np.argmax(spectrum) * sr / len(centre)
    assert abs(dominant_hz - 245) <= 3


def test_engine_routing_keeps_the_same_target_and_preserves_outer_audio(monkeypatch):
    sr = server.SR
    times = np.arange(100) / 100
    track = SimpleNamespace(f0=np.full_like(times, 220), times=times)
    t = np.arange(sr, dtype=np.float64) / sr
    take = np.sin(2 * np.pi * 220 * t).astype(np.float32) / 2
    session = SimpleNamespace(take=take, an=SimpleNamespace(track=track))
    calls = []

    def renderer(name, phase):
        def render_window(audio, times, f0_new, a, b):
            calls.append(name)
            return np.sin(2 * np.pi * 245 * t[a:b] + phase)
        return render_window

    monkeypatch.setattr(server, "RENDERERS", {
        "hifigan": renderer("hifigan", 0),
        "td-psola": renderer("td-psola", np.pi),
    })
    monkeypatch.setattr(server, "_edit_f0", lambda s, e: np.full_like(times, 245))
    old_edit = server.Edit(id="old", start=0.2, end=0.8)
    assert old_edit.engine == "hifigan"
    _, old_target, _ = server._render(session, [old_edit])
    _, new_target, _ = server._render(session, [old_edit.model_copy(update={"engine": "td-psola"})])
    np.testing.assert_array_equal(old_target, new_target)

    calls.clear()
    middle = server.Edit(id="middle", start=0.4, end=0.6, engine="td-psola")
    repaired, _, regions = server._render(session, [old_edit, middle])
    assert calls == ["hifigan", "td-psola", "hifigan"]
    assert regions == [(0.2, 0.4), (0.4, 0.6), (0.6, 0.8)]
    np.testing.assert_array_equal(repaired[:int(0.2 * sr)], take[:int(0.2 * sr)])
    np.testing.assert_array_equal(repaired[int(0.8 * sr):], take[int(0.8 * sr):])
