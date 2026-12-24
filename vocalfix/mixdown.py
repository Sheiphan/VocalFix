"""A quick, clean mix of a finished vocal over its backing: enough to judge a take, not a master."""
import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, fftconvolve, lfilter, resample_poly, sosfilt

from vocalfix import measure

SR = 44100


def _filter(x, hz, kind, order=2):
    return sosfilt(butter(order, hz, kind, fs=SR, output="sos"), x, axis=0)


def _bell(x, hz, db, q):
    a, w = 10 ** (db / 40), 2 * np.pi * hz / SR
    s = np.sin(w) / (2 * q)
    num, den = np.array([1 + s * a, -2 * np.cos(w), 1 - s * a]), np.array([1 + s / a, -2 * np.cos(w), 1 - s / a])
    return lfilter(num / den[0], den / den[0], x)


def _level_db(x, seconds):
    n = max(1, int(seconds * SR))
    return 10 * np.log10(np.maximum(uniform_filter1d(x ** 2, n), 0) + 1e-12)


def _compress(x, threshold, ratio, attack, release, step=44):
    want = np.minimum(0, (threshold - _level_db(x, 0.01)) * (1 - 1 / ratio))[::step]
    gain, now = np.empty_like(want), 0.0
    down, up = np.exp(-step / (attack * SR)), np.exp(-step / (release * SR))
    for i, w in enumerate(want):
        keep = down if w < now else up
        now = keep * now + (1 - keep) * w
        gain[i] = now
    return x * 10 ** (np.interp(np.arange(len(x)), np.arange(len(gain)) * step, gain) / 20)


def _room(x, seconds, wait, seed):
    rng, t = np.random.default_rng(seed), np.arange(int(seconds * 1.3 * SR)) / SR
    tail = rng.standard_normal((len(t), 2)) * (np.exp(-6.9 * t / seconds) * np.minimum(1, t / 0.006))[:, None]
    tail = _filter(_filter(tail, 7000, "low"), 300, "high")
    tail = np.vstack([np.zeros((int(wait * SR), 2)), tail / np.sqrt((tail ** 2).sum(0))])
    return np.stack([fftconvolve(x, tail[:, c])[:len(x)] for c in (0, 1)], 1)


def _voice(x, n, reverb):
    """High-pass, a little less mud, a little more presence, gentle compression, a short room."""
    x = np.pad(np.asarray(x, dtype=np.float64), (0, max(0, n - len(x))))[:n]
    x = _bell(_bell(_filter(x, 85, "high"), 300, -1.5, 0.9), 3200, 2, 0.8)
    hiss = _filter(x, [5500, 11000], "band")
    loud = np.abs(x) > 0.01
    if not loud.any():
        raise ValueError("That vocal is silent.")
    x = (x - hiss * (1 - 10 ** (np.clip((-34 - _level_db(hiss, 0.005)) * 0.6, -7, 0) / 20)))
    x *= 0.1 / np.sqrt((x[loud] ** 2).mean())
    x = _compress(_compress(x, -22, 2.5, 0.008, 0.12), -17, 2, 0.02, 0.25)
    dry = np.stack([x, x], 1) * np.sqrt(0.5)
    return (dry + 0.13 * reverb * _room(x, 1.5, 0.028, 5) if reverb else dry), x


def _limit(x, ceiling_db=-1.2):
    peak = np.abs(resample_poly(x, 4, 1, axis=0)).max(1)[:4 * len(x)].reshape(-1, 4).max(1)
    gain = np.minimum(1, 10 ** (ceiling_db / 20) / np.maximum(peak, 1e-9))
    return x * uniform_filter1d(minimum_filter1d(gain, 265), 265)[:, None]


def _loudness(x, what):
    value = measure.loudness(x)
    if value is None:
        raise ValueError(f"{what} is silent, or shorter than half a second.")
    return value


def mix(vocal, backing, reference=None, vocal_db=5.0, reference_db=-11.0, reverb=1.0, target=-14.0, others=()):
    """vocal and reference are mono, backing is (n, 2); all start together. vocal_db: how much louder the vocal is
    than the backing. reference_db: how loud the reference sits against the vocal. others: more voices, as
    (audio, dB against the vocal, pan from -1 to 1)."""
    n = max(len(backing), len(vocal))
    backing = np.pad(np.asarray(backing, dtype=np.float64), ((0, n - len(backing)), (0, 0)))
    lead, dry = _voice(vocal, n, reverb)
    middle = _filter(backing, [900, 4500], "band")       # a small dip where the words are, only while they sound
    dip = 10 ** (-2 * np.clip(np.sqrt(np.maximum(uniform_filter1d(dry ** 2, 4410), 0)) / 0.1, 0, 1) / 20)
    backing = backing - middle * (1 - dip)[:, None]
    level = _loudness(lead, "The vocal")
    out = lead + backing * 10 ** ((level - vocal_db - _loudness(backing, "The backing")) / 20)
    if reference is not None:
        under, _ = _voice(reference, n, reverb)
        out += under * 10 ** ((level + reference_db - _loudness(under, "The reference")) / 20)
    for audio, db, pan in others:
        voice, _ = _voice(audio, n, reverb)
        angle = (pan + 1) * np.pi / 4
        out += voice * np.array([np.cos(angle), np.sin(angle)]) * np.sqrt(2) * 10 ** ((level + db - _loudness(voice, "A track")) / 20)
    for _ in range(3):
        out = _limit(out * 10 ** ((target - _loudness(out, "The mix")) / 20))
    return out
