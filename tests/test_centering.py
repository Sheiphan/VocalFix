"""Whole-take centering uses the selected grid and stays below individual fixes."""
from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.analysis.notes import Note
from vocalfix.app import server


def session_of(cents, notes):
    track = SimpleNamespace(cents=cents, f0=core.cents_to_hz(cents), times=np.arange(len(cents)) * core.FRAME_S)
    duration = len(cents) * core.FRAME_S
    return SimpleNamespace(source="vocal", take=np.full(round(duration * server.SR), 0.25),
                           an=SimpleNamespace(track=track, notes=notes, key={"offset": 25, "scale_pcs": [11]}))


def test_center_strength_and_tuning_reference():
    take = session_of(np.full(100, 5740.0), [Note(0, 1, 57, centre=5740)])
    edit = server.Edit(id="pitch-center", start=0, end=1, method="center", strength=0.5,
                       centering=server.Centering(notes=[0]))
    f0, _ = server._center_pitch(take, edit)
    np.testing.assert_allclose(core.hz_to_cents(f0), 5720)
    for spec, expected in [(server.Centering(notes=[0], tuning="take"), 5725),
                           (server.Centering(notes=[0], grid="key"), 5900)]:
        f0, _ = server._center_pitch(take, edit.model_copy(update={"strength": 1.0, "centering": spec}))
        np.testing.assert_allclose(core.hz_to_cents(f0), expected)


def test_drift_reduction_works_at_zero_center_and_keeps_vibrato():
    t = np.arange(200) * core.FRAME_S
    sung = 5740 + 20 * np.sin(2 * np.pi * 5 * t) + 16 * (t - 1)
    take = session_of(sung, [Note(0, 2, 57, centre=5740, vibrato_hz=5)])
    edit = server.Edit(id="pitch-center", start=0, end=2, method="center", strength=0,
                       centering=server.Centering(notes=[0]))
    neutral, ranges = server._center_pitch(take, edit)
    assert not ranges
    np.testing.assert_array_equal(neutral, take.an.track.f0)
    f0, _ = server._center_pitch(take, edit.model_copy(update={"drift": 0.0}))
    fixed = core.hz_to_cents(f0)
    assert abs(np.mean(fixed[120:140]) - np.mean(fixed[60:80])) < 1
    assert np.ptp(fixed[60:80]) > 35


def test_render_centers_only_eligible_notes_and_retains_local_fix(monkeypatch):
    take = session_of(np.full(300, 5740.0), [Note(i, i + 1, 57, centre=5740) for i in range(3)])
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b] * 0.9})
    center = server.Edit(id="pitch-center", start=0, end=3, method="center", strength=1,
                         centering=server.Centering(notes=[0, 2], selection=[0, 2]))
    center = server.Edit.model_validate_json(center.model_dump_json())
    assert center.centering.selection == [0, 2]
    manual = server.Edit(id="note", start=2, end=3, method="manual", strength=1, targets={"2": 5800})
    result = server._render_full(take, [manual, center])
    corrected = core.hz_to_cents(result["f0"])
    np.testing.assert_allclose(corrected[[50, 150, 250]], [5700, 5740, 5800])
    np.testing.assert_array_equal(result["out"][server.SR:2 * server.SR], take.take[server.SR:2 * server.SR])
    assert result["rendered"] == [(0, 1), (2, 3)]
    assert server._owner(result["pitch_edits"], 2.5) == manual.id

    # A later local edit inside a centered note takes precedence without removing the macro on either side.
    partial = manual.model_copy(update={"start": 2.3, "end": 2.7})
    f0 = server._render_full(take, [partial, center])["f0"]
    np.testing.assert_allclose(core.hz_to_cents(f0)[[215, 250, 285]], [5700, 5800, 5700])
