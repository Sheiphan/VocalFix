"""Time-align my take to the original vocal (10 ms frames) with banded DTW.

Cost per frame pair = pitch term (capped, octave-folded) + voicing mismatch + weak MFCC term
(the singers differ, so MFCC only helps with consonant/vowel timing).
Returns, for every frame of my take, the matching (fractional) frame of the original.
"""
import librosa
import numpy as np
from numba import njit
from scipy.ndimage import median_filter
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
def _band_path(a, b, ma, mb, lag, band, w_pitch, w_voice, w_mfcc, step_penalty, pull=0.0):
    """Return per-frame sums and counts using two cost rows and band-local backpointers. pull: what it costs to be at
    the edge of the band instead of in the middle."""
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
            cost = w_pitch * pitch + w_voice * (voiced_a != voiced_b) + w_mfcc * (1 - similarity) + pull * abs(j - 1 - centre) / band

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


def _sound(audio, sr, hop):
    """What each moment sounds like (its spectrum's shape and how sharply it starts), as unit vectors."""
    y = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=22050)
    if len(y) < 1024:
        y = np.pad(y, (0, 1024 - len(y)))
    m = librosa.feature.mfcc(y=y, sr=22050, n_mfcc=20, hop_length=hop, n_fft=1024, n_mels=60, fmax=8000)[1:]
    m = (m - m.mean(1, keepdims=True)) / (m.std(1, keepdims=True) + 1e-9)
    rise = librosa.onset.onset_strength(y=y, sr=22050, hop_length=hop)[:m.shape[1]]
    rise = 3 * np.clip(rise / (np.percentile(rise, 95) + 1e-9), 0, 1.5)
    both = np.vstack([m, rise])
    return (both / (np.linalg.norm(both, axis=0, keepdims=True) + 1e-9)).T.astype(float)


def rises(audio, sr=44100, hop=110):
    """How fast each band gets louder, per 5 ms: where sounds begin, whoever sings them and at whatever pitch."""
    y = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=22050)
    mel = librosa.feature.melspectrogram(y=y, sr=22050, n_fft=512, hop_length=hop, n_mels=32, fmin=150, fmax=9000)
    return np.maximum(np.diff(np.log(mel + 1e-5 * mel.max() + 1e-12), axis=1), 0)


def _local_lags(mine, theirs, lag, half, reach, every, least=0.25):
    """The lag of each stretch of about two seconds, in frames, for every frame of mine. Many syllables at once say
    this far more surely than one, so it keeps the fine alignment from slipping to a neighbouring syllable."""
    at, found = [], []
    for c in range(half, mine.shape[1] - half, every):
        here = mine[:, c - half:c + half]
        energy = np.sqrt((here ** 2).sum())
        likeness = np.zeros(2 * reach + 1)
        for k in range(-reach, reach + 1):
            a = c - half - lag - k
            if energy < 1e-6 or a < 0 or a + 2 * half > theirs.shape[1]:
                continue
            there = theirs[:, a:a + 2 * half]
            likeness[k + reach] = (here * there).sum() / (energy * np.sqrt((there ** 2).sum()) + 1e-9)
        best = int(np.argmax(likeness))
        if likeness[best] > least:
            at.append(c)
            found.append(lag + best - reach)
    if len(at) < 3:
        return np.full(mine.shape[1] + 1, float(lag))
    return np.interp(np.arange(mine.shape[1] + 1), at, median_filter(np.asarray(found, dtype=float), 3, mode="nearest"))


def syllables(my_audio, orig_audio, lag, n_frames, sr=44100, reach_s=0.30, band_s=0.12, pull=0.05):
    """Like align, but by sound alone and in 5 ms steps. A note sung at another pitch still lands on its own
    syllable, which is what timing needs. First how far apart the two are around each moment, then the fine path
    within band_s of that. Leaving the middle costs something (pull): on a held vowel every frame looks like the next, and
    a free path wanders. Returns the original's frame for each 10 ms frame of my take."""
    hop = 110
    step = hop / 22050
    ma, mb = _sound(my_audio, sr, hop), _sound(orig_audio, sr, hop)
    local = _local_lags(rises(my_audio, sr, hop), rises(orig_audio, sr, hop), round(lag * core.FRAME_S / step),
                        round(1.0 / step), round(reach_s / step), round(0.4 / step))
    frames = np.arange(len(ma))
    rough = np.maximum.accumulate(frames - np.interp(frames, np.arange(len(local)), local))      # their frame, roughly
    near = np.clip(np.round(rough).astype(int), 0, len(mb) - 1)
    same = np.zeros(len(ma)), np.zeros(len(ma))         # no pitch: only the sound counts
    sums, counts = _band_path(*same, ma, mb[near], 0, max(1, int(band_s / step)), 0.0, 0.0, 1.0, 0.1, pull)
    matched = np.flatnonzero(counts)
    path = np.interp(np.arange(len(ma)), matched, sums[matched] / counts[matched])
    path = median_filter(np.interp(path, frames, rough), 9)
    return np.interp(np.arange(n_frames) * core.FRAME_S, np.arange(len(ma)) * step, path * step) / core.FRAME_S


def counterpart(mapping, t):
    """When the original sings what I sing at t (s). The middle of a few frames, so one odd match can't move it."""
    a, b = max(0, round(t / core.FRAME_S) - 3), min(len(mapping), round(t / core.FRAME_S) + 7)
    if b <= a:
        return t
    return t + float(np.median(mapping[a:b] - np.arange(a, b))) * core.FRAME_S


def warp(values, mapping):
    """Sample a per-frame array of the original at my frames (nearest frame; nan stays nan)."""
    idx = np.clip(np.round(mapping).astype(int), 0, len(values) - 1)
    return values[idx]
