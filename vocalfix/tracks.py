"""Several vocal takes of one song: lining them up, harmony intervals and the mix."""
import librosa
import numpy as np
from scipy.signal import fftconvolve

from .analysis.key import grid_pitch

RATE = 100                          # onset envelope frames per second


def _attacks(audio, sr):
    y = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=22050)
    env = librosa.onset.onset_strength(y=y, sr=22050, hop_length=22050 // RATE)
    env = np.minimum(env, np.percentile(env, 99))       # one loud click must not decide
    return env - env.mean()


def find_lag(audio, lead, sr, reach=20.0):
    """Seconds that audio runs behind the lead, or None when the two don't clearly line up. Attacks are compared
    rather than pitch, so a harmony lines up as well as a double."""
    a, b = _attacks(audio, sr), _attacks(lead, sr)
    if not a.any() or not b.any():
        return None
    match = fftconvolve(a, b[::-1]) / (np.linalg.norm(a) * np.linalg.norm(b))
    lags = np.arange(len(match)) - (len(b) - 1)
    match = np.where(np.abs(lags) <= reach * RATE, match, -1)
    best = int(np.argmax(match))
    rivals = np.where(np.abs(np.arange(len(match)) - best) > 0.25 * RATE, match, -1)
    if match[best] < 0.25 or match[best] < 1.2 * rivals.max():
        return None
    return lags[best] / RATE * (22050 // RATE * RATE / 22050)


def shift_start(audio, sr, lag):
    """Move audio earlier by lag seconds (later when negative) on its own timeline."""
    n = int(round(abs(lag) * sr))
    return audio[n:] if lag > 0 else np.r_[np.zeros(n, dtype=audio.dtype), audio]


def interval(cents, steps, scale_pcs, offset=0.0, bend=None, stretch=None):
    """The pitch a number of scale steps away. Seven steps is always an octave."""
    octaves, steps = (int(np.sign(steps)), 0) if abs(steps) == 7 else (0, steps)
    if not steps:
        if octaves and stretch:
            base = (cents - offset) / 100
            at = min(range(round(base) - 2, round(base) + 3), key=lambda m: abs(grid_pitch(m, offset, bend, stretch) - cents))
            return cents + grid_pitch(at + 12 * octaves, offset, bend, stretch) - grid_pitch(at, offset, bend, stretch)
        return cents + 1200 * octaves
    ladder = [m for m in range(-12, 140) if m % 12 in scale_pcs]
    pitch = np.array([grid_pitch(m, offset, bend, stretch) for m in ladder])
    at = int(np.argmin(np.abs(pitch - cents)))
    return float(pitch[int(np.clip(at + steps, 0, len(pitch) - 1))])


def audible(tracks):
    """The tracks that sound: the soloed ones if there are any, otherwise all that aren't muted."""
    solo = [t for t in tracks if t["solo"]]
    return solo or [t for t in tracks if not t["mute"]]


def place(audio, gain_db, pan):
    """A track in stereo at a level and position. Equal power, with the middle at full level. A track that is already
    stereo keeps its image, and panning turns down the far side."""
    if audio.ndim == 2:
        return audio * (10 ** (gain_db / 20) * np.array([[min(1.0, 1 - pan), min(1.0, 1 + pan)]]))
    angle = (pan + 1) * np.pi / 4
    return audio[:, None] * (10 ** (gain_db / 20) * np.sqrt(2) * np.array([[np.cos(angle), np.sin(angle)]]))


def add(parts):
    """Sum stereo parts of any length, all starting together. Turned down only if the sum would clip."""
    out = np.zeros((max((len(p) for p in parts), default=0), 2))
    for p in parts:
        out[:len(p)] += p
    peak = float(np.abs(out).max(initial=0))
    return out * min(1.0, 0.98 / peak) if peak > 0 else out
