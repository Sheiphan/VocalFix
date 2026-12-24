"""Pitch shifting for drums and whole mixes, where there is no single voice to re-sing.

The sound is stretched with a phase vocoder and then resampled back to its own length, which moves its pitch. Bins
around each spectral peak turn together, so tones stay solid. Attacks are copied at their own speed with their own
phases, so they stay sharp. Both channels of a stereo sound turn by the same angle, so its image holds still.

    y = shift(x, 300, onsets=[0.5, 1.0])   # up three semitones, same length and channels
"""
import librosa
import numpy as np

SR = 44100


def _positions(n, ratio, onsets, before, after):
    """(output, source) sample breakpoints. Around each attack the map runs at speed 1; the rest takes the change."""
    out, src = [0.0], [0.0]
    for o in sorted(onsets):
        if not 0 <= o < n:
            continue
        a, b = max(0.0, o - before), min(n, o + after)
        oa, ob = o * ratio - (o - a), o * ratio + (b - o)
        ds, do = a - src[-1], oa - out[-1]
        if a > 0 and not (ds > 64 and do > 64 and 0.3 < do / ds < 3.3):
            continue                                # too close to the last attack to give way in between
        if n - b > 64 and not 0.3 < (n * ratio - ob) / (n - b) < 3.3:
            continue
        if a > 0:
            out.append(oa)
            src.append(a)
        out.append(ob)
        src.append(b)
    if src[-1] < n:
        out.append(n * ratio)
        src.append(float(n))
    return np.array(out), np.array(src)


def _regions(power):
    """For each bin, the spectral peak it belongs to."""
    p = np.pad(power, 2)
    mid = p[2:-2]
    peaks = np.flatnonzero((mid > p[1:-3]) & (mid >= p[3:-1]) & (mid > p[:-4]) & (mid >= p[4:]))
    if not len(peaks):
        return np.arange(len(power))
    return peaks[np.searchsorted((peaks[1:] + peaks[:-1]) / 2, np.arange(len(power)))]


def shift(audio, cents, onsets=(), n_fft=4096):
    """Move the pitch by cents. audio is (samples,) or (samples, channels); onsets are attack times in seconds."""
    x = np.asarray(audio, dtype=np.float64)
    if abs(cents) < 0.5 or len(x) < 32:
        return np.array(audio, copy=True)
    flat = x.ndim == 1
    x = x[:, None] if flat else x
    n, ratio = len(x), 2 ** (cents / 1200)
    hop, half = n_fft // 4, n_fft // 2
    total = int(np.ceil(n * ratio))
    marks = [t * SR for t in onsets]
    out_at, src_at = _positions(n, ratio, marks, half, 0.02 * SR)
    steps = np.arange(0, total + half + hop, hop)
    at = np.round(np.where(steps <= out_at[-1], np.interp(steps, out_at, src_at), n + steps - out_at[-1])).astype(int)
    fresh = np.zeros(len(steps), bool)              # frames that start again from the recording's own phases
    fresh[0] = True
    for o in marks:
        if np.any(np.abs(np.interp(o * ratio, out_at, src_at) - o) < 1):
            fresh[min(len(steps) - 1, int(np.searchsorted(steps, o * ratio - half)))] = True
    pad = n_fft + hop
    padded = np.pad(x, ((pad, pad + n_fft), (0, 0)))
    window = np.hanning(n_fft + 1)[:-1]
    out = np.zeros((steps[-1] + n_fft, x.shape[1]))
    norm = np.zeros(len(out))
    frame = lambda p: np.fft.rfft(padded[p - half + pad:p + half + pad].T * window)        # noqa: E731
    was = None
    for k, p in enumerate(np.minimum(at, n + half)):
        now = frame(p)
        if not fresh[k]:
            turn = (was * np.conj(frame(p - hop))).sum(0)
            size = np.abs(turn)
            turn = np.where(size > 1e-20, turn / np.maximum(size, 1e-20), 1.0)
            now = now * turn[_regions((np.abs(now) ** 2).sum(0))]
        was = now
        out[steps[k]:steps[k] + n_fft] += (np.fft.irfft(now, n_fft) * window).T
        norm[steps[k]:steps[k] + n_fft] += window ** 2
    stretched = (out / np.maximum(norm, 1e-3)[:, None])[half:half + total]
    y = librosa.resample(stretched, orig_sr=ratio * SR, target_sr=SR, axis=0)
    y = np.pad(y, ((0, max(0, n - len(y))), (0, 0)))[:n]
    return (y[:, 0] if flat else y).astype(np.asarray(audio).dtype, copy=False)


