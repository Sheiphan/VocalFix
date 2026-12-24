"""Timing that follows the reference syllable by syllable."""
import numpy as np
import pytest

from vocalfix import notetools
from vocalfix.analysis.notes import Note
from vocalfix.cover import align

SR = 44100


def _sung(starts, hz, seconds=4.0):
    """Short vowels with a noisy consonant in front, each vowel with its own colour."""
    rng = np.random.default_rng(3)
    y = np.zeros(int(seconds * SR))
    for k, start in enumerate(starts):
        t = np.arange(int(.22 * SR)) / SR
        colour = 2 + 3 * (k % 4)
        note = sum(np.sin(2 * np.pi * hz * h * t) / (1 + abs(h - colour)) for h in range(1, 16)) * np.exp(-6 * t)
        i = int(start * SR)
        y[i:i + len(t)] += .15 * note
        y[i - int(.03 * SR):i] += .05 * rng.standard_normal(int(.03 * SR))
    return y


def test_each_syllable_finds_its_own_counterpart_at_another_pitch():
    theirs = np.array([.5, .8, 1.1, 1.6, 1.9, 2.2, 2.8, 3.1])
    late = np.array([0, .04, .10, .09, .05, 0, -.05, .03])
    mine = theirs + late
    mapping = align.syllables(_sung(mine, 220), _sung(theirs, 262), 0, 400)
    found = np.array([align.counterpart(mapping, t) for t in mine])
    assert np.abs(found - theirs).max() < .025
    assert (np.diff(mapping) >= -1e-6).all()


def test_follow_keeps_linked_notes_together_and_leaves_unmatched_ones():
    n = lambda a, b, i: Note(start=a, end=b, midi_game=60.0, centre=0.0, uid=i)      # noqa: E731
    notes = [n(0, .5, 0), n(.5, 1, 1), n(1.5, 2, 2), n(2.5, 3, 3)]
    out = notetools.follow(notes, {0: 0.0, 1: .5, 2: 1.5, 3: 2.5}, {0: .02, 1: .4, 2: None, 3: 3.5}, strength=.5)
    assert out == {0: {"dt_start": .01, "dt_end": -.05}, 1: {"dt_start": -.05, "dt_end": -.05}}


def test_a_short_file_still_aligns():
    y = _sung([.1], 220, .5)[:900]
    assert len(align.syllables(y, y, 0, 3)) == 3
    assert align.counterpart(np.array([]), 1.0) == pytest.approx(1.0)


def test_moving_syllables_leaves_no_silent_holes_and_plays_each_burst_once():
    from vocalfix.render import stretch
    t = np.arange(2 * SR) / SR
    hum = .1 * sum(np.sin(2 * np.pi * 180 * h * t) / h for h in range(1, 8))
    burst_at = 1.003                                                # just off the 10 ms grid
    i = int(burst_at * SR)
    y = hum.copy()
    y[i - int(.05 * SR):i] *= .15
    y[i:i + 90] += .6 * np.random.default_rng(1).standard_normal(90)
    f0 = np.full(200, 180.0)
    f0[96:101] = 0
    for moved in (.04, .08, -.05):
        spans = [stretch.knots(0.2, 1.8, [(1.0, 1.0 + moved)])]
        out = stretch.warp_audio(y, stretch.time_map(spans, y, f0, 2.0), spans, f0)
        level = np.sqrt(np.convolve(out ** 2, np.ones(66) / 66, "valid"))
        assert level[int(.1 * SR):-int(.1 * SR)].min() > 1e-4
        loud = np.flatnonzero(np.abs(np.diff(out, 2)) > .5)
        assert len(loud) and loud[-1] - loud[0] < 200                # one burst, not two
        assert abs(loud[0] / SR - (burst_at + moved)) < .012
