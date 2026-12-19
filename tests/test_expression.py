"""Expression controls on a corrected note: vibrato, drift, entry (scoop in) and exit (fall off)."""
from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.analysis.notes import Note, decompose
from vocalfix.curve import target as targetmod

FS = 100
CENTRE = 5700.0


def sung_note():
    """A 1.5 s A3: 150 ms scoop from 150 c below, 25 c vibrato at 5.5 Hz, 30 c upward drift, 150 ms fall at the end."""
    n = 150
    t = np.arange(n) / FS
    cents = CENTRE + 25 * np.sin(2 * np.pi * 5.5 * t) + np.linspace(-15, 15, n)
    cents[:15] = np.linspace(CENTRE - 150, CENTRE, 15)
    cents[-15:] = np.linspace(CENTRE, CENTRE - 200, 15)
    pad = np.full(20, np.nan)                 # silence either side
    return np.concatenate([pad, cents, pad])


def setup():
    cents = sung_note()
    track = SimpleNamespace(f0=core.cents_to_hz(cents), times=np.arange(len(cents)) / FS,
                            uncertain=np.zeros(len(cents), bool))
    cfg = core.load_config()
    cfg["repair"].update(strength=1.0, humanize=1.0)
    note = Note(0.2, 1.7, 57)
    decompose(note, track, cfg)
    note.target = CENTRE
    return cents, track, [note], cfg


def run(expression):
    cents, track, notes, cfg = setup()
    out = core.hz_to_cents(targetmod.build(track, notes, [(0.15, 1.75)], cfg, fix_landing=False, expression=expression))
    return cents, out


def test_defaults_change_nothing():
    _, plain = run(None)
    _, ones = run({"drift": 1, "vibrato": 1, "entry": 1, "exit": 1})
    np.testing.assert_allclose(ones, plain, equal_nan=True)


def test_vibrato_zero_removes_vibrato_and_keeps_the_scoop():
    cents, out = run({"vibrato": 0})
    body = out[60:130]
    assert np.std(body - np.polyval(np.polyfit(np.arange(70), body, 1), np.arange(70))) < 4
    assert out[21] < CENTRE - 100                                   # the scoop into the note is still there


def test_vibrato_scales_up():
    cents, plain = run(None)
    _, more = run({"vibrato": 1.5})
    assert np.std(more[60:130]) > 1.3 * np.std(plain[60:130])


def test_drift_zero_flattens_the_body_but_keeps_vibrato():
    _, plain = run(None)
    _, out = run({"drift": 0})
    rise = lambda x: np.mean(x[112:130]) - np.mean(x[50:68])        # means over whole vibrato periods (18 frames)
    assert rise(plain) > 9 and abs(rise(out)) < 3                    # the 30 c drift is gone
    assert np.std(out[58:130]) > 14                                  # vibrato still there


def test_entry_and_exit_soften_only_their_end_of_the_note():
    cents, plain = run(None)
    _, no_entry = run({"entry": 0})
    _, no_exit = run({"exit": 0})
    assert abs(no_entry[21] - CENTRE) < 40 < abs(plain[21] - CENTRE)        # scoop gone
    assert abs(no_entry[165] - plain[165]) < 1                               # fall untouched
    assert abs(no_exit[167] - CENTRE) < 60 < abs(plain[167] - CENTRE)       # fall gone
    assert abs(no_exit[22] - plain[22]) < 1                                  # scoop untouched
    np.testing.assert_allclose(no_entry[70:120], plain[70:120], atol=1)      # body untouched by either
