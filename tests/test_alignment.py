from types import SimpleNamespace

import numpy as np
import pytest

from vocalfix.cover import align


def test_silent_tracks_prefer_zero_lag():
    assert align._xcorr_lag(np.zeros(120), np.zeros(80)) == 0


@pytest.mark.parametrize("offset", [-45, 0, 45])
def test_alignment_handles_leading_silence_and_short_references(monkeypatch, offset):
    phrase = np.arange(60, dtype=float) * 12 + 5700
    take = np.pad(phrase, (max(0, offset), 50), constant_values=np.nan)
    reference = np.pad(phrase, (max(0, -offset), 0), constant_values=np.nan)
    monkeypatch.setattr(align, "_mfcc", lambda audio, sr, frames: np.ones((frames, 1)))
    mapping, lag = align.align(None, SimpleNamespace(cents=take), None, SimpleNamespace(cents=reference))
    assert lag == offset
    assert len(mapping) == len(take)
    assert np.all(np.diff(mapping) >= 0)
    assert mapping[-1] == len(reference) - 1
    voiced = np.flatnonzero(np.isfinite(take))
    np.testing.assert_array_equal(mapping[voiced], voiced - offset)