def shift_part(audio, start, end, cents, onsets=(), fade_s=0.01, sharp=False, n_fft=4096):
    """The same sound with only start..end (seconds) moved. sharp: the part begins with an attack, so nothing before
    it is faded in."""
    n = len(audio)
    a, b = max(0, int(round(start * SR))), min(n, int(round(end * SR)))
    fade = int(fade_s * SR)
    lead = min(a, int(0.002 * SR) if sharp else fade)
    tail = min(n - b, fade)
    i, j = a - lead, b + tail
    if j - i < 64:
        return audio
    part = shift(audio[i:j], cents, [t - i / SR for t in onsets if start - 1e-6 <= t < end], n_fft)
    ramp = np.ones(j - i)
    if lead:
        ramp[:lead] = np.linspace(0, 1, lead)
    if tail:
        ramp[-tail:] = np.linspace(1, 0, tail)
    ramp = ramp if audio.ndim == 1 else ramp[:, None]
    out = np.array(audio, copy=True)
    out[i:j] = audio[i:j] * (1 - ramp) + part * ramp
    return out


def attack(audio, start, end, reach=0.08):
    """When the sound really starts, in seconds. Detected starts can come a little before the attack."""
    i = max(0, int(start * SR))
    x = np.abs(np.asarray(audio[i:max(i + 64, int(min(end, start + reach) * SR))], dtype=np.float64))
    if not len(x) or x.max() < 1e-5:
        return start
    first = int(np.argmax(x > 0.25 * x.max()))
    quiet = x[:max(1, first - 88)]                   # already sounding before it: the start was right
    return start if len(quiet) < 88 or quiet.max() > 0.12 * x.max() else max(start, (i + first - 88) / SR)


def hit_pitch(audio, start, end, low=30.0, high=1000.0):
    """The note a drum rings at in MIDI cents, or None when it has no clear pitch."""
    start = attack(audio, start, end)
    x = np.asarray(audio[int((start + 0.02) * SR):int(min(end, start + 0.6) * SR)], dtype=np.float64)
    if len(x) < 0.05 * SR:
        return None
    x = x - x.mean()
    loud = np.sqrt(np.convolve(x ** 2, np.ones(441) / 441, mode="same"))
    ringing = np.flatnonzero(loud > 0.1 * loud.max())
    x = x[:ringing[-1] + 1] / np.maximum(loud[:ringing[-1] + 1], 1e-6) if len(ringing) else x
    n = len(x)                                      # evened out, so a fast decay doesn't look like noise
    if n < 2 * SR / 400:
        return None
    spec = np.fft.rfft(x, 2 * n)
    match = np.fft.irfft(np.abs(spec) ** 2)[:n]
    energy = np.cumsum(x ** 2)
    lags = np.arange(n)
    scale = np.sqrt(np.maximum(energy[n - 1 - lags] * (energy[-1] - np.r_[0, energy[:-1]]), 1e-12))
    match = match / scale
    lo, hi = int(SR / high), min(int(SR / low), int(n * 0.6))
    if hi - lo < 4:
        return None
    seg = match[lo:hi]
    peaks = np.flatnonzero((seg[1:-1] > seg[:-2]) & (seg[1:-1] >= seg[2:])) + 1
    if not len(peaks) or seg[peaks].max() < 0.7:
        return None
    k = lo + int(peaks[np.flatnonzero(seg[peaks] >= 0.92 * seg[peaks].max())[0]])
    a, b, c = match[k - 1:k + 2]
    lag = k + 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else k
    return round(float(6900 + 1200 * np.log2(SR / lag / 440)), 1)
