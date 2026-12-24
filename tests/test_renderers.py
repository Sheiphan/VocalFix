from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.app import server
from vocalfix.render import td_psola


def test_fixes_saved_with_the_removed_soulx_renderer_use_hifigan():
    assert server.Edit(id="old", start=0, end=1, engine="soulx").engine == "hifigan"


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
    session = SimpleNamespace(source="vocal", take=take, an=SimpleNamespace(track=track, notes=[]))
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


def test_a_region_leaves_the_end_of_the_one_before_it_alone():
    """The second region's context used to put the untouched take back over the first one, with a click."""
    from types import SimpleNamespace

    from vocalfix import core
    from vocalfix.render import splice
    n = 3 * splice.SR
    take, times = np.full(n, 0.1), np.arange(300) * core.FRAME_S
    track = SimpleNamespace(times=times, f0=np.full(300, 200.0))
    louder = lambda audio, times, f0, a, b: 0.1 + 0.05 * np.sin(np.arange(a, b) * 0.05)       # noqa: E731
    first, second = (0.5, 1.4, louder), (1.5, 2.5, louder)
    alone, _ = splice.repair(take, track, track.f0, [first], core.load_config())
    both, _ = splice.repair(take, track, track.f0, [first, second], core.load_config())
    end = int(1.45 * splice.SR)
    assert np.array_equal(alone[:end], both[:end])
