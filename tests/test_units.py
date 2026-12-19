"""Fast unit tests on synthetic pitch lines (no models)."""
import numpy as np

from vocalfix import core
from vocalfix.analysis import key as keymod
from vocalfix.analysis.notes import Note, _dwell_centre, decompose
from vocalfix.analysis.pitch import PitchTrack
from vocalfix.curve import target as targetmod

FS = 100


def make_track(cents):
    f0 = core.cents_to_hz(cents)
    n = len(f0)
    return PitchTrack(times=np.arange(n) / FS, f0=f0, conf=np.ones(n), f0_swift=f0.copy(),
                      uncertain=np.zeros(n, bool))


def test_cents_roundtrip():
    hz = np.array([110.0, 220.0, 440.0, 0.0])
    c = core.hz_to_cents(hz)
    assert np.allclose(c[:3], [4500, 5700, 6900])
    assert np.allclose(core.cents_to_hz(c)[:3], hz[:3]) and core.cents_to_hz(c)[3] == 0


def test_vibrato_detected_and_not_shaky():
    cfg = core.load_config()
    t = np.arange(150) / FS                                   # 1.5 s note
    cents = 5700 + 40 * np.sin(2 * np.pi * 5.5 * t)           # 5.5 Hz, 40 c vibrato
    n = decompose(Note(0.0, 1.5, 57.0), make_track(cents), cfg)
    assert abs(n.vibrato_hz - 5.5) < 0.4
    assert abs(n.vibrato_extent_c - 40) < 6
    assert n.has_vibrato
    assert n.stability_sd < cfg["flags"]["shaky_sd_c"]
    assert abs(n.centre - 5700) < 5


def test_dwell_centre_ignores_scoop():
    scoop = np.linspace(5500, 5700, 25)                       # 250 ms scoop from 2 semitones below
    held = 5700 + np.random.default_rng(0).normal(0, 3, 60)
    assert abs(_dwell_centre(np.concatenate([scoop, held])) - 5700) < 5
    assert np.median(np.concatenate([scoop, held])) < 5700    # a plain median would be pulled down


def test_key_detection_c_major():
    notes = []
    for i, m in enumerate([60, 62, 64, 65, 67, 69, 71, 72, 67, 64, 60, 60]):
        n = Note(i * 0.5, i * 0.5 + 0.45, m)
        n.centre = m * 100.0
        notes.append(n)
    k = keymod.detect(notes)
    assert k["name"] in ("C major", "A minor")                # relative keys share the scale
    assert sorted(k["scale_pcs"]) == [0, 2, 4, 5, 7, 9, 11]
    assert abs(k["offset"]) < 1


def test_target_curve_moves_centre_keeps_vibrato_and_leaves_outside_alone():
    cfg = core.load_config()
    cfg["repair"]["strength"] = 1.0
    t = np.arange(300) / FS
    cents = np.full(300, 5700.0)
    cents[100:200] = 5740 + 30 * np.sin(2 * np.pi * 5.5 * t[100:200])   # note 2 sung 40 c sharp, with vibrato
    tr = make_track(cents)
    notes = [Note(0.0, 1.0, 57), Note(1.0, 2.0, 57), Note(2.0, 3.0, 57)]
    for n in notes:
        decompose(n, tr, cfg)
        n.target = 5700.0
    f0_new = targetmod.build(tr, notes, [(0.95, 2.05)], cfg)
    new = core.hz_to_cents(f0_new)
    body = new[115:185]
    assert abs(np.median(body) - 5700) < 3                     # centre pulled to target
    orig_ext = np.std(cents[115:185] - np.median(cents[115:185]))
    assert np.std(body - np.median(body)) > 0.8 * orig_ext     # vibrato kept (humanize 1)
    assert np.allclose(new[:90], cents[:90]) and np.allclose(new[210:], cents[210:])  # outside untouched
