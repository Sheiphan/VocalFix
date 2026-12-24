"""Pitch repairs retain a sung glide and ease the joins they introduce."""
from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.analysis.notes import Note
from vocalfix.app import server
from vocalfix.cover import transfer
from vocalfix.curve import target


def legato():
    cents = np.concatenate([np.full(85, 5700.0), np.linspace(5700, 5900, 31), np.full(84, 5900.0)])
    track = SimpleNamespace(cents=cents, f0=core.cents_to_hz(cents), times=np.arange(len(cents)) / 100)
    notes = [Note(0, 1, 57, centre=5700, target=5750), Note(1, 2, 59, centre=5900, target=5950)]
    return track, notes


def test_reference_notes_move_the_body_without_clipping_the_sung_slide():
    take, notes = legato()
    guide = SimpleNamespace(cents=np.repeat([5750.0, 5950.0], 100))
    guide_notes = [Note(n.start, n.end, n.midi_game, centre=n.target) for n in notes]
    cfg = core.load_config()
    cfg["repair"]["strength"] = 1.0
    f0, _, _ = transfer.build(take, guide, guide_notes, np.arange(200), cfg)
    result = core.hz_to_cents(f0)
    # The guide jumps directly between notes. The take's 300 ms slide should
    # still take 300 ms, even with full correction.
    np.testing.assert_allclose(result, take.cents + 50)


def test_large_change_in_note_correction_glides_and_keeps_note_centres():
    take, notes = legato()
    notes[0].target, notes[1].target = 5590, 6010
    cfg = core.load_config()
    cfg["repair"]["strength"] = 1.0
    f0 = target.build(take, notes, [(0, 2)], cfg)
    cents = core.hz_to_cents(f0)
    np.testing.assert_allclose(cents[[50, 150]], [5590, 6010])
    assert 0 < np.max(np.diff(cents - take.cents)) < 30


def test_touching_edits_share_a_join_and_outer_edges_return_to_sung_pitch(monkeypatch):
    take, _ = legato()
    s = SimpleNamespace(source="vocal", an=SimpleNamespace(track=take, notes=[]), take=np.full(server.SR * 2, 0.25, dtype=np.float32))
    monkeypatch.setattr(server, "_edit_f0", lambda s, e: core.cents_to_hz(take.cents + (100 if e.id == "a" else 130)))
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b]})
    a = server.Edit(id="a", start=.3, end=1)
    b = server.Edit(id="b", start=1, end=1.7)
    result = server._render_full(s, [a, b])
    correction = core.hz_to_cents(result["f0"]) - take.cents
    np.testing.assert_allclose(correction[:31], 0, atol=1e-8)
    np.testing.assert_allclose(correction[169:], 0, atol=1e-8)
    assert np.all(correction[96:105] >= 100 - 1e-8)
    assert np.max(np.abs(np.diff(correction))) < 30
    # Raising Glide on a fix should reach the join between edits as well as the notes inside it.
    longer = b.model_copy(update={"transition_ms": 220})
    smooth = core.hz_to_cents(server._render_full(s, [a, longer])["f0"]) - take.cents
    assert np.max(np.abs(np.diff(smooth[87:113]))) < np.max(np.abs(np.diff(correction[87:113])))
    np.testing.assert_allclose(smooth[[65, 135]], [100, 130])


def test_manual_group_moves_only_its_selected_notes(monkeypatch):
    cents = np.repeat([5709.0, 5814.0, 5932.0], 100)
    track = SimpleNamespace(cents=cents, f0=core.cents_to_hz(cents), times=np.arange(300) / 100)
    notes = [Note(i, i + 1, 57 + i, centre=cents[i * 100]) for i in range(3)]
    take = SimpleNamespace(source="vocal", an=SimpleNamespace(track=track, notes=notes), take=np.full(server.SR * 3, 0.25))
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b]})
    prior = server.Edit(id="prior", start=0.25, end=0.85, method="manual", strength=1, targets={"0": 5750})
    group = server.Edit(id="group", start=0, end=3, method="manual", strength=1, note_scope=[0, 2],
                        targets={"0": 5809, "2": 6032})
    result = server._render_full(take, [prior, group])
    fixed = core.hz_to_cents(result["f0"])
    np.testing.assert_allclose(fixed[[50, 250]] - cents[[50, 250]], 100)
    np.testing.assert_array_equal(result["f0"][100:200], track.f0[100:200])
    assert result["rendered"] == [(0, 1), (2, 3)]
    assert server._owner(result["pitch_edits"], 0.5) == "group"
