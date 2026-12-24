"""Drawn pitch lines (curve.target.from_curves) and the server's curve edits."""
from types import SimpleNamespace

import numpy as np
import pytest

from vocalfix import core
from vocalfix.analysis.notes import Note, decompose
from vocalfix.app import server
from vocalfix.curve import target as targetmod

FS = 100


def track_of(cents):
    return SimpleNamespace(f0=core.cents_to_hz(cents), times=np.arange(len(cents)) / FS)


def vibrato_note(n=300):
    t = np.arange(n) / FS
    return 5740 + 25 * np.sin(2 * np.pi * 5.5 * t)       # 40 c sharp of A3 with 25 c vibrato


def notes_of(sung):
    track = track_of(sung)
    track.uncertain = np.zeros(len(sung), bool)
    note = Note(0.0, len(sung) / FS, 57)
    decompose(note, track, core.load_config())
    return [note]


def cfg(strength=1.0, humanize=1.0):
    c = core.load_config()
    c["repair"].update(strength=strength, humanize=humanize)
    return c


def test_a_flat_line_moves_the_centre_and_keeps_vibrato_at_full_humanize():
    sung = vibrato_note()
    new = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[0.5, 5700], [2.5, 5700]]], cfg(), notes_of(sung)))
    body = new[100:200]
    assert abs(np.median(body) - 5700) < 4
    assert np.std(body) > 0.7 * np.std(sung[100:200])


def test_zero_humanize_follows_the_line_exactly():
    sung = vibrato_note()
    new = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[0.5, 5700], [2.5, 5800]]], cfg(humanize=0)))
    line = np.interp(np.arange(100, 200) / FS, [0.5, 2.5], [5700, 5800])
    assert np.max(np.abs(new[100:200] - line)) < 0.5


def test_the_ends_blend_into_the_sung_pitch_and_outside_is_untouched():
    sung = vibrato_note()
    new = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[1.0, 5600], [2.0, 5600]]], cfg(humanize=0)))
    assert np.allclose(new[:100], sung[:100]) and np.allclose(new[201:], sung[201:])
    assert abs(new[100] - sung[100]) < 0.1 * abs(5600 - sung[100])      # first frame is still close to the take
    assert np.all(np.abs(np.diff(new[95:125])) < 35)                     # no step at the join
    assert np.max(np.abs(new[103:125] - new[100:122])) < 120             # nothing a review check would call abrupt


def test_strength_is_a_blend_between_the_take_and_the_line():
    sung = vibrato_note()
    full = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[0.5, 5700], [2.5, 5700]]], cfg(humanize=0)))
    half = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[0.5, 5700], [2.5, 5700]]], cfg(0.5, 0)))
    np.testing.assert_allclose(half[100:200], (sung[100:200] + full[100:200]) / 2, atol=1e-6)


def test_unvoiced_frames_stay_unvoiced():
    sung = vibrato_note()
    sung[140:160] = np.nan
    new = core.hz_to_cents(targetmod.from_curves(track_of(sung), [[[0.5, 5700], [2.5, 5700]]], cfg()))
    assert np.all(np.isnan(new[140:160]))


def test_draw_glide_starts_on_voiced_frames_and_leaves_a_breath_intact():
    sung = np.full(160, 5700.0)
    sung[:30] = sung[70:80] = np.nan
    curve = [[[0.1, 5790], [1.5, 5790]]]
    short, long = cfg(humanize=0), cfg(humanize=0)
    short["repair"]["transition_ms"], long["repair"]["transition_ms"] = 10, 180
    fast, slow = [core.hz_to_cents(targetmod.from_curves(track_of(sung), curve, settings))
                  for settings in (short, long)]
    assert np.isnan(slow[70:80]).all()
    np.testing.assert_allclose(slow[[30, 69, 80, 150]], 5700)
    np.testing.assert_allclose(slow[[50, 115]], 5790)
    assert slow[34] < fast[34]
    assert slow[84] < fast[84]


def test_monotone_line_never_overshoots_its_points():
    pts = [[0.0, 5700], [0.1, 5700], [0.15, 5900], [0.5, 5900]]
    line = targetmod.line_from_points(pts, np.arange(0, 51) / FS)
    assert line.min() >= 5700 - 1e-6 and line.max() <= 5900 + 1e-6


def test_curve_edits_need_a_line():
    s = SimpleNamespace(an=SimpleNamespace(track=track_of(vibrato_note()), notes=[]), orig=None)
    with pytest.raises(server.HTTPException):
        server._edit_f0(s, server.Edit(id="d", start=0, end=1, method="curve", curves=[[[0.2, 5700]]]))
    f0 = server._edit_f0(s, server.Edit(id="d", start=0, end=1, method="curve", curves=[[[0.2, 5700], [0.8, 5700]]]))
    assert len(f0) == 300


def test_note_bound_curve_keeps_pitch_and_waveform_outside_its_note(monkeypatch):
    sung = np.full(200, 5700.0)
    take = SimpleNamespace(source="vocal", an=SimpleNamespace(track=track_of(sung), notes=[]), take=np.full(server.SR * 2, 0.25))
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b] * 0.7})
    edit = server.Edit(id="within-note", start=0, end=2, method="curve", strength=1, humanize=0,
                       curves=[[[0.2, 5800], [1.7, 5800]]], curve_bounds=[(0.5, 1.1)])
    out = server._render_full(take, [edit])
    assert out["rendered"] == [(0.5, 1.1)]
    np.testing.assert_allclose(core.hz_to_cents(out["f0"])[[40, 80, 120]], [5700, 5800, 5700])
    end = int(1.1 * server.SR)
    np.testing.assert_array_equal(out["out"][end:], take.take[end:])
