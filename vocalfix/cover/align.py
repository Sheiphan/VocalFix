"""Time-align my take to the original vocal (10 ms frames) with banded DTW.

Cost per frame pair = pitch term (capped, octave-folded) + voicing mismatch + weak MFCC term
(the singers differ, so MFCC only helps with consonant/vowel timing).
Returns, for every frame of my take, the matching (fractional) frame of the original.
"""
import librosa
import numpy as np
from numba import njit
from scipy.signal import correlate

from vocalfix import core


def _mfcc(audio, sr, n_frames):
    hop = int(sr * core.FRAME_S)
    m = librosa.feature.mfcc(y=np.asarray(audio, dtype=np.float32), sr=sr, n_mfcc=20, hop_length=hop)[1:]
    m = m[:, :n_frames]
    if m.shape[1] < n_frames:
        m = np.pad(m, ((0, 0), (0, n_frames - m.shape[1])), mode="edge")
    m = m - m.mean(1, keepdims=True)
    return (m / (np.linalg.norm(m, axis=0, keepdims=True) + 1e-9)).T


def _xcorr_lag(va, vb, maxlag=200):
    """Lag L (frames) such that my frame i best matches original frame i - L."""
    lags = np.arange(max(-maxlag, 1 - len(vb)), min(maxlag, len(va) - 1) + 1)
    # Voicing is binary, so round out FFT noise before comparing ties.
    counts = np.rint(correlate(va, vb)[lags + len(vb) - 1])
    best = lags[counts == counts.max()]
    return int(best[np.argmin(np.abs(best))])


@njit(cache=True)
def _band_path(a, b, ma, mb, lag, band, w_pitch, w_voice, w_mfcc, step_penalty):
    """Return per-frame sums and counts using two cost rows and band-local backpointers."""
    n, m = len(a), len(b)
    width = min(m, 2 * band + 1)
    first = max(0, 1 + lag - band)
    last = min(n - 1, m + lag + band)
    previous = np.empty(width)
    current = np.empty(width)
    steps = np.zeros((last - first + 1, width), dtype=np.int8)
    previous_start = 0
    previous_end = -1

    for i in range(first, last + 1):
        centre = i - lag
        start, end = max(1, centre - band), min(m, centre + band)
        ai = a[i]
        voiced_a = np.isfinite(ai)
        for k in range(end - start + 1):
            j = start + k
            voiced_b = np.isfinite(b[j - 1])
            pitch = 0.0
            if voiced_a and voiced_b:
                delta = abs(ai - b[j - 1])
                folded = abs((delta + 600) % 1200 - 600) + 100
                pitch = min(delta, folded, 300) / 300
            similarity = 0.0
            for feature in range(ma.shape[1]):
                similarity += ma[i, feature] * mb[j - 1, feature]
            cost = w_pitch * pitch + w_voice * (voiced_a != voiced_b) + w_mfcc * (1 - similarity)

            diag = np.inf
            up = np.inf
            if i == first:
                if start > 1:
                    # Allow a leading reference-only section. Prefer the coarse alignment.
                    diag = abs(j - (centre + 1)) * step_penalty
                elif j == 1:
                    diag = 0.0
            else:
                if previous_start <= j - 1 <= previous_end:
                    diag = previous[j - 1 - previous_start]
                if previous_start <= j <= previous_end:
                    up = previous[j - previous_start] + step_penalty
            left = current[k - 1] + step_penalty if k else np.inf
            if diag <= up and diag <= left:
                current[k] = diag + cost
                steps[i - first, k] = 0
            elif up <= left:
                current[k] = up + cost
                steps[i - first, k] = 1
            else:
                current[k] = left + cost
                steps[i - first, k] = 2
        previous, current = current, previous
        previous_start, previous_end = start, end

    i = last
    j = previous_start + np.argmin(previous[:previous_end - previous_start + 1])
    sums = np.zeros(n)
    counts = np.zeros(n, dtype=np.int32)
    while i >= first and j > 0:
        sums[i] += j - 1
        counts[i] += 1
        start = max(1, i - lag - band)
        step = steps[i - first, j - start]
        if step != 2:
            i -= 1
        if step != 1:
            j -= 1
    return sums, counts


def align(my_audio, my_track, orig_audio, orig_track, sr=44100, band_s=0.30, w_pitch=1.0, w_voice=0.6,
          w_mfcc=0.4, step_penalty=0.05):
    a, b = my_track.cents, orig_track.cents
    n, m = len(a), len(b)
    if not n or not m:
        raise ValueError("Both vocal tracks need audio to align.")
    va, vb = np.isfinite(a).astype(float), np.isfinite(b).astype(float)
    lag = _xcorr_lag(va, vb)
    band = max(1, int(band_s / core.FRAME_S))
    ma, mb = _mfcc(my_audio, sr, n), _mfcc(orig_audio, sr, m)
    sums, counts = _band_path(a, b, ma, mb, lag, band, w_pitch, w_voice, w_mfcc, step_penalty)
    matched = np.flatnonzero(counts)
    return np.interp(np.arange(n), matched, sums[matched] / counts[matched]), lag


def warp(values, mapping):
    """Sample a per-frame array of the original at my frames (nearest frame; nan stays nan)."""
    idx = np.clip(np.round(mapping).astype(int), 0, len(values) - 1)
    return values[idx]
