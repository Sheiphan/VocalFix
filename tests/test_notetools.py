"""Per-note shaping, note assignment, macros and MIDI."""
from types import SimpleNamespace

import numpy as np
import pytest

from vocalfix import core, notetools
from vocalfix.analysis.notes import Note
from vocalfix.app import server
from vocalfix.app.server import Edit, NoteShape

SR = server.SR


@pytest.fixture
def take(monkeypatch):
    """Three one-second notes: two linked, a 0.2 s pause, then a third."""
    n = 340
    cents = np.full(n, np.nan)
    t = np.arange(n) / 100
    for a, b, c in ((0, 100, 5740), (100, 200, 5920), (220, 320, 6110)):
        cents[a:b] = c + 20 * np.sin(2 * np.pi * 5 * t[a:b])
    f0 = core.cents_to_hz(cents)
    track = server.pitchmod.PitchTrack(t, f0, np.ones(n), f0.copy(), np.zeros(n, bool))
    audio = np.zeros(n * SR // 100, dtype=np.float32)
    clock = np.arange(len(audio)) / SR
    for a, b, hz, level in ((0, 1, 225, .1), (1, 2, 250, .4), (2.2, 3.2, 279, .2)):
        on = (clock >= a) & (clock < b)
        audio[on] = level * np.sin(2 * np.pi * hz * clock[on])
    notes = [Note(a, b, c / 100, centre=c, vibrato_hz=5, uid=i) for i, (a, b, c) in
             enumerate(((0., 1., 5740.), (1., 2., 5920.), (2.2, 3.2, 6110.)))]
    monkeypatch.setattr(server, "RENDERERS", {"hifigan": lambda audio, times, f0, a, b: audio[a:b].copy()})
    return SimpleNamespace(source="vocal", take=audio, orig=None, events=[], raw_f0=f0.copy(), beats=None, take_name="take.wav",
                           auto_notes=notes, an=SimpleNamespace(track=track, notes=notes,
                                                                key={"offset": 0, "scale_pcs": [0, 2, 4, 5, 7, 9, 11]}))


def shaped(shapes, **kw):
    return Edit(id="note-shape", start=0, end=3.4, method="notes", strength=1, transition_ms=30,
                shapes={k: NoteShape(**v) for k, v in shapes.items()}, **kw)


def rms(x, a, b):
    return np.sqrt(np.mean(np.asarray(x[int(a * SR):int(b * SR)], dtype=float) ** 2))


def test_modulation_changes_one_note_only(take):
    cents = core.hz_to_cents(server._render_full(take, [shaped({"1": {"vibrato": 0}})])["f0"])
    assert np.ptp(cents[130:170]) < 8
    np.testing.assert_allclose(cents[:100], take.an.track.cents[:100])
    inverted = core.hz_to_cents(server._render_full(take, [shaped({"1": {"vibrato": -1}})])["f0"])
    np.testing.assert_allclose(inverted[130:170] - 5920, -(take.an.track.cents[130:170] - 5920), atol=4)


def test_shape_adds_to_a_pitch_fix_and_strength_scales_it(take):
    manual = Edit(id="m", start=1, end=2, method="manual", strength=1, targets={"1": 6000})
    edit = shaped({"1": {"pitch": 40}}).model_copy(update={"strength": 0.5})
    cents = core.hz_to_cents(server._render_full(take, [manual, edit])["f0"])
    assert np.median(cents[130:170]) == pytest.approx(6020, abs=3)


def test_gain_mute_and_fades_leave_other_notes_alone(take):
    out = server._render_full(take, [shaped({"0": {"gain_db": 6}, "2": {"mute": True}})])["out"]
    assert rms(out, .2, .8) / rms(take.take, .2, .8) == pytest.approx(10 ** (6 / 20), rel=.01)
    np.testing.assert_array_equal(out[int(1.2 * SR):int(1.9 * SR)], take.take[int(1.2 * SR):int(1.9 * SR)])
    assert np.abs(out[int(2.3 * SR):int(3.1 * SR)]).max() < 1e-4
    out = server._render_full(take, [shaped({"2": {"fade_in": .5, "fade_out": .3}})])["out"]
    assert rms(out, 2.2, 2.25) < .4 * rms(out, 2.7, 2.8) and rms(out, 3.15, 3.2) < .5 * rms(out, 2.7, 2.8)


def test_formant_shift_moves_the_envelope_not_the_pitch():
    f0, t = 150, np.arange(SR) / SR
    x = sum(np.exp(-((k * f0 - 1000) / 250) ** 2) * np.sin(2 * np.pi * k * f0 * t) for k in range(1, 30)).astype(np.float32)
    y = notetools.shift_formants(x, lambda s: np.full(np.shape(s), 400.0), lambda s: np.full(np.shape(s), 150.0))
    mag = lambda v: np.abs(np.fft.rfft(v[SR // 4:SR // 4 + SR // 2]))      # noqa: E731
    freqs = np.fft.rfftfreq(SR // 2, 1 / SR)
    centroid = lambda m: (m * freqs).sum() / m.sum()                       # noqa: E731
    assert centroid(mag(y)) > centroid(mag(x)) * 1.12
    assert freqs[np.argmax(mag(y))] % f0 == pytest.approx(0, abs=3)


def test_note_timing_moves_a_note_and_holds_its_neighbours(take):
    r = server._render_full(take, [shaped({"2": {"dt_start": .1, "dt_end": .1}})])
    assert r["timed"] == [(2.0, 3.4)]
    f0 = r["track"].f0
    assert np.flatnonzero(f0[200:] > 0)[0] + 200 == pytest.approx(230, abs=2)
    np.testing.assert_array_equal(r["out"][:int(1.9 * SR)], take.take[:int(1.9 * SR)])
    # a linked boundary moves both notes
    spans = notetools.timing_edits(take.an.notes, {"1": NoteShape(dt_start=-.1)}, 3.4)
    assert spans == [(0.0, 2.0, [(1.0, pytest.approx(.9))])]


def test_quantize_and_level(take):
    out = notetools.quantize(take.an.notes, {0, 1, 2}, [0, 1, 2.1, 3], strength=.5)
    assert out[2] == {"dt_start": -.05, "dt_end": -.05} and out[1]["dt_start"] == 0
    gains = notetools.leveling(take.take, take.an.notes, {0, 1, 2}, quiet=1, loud=0)
    assert gains[0] > 0 and gains[1] == 0


def test_split_merge_and_saved_edits_follow(take):
    edits = [Edit(id="m", start=1, end=2, method="manual", targets={"1": 6000}, note_scope=[1]).model_dump(),
             shaped({"1": {"dt_end": .1, "vibrato": .5}}).model_dump()]
    before = take.an.notes
    spec = notetools.reassign(notetools.assignment(before), "split", [1], take.an.track, before, at=1.5)
    server._set_notes(take, spec, core.load_config())
    assert [(n.uid, n.start, n.end) for n in take.an.notes] == [(0, 0, 1), (1, 1, 1.5), (3, 1.5, 2), (2, 2.2, 3.2)]
    moved = notetools.remap_edits(edits, before, take.an.notes)
    assert moved[0]["note_scope"] == [1, 3] and set(moved[0]["targets"]) == {"1", "3"}
    assert moved[1]["shapes"]["1"]["dt_end"] == 0 and moved[1]["shapes"]["3"]["dt_end"] == .1
    cents = core.hz_to_cents(server._render_full(take, [Edit(**moved[0]).model_copy(update={"strength": 1.0})])["f0"])
    assert np.median(cents[160:190]) == pytest.approx(6000, abs=10)
    halves = take.an.notes
    spec = notetools.reassign(notetools.assignment(halves), "merge", [1, 3], take.an.track, halves)
    server._set_notes(take, spec, core.load_config())
    assert [n.uid for n in take.an.notes] == [0, 1, 2]
    merged = notetools.remap_edits(moved, halves, take.an.notes)[1]["shapes"]
    assert set(merged) == {"1"} and merged["1"]["dt_end"] == .1 and merged["1"]["vibrato"] == .5
    with pytest.raises(ValueError, match="pause|neighbour"):
        notetools.reassign(spec, "merge", [0, 2], take.an.track, take.an.notes)


def test_hard_separation_steps_and_octave_override(take):
    edit = Edit(id="m", start=0, end=2, method="manual", strength=1, transition_ms=120, targets={"0": 5740, "1": 6020})
    soft = server._render_full(take, [edit])["f0"]
    spec = notetools.reassign(notetools.assignment(take.an.notes), "glide", [1], take.an.track, take.an.notes, value=0)
    server._set_notes(take, spec, core.load_config())
    hard = core.hz_to_cents(server._render_full(take, [edit])["f0"]) - take.an.track.cents
    np.testing.assert_allclose(hard[[98, 101]], [0, 100], atol=1)
    assert abs((core.hz_to_cents(soft) - take.an.track.cents)[99] - 0) > 20
    spec = notetools.reassign(spec, "octave", [2], take.an.track, take.an.notes, value=-1)
    server._set_notes(take, spec, core.load_config())
    assert take.an.notes[2].centre == pytest.approx(4910, abs=5)
    assert take.an.notes[0].centre == 5740


def test_centering_can_include_edited_notes_and_prioritise(take):
    manual = Edit(id="m", start=1, end=2, method="manual", strength=1, targets={"1": 5960})
    spec = server.Centering(notes=[1], include_edited=True)
    center = Edit(id="pitch-center", start=0, end=3.4, method="center", strength=1, centering=spec)
    cents = core.hz_to_cents(server._render_full(take, [manual, center])["f0"])
    assert np.median(cents[130:170]) == pytest.approx(6000, abs=3)
    spec = server.Centering(notes=[], prioritize=True)
    small, large = (server._center_amount(spec, .5, e) for e in (5, 60))
    assert .5 < small < large < 1 and server._center_amount(spec, 0, 60) == 0 and server._center_amount(spec, 1, 60) == 1


def test_midi_follows_edits(take):
    edits = [Edit(id="m", start=1, end=2, method="manual", strength=1, targets={"1": 6200}), shaped({"2": {"mute": True}})]
    data = server._midi(take, server.MidiReq(edits=edits, tempo=60))
    assert data[:4] == b"MThd"
    ons = [data[i + 1] for i in range(22, len(data) - 2) if data[i] == 0x90 and data[i + 2]]
    assert ons == [57, 62]


def test_attack_speed_moves_the_body_and_keeps_the_ends(take):
    edit = shaped({"2": {"attack": 2}})
    r = server._render_full(take, [edit])
    assert float(server.stretch.forward(r["bp"], 2.32)) == pytest.approx(2.26, abs=.005)
    assert float(server.stretch.forward(r["bp"], 3.2)) == pytest.approx(3.2, abs=1e-6)


def test_trill_splits_into_its_notes_and_vibrato_does_not(take):
    t = np.arange(100) / 100
    f0 = take.an.track.f0.copy()
    f0[:100] = core.cents_to_hz(np.where((t * 5).astype(int) % 2, 5900.0, 5700.0))
    track = server.replace(take.an.track, f0=f0)
    spec = notetools.reassign(notetools.assignment(take.an.notes), "trill", [0], track, take.an.notes)
    assert [s["start"] for s in spec if s["start"] < 1] == pytest.approx([0, .2, .4, .6, .8], abs=.02)
    with pytest.raises(ValueError, match="No trill"):
        notetools.reassign(notetools.assignment(take.an.notes), "trill", [1], track, take.an.notes)


def test_sibilants_are_found_and_balanced(take):
    rng = np.random.default_rng(0)
    a, b = int(2.05 * SR), int(2.18 * SR)
    noise = np.diff(rng.normal(0, .1, b - a + 1))
    take.take[a:b] = noise
    take.events = notetools.unvoiced_events(take.take, take.an.track.f0)
    assert any(e["kind"] == "sibilant" and 2.0 <= e["start"] <= 2.1 for e in take.events)
    out = server._render_full(take, [shaped({"2": {"sibilant_db": -12}})])["out"]
    assert rms(out, 2.09, 2.14) / rms(take.take, 2.09, 2.14) == pytest.approx(10 ** (-12 / 20), rel=.1)
    np.testing.assert_array_equal(out[int(2.4 * SR):int(3 * SR)], take.take[int(2.4 * SR):int(3 * SR)])
