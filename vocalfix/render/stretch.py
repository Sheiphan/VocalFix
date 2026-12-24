"""Timing edits: move a syllable without moving its neighbours.

A timing edit is a list of anchors (t_src, t_dst) inside a range whose two ends hold still. Between anchors the
time map is piecewise linear, but the change is not spread evenly: vowels and silence absorb it, while consonants
(unvoiced and loud) and the first moments of each voiced onset play at their own speed, so attacks stay crisp.
The audio is then re-timed with WSOLA (waveform-similarity overlap-add), which keeps the pitch and the voice.

    bp = time_map(spans, audio, f0, duration)      # (src, dst) breakpoints over the whole take
    warped = warp_audio(audio, bp, spans)          # same length; identical outside the spans
    f0_out = warp_frames(f0, bp)                   # any 10 ms pitch track, moved onto the output timeline
"""
import numpy as np
from scipy.signal import fftconvolve

from vocalfix import core

SR = 44100
FRAME = core.FRAME_S


def knots(start, end, anchors, amount=1.0, min_gap=0.02):
    """The (src, dst) points of one timing edit, ends held, anchors scaled by the timing strength (amount).
    Raises ValueError when the anchors would reverse time."""
    pts = [(start, start)]
    for src, dst in sorted(anchors):
        if not start + min_gap / 2 < src < end - min_gap / 2:
            continue
        pts.append((float(src), float(src + amount * (dst - src))))
    pts.append((end, end))
    for (s0, d0), (s1, d1) in zip(pts, pts[1:]):
        if s1 - s0 < min_gap / 2 or d1 - d0 < min_gap / 2:
            raise ValueError("Timing anchors cross each other or sit on top of each other. "
                             "Drag them back into order.")
    return pts


def frame_kinds(audio, f0, onset_s=0.02, quiet_db=-45.0):
    """Per 10 ms frame: True where the audio may stretch (voiced or quiet), False for consonants and attacks."""
    n = len(f0)
    hop = int(SR * FRAME)
    pad = np.pad(core.mono(np.asarray(audio, dtype=np.float64)), (0, max(0, n * hop - len(audio))))[: n * hop]
    rms = np.sqrt(np.mean(pad.reshape(n, hop) ** 2, axis=1) + 1e-12)
    ref = max(float(np.percentile(rms, 99)), 1e-6)
    quiet = 20 * np.log10(rms / ref) < quiet_db
    voiced = f0 > 0
    attack = np.zeros(n, bool)
    k = max(1, round(onset_s / FRAME))
    starts = np.flatnonzero(voiced & ~np.r_[False, voiced[:-1]])
    for i in starts:
        attack[i:i + k] = True
    return (voiced & ~attack) | quiet


def _segment(s0, s1, d0, d1, stretchy, max_rate=3.0):
    """Breakpoints for src [s0, s1] -> dst [d0, d1]. Stretchy frames take the change at one rate; the rest keep
    speed 1. If that would need an extreme rate, the whole segment changes speed evenly instead."""
    L, D = s1 - s0, d1 - d0
    if abs(D - L) < 1e-4:
        return [(s1, d1)]
    # pieces of [s0, s1] split at frame edges, each marked stretchy or not
    i0, i1 = int(np.floor(s0 / FRAME)), int(np.ceil(s1 / FRAME))
    pieces = []
    for i in range(i0, i1):
        a, b = max(s0, i * FRAME), min(s1, (i + 1) * FRAME)
        if b <= a:
            continue
        flex = bool(stretchy[min(max(i, 0), len(stretchy) - 1)])
        if pieces and pieces[-1][2] == flex:
            pieces[-1][1] = b
        else:
            pieces.append([a, b, flex])
    V = sum(b - a for a, b, f in pieces if f)
    U = L - V
    r = (D - U) / V if V > 0.02 else None
    if r is None or not (1 / max_rate <= r <= max_rate):
        return [(s1, d1)]
    out, t = [], d0
    for a, b, flex in pieces:
        t += (b - a) * (r if flex else 1.0)
        out.append((b, t))
    out[-1] = (s1, d1)                       # no rounding drift at the anchor
    return out


def time_map(spans, audio, f0, duration):
    """Global (src, dst) breakpoints. spans: list of knot lists (from knots), non-overlapping."""
    stretchy = frame_kinds(audio, f0)
    bp = [(0.0, 0.0)]
    for pts in sorted(spans):
        if pts[0][0] > bp[-1][0]:
            bp.append(pts[0])
        for (s0, d0), (s1, d1) in zip(pts, pts[1:]):
            bp.extend(_segment(s0, s1, d0, d1, stretchy))
    if duration > bp[-1][0]:
        bp.append((duration, duration))
    src, dst = np.array(bp).T
    return src, dst


def forward(bp, t):
    """Source time -> output time."""
    return np.interp(t, bp[0], bp[1])


def inverse(bp, t):
    """Output time -> source time."""
    return np.interp(t, bp[1], bp[0])


def wsola(audio, a, b, bp, win=1024, tol=600, keep=None):
    """Re-time output samples [a, b) along bp. Each grain is taken near where the map says, nudged by up to tol
    samples to the spot whose waveform best continues the previous grain. keep=(lo, hi) limits the input to those
    samples, so a grain before an attack can never pick up the attack early; near the end it repeats what came just
    before instead of running into silence. Two channels move together: the grains
    are matched on their sum."""
    x = np.asarray(audio, dtype=np.float64)
    first, last = -np.inf, np.inf                                # where a grain may start
    if keep is not None:
        lo, hi = max(0, keep[0]), min(len(x), max(keep[1], keep[0] + win))
        first, last = lo, max(lo, hi - win)
        x = x.copy()
        x[:lo] = 0
        x[hi:] = 0
    hop = win // 2
    w = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(win) / win)     # periodic Hann: overlaps sum to 1 at win/2
    off = win + tol
    wide = x.ndim == 2
    xp = np.pad(core.mono(x), (off, off + win))
    xs = np.pad(x, ((off, off + win), (0, 0))) if wide else xp
    n_out = b - a
    frames = n_out // hop + 2
    norm = np.zeros(frames * hop + win)
    y = np.zeros((len(norm), x.shape[1])) if wide else np.zeros_like(norm)
    shaped = core.across(w, xs)
    prev = None
    for k in range(frames):
        o = a + k * hop - hop                               # grain start in output samples (one hop before a)
        centre = inverse(bp, (o + win / 2) / SR) * SR
        p = int(round(centre - win / 2))
        if prev is None:
            pos = p
        else:
            natural = prev + hop
            p = int(np.clip(p, first, last))
            size = win if natural <= last else hop          # past the end, only the overlap has audio to match
            lo, hi = int(max(p - tol, first)), int(min(p + tol, last))
            tmpl = xp[natural + off: natural + off + size]
            seg = xp[lo + off: hi + off + size]
            e_t = float(tmpl @ tmpl)
            if e_t < 1e-7 * size:                           # silence: go straight back to where the map says
                pos = p
            else:
                corr = fftconvolve(seg, tmpl[::-1], mode="valid")
                c2 = np.concatenate([[0.0], np.cumsum(seg ** 2)])
                energy = np.sqrt(np.maximum(c2[size:] - c2[:-size], 1e-12))
                pos = lo + int(np.argmax(corr / energy))
        i = k * hop
        y[i:i + win] += shaped * xs[pos + off: pos + off + win]
        norm[i:i + win] += w
        prev = pos
    y = y[hop: hop + n_out] / core.across(np.maximum(norm[hop: hop + n_out], 1e-3), y)
    return y


def _attacks(stretchy, a, b, margin=0.03):
    """Source times inside (a, b) where a consonant or a voiced attack begins."""
    starts = np.flatnonzero(~stretchy & np.r_[True, stretchy[:-1]]) * FRAME
    return [float(t) for t in starts if a + margin < t < b - margin]


def _before_burst(audio, t, early=0.015, late=0.002):
    """The quietest instant just before an attack. Attacks are found on a 10 ms grid, so a cut placed there could
    slice a consonant's burst in two and play part of it twice."""
    y = core.mono(audio)
    a, b = max(0, int((t - early) * SR)), min(len(y), int((t + late) * SR))
    size = int(0.002 * SR)
    if b - a <= 2 * size:
        return t
    power = np.convolve(np.asarray(y[a:b], dtype=np.float64) ** 2, np.ones(size), mode="valid")
    return (a + int(np.argmin(power)) + size / 2) / SR


def _wsola_cut(audio, a, b, bp, cuts, join=128):
    """WSOLA over output samples [a, b), restarted at each attack: every piece reads only its own source audio
    and starts exactly where the map puts it, joined to the previous piece over a few samples."""
    if not cuts:
        return wsola(audio, a, b, bp)
    src = [None, *[int(round(c * SR)) for c in cuts], None]
    edges = [a, *[int(round(forward(bp, c) * SR)) for c in cuts], b]
    out = np.zeros((b - a, *np.shape(audio)[1:]))
    for k in range(len(edges) - 1):
        o0, o1 = edges[k], edges[k + 1]
        if o1 <= o0:
            continue
        lo = src[k] if src[k] is not None else 0
        hi = src[k + 1] if src[k + 1] is not None else len(audio)
        y = wsola(audio, o0, min(b, o1 + join), bp, keep=(lo, hi))
        piece = y[: o1 - o0]
        if k and o0 - a >= join:
            ramp = core.across(np.linspace(0, 1, join), out)
            piece[:join] = out[o0 - a: o0 - a + join] * (1 - ramp) + piece[:join] * ramp
        out[o0 - a: o1 - a] = piece
        if o1 < b and len(y) > o1 - o0:
            tail = y[o1 - o0:]
            out[o1 - a: o1 - a + len(tail)] = tail       # overlap the next piece's fade-in
    return out


def warp_audio(audio, bp, spans, f0=None, pad_s=0.06, fade_s=0.02):
    """The take re-timed inside each span (plus a little padding), unchanged elsewhere. With the pitch track (f0),
    each consonant or note attack inside a span is placed exactly."""
    out = np.asarray(audio, dtype=np.float64).copy()
    n = len(out)
    pad, fade = int(pad_s * SR), int(fade_s * SR)
    stretchy = frame_kinds(audio, f0) if f0 is not None else None
    for pts in spans:
        a, b = max(0, int(pts[0][0] * SR) - pad), min(n, int(np.ceil(pts[-1][0] * SR)) + pad)
        if b - a < 4 * fade:
            continue
        cuts = [_before_burst(audio, t) for t in _attacks(stretchy, pts[0][0], pts[-1][0])] if stretchy is not None else []
        y = _wsola_cut(audio, a, b, bp, cuts)
        ramp = np.ones(b - a)
        ramp[:fade] = np.linspace(0, 1, fade)
        ramp[-fade:] = np.linspace(1, 0, fade)
        ramp = core.across(ramp, out)
        out[a:b] = out[a:b] * (1 - ramp) + y * ramp
    return out.astype(np.asarray(audio).dtype, copy=False)


def warp_frames(f0, bp):
    """A 10 ms pitch track (Hz, 0 = unvoiced) on the output timeline. Voiced frames interpolate in cents; a frame
    that lands next to an unvoiced one takes its nearest neighbour, so voicing edges stay sharp."""
    f0 = np.asarray(f0, dtype=np.float64)
    n = len(f0)
    src = inverse(bp, np.arange(n) * FRAME) / FRAME
    i0 = np.clip(np.floor(src).astype(int), 0, n - 1)
    i1 = np.clip(i0 + 1, 0, n - 1)
    frac = np.clip(src - i0, 0, 1)
    a, b = f0[i0], f0[i1]
    both = (a > 0) & (b > 0)
    out = np.where(frac < 0.5, a, b)
    with np.errstate(divide="ignore", invalid="ignore"):
        mixed = 2 ** ((1 - frac) * np.log2(np.where(a > 0, a, 1)) + frac * np.log2(np.where(b > 0, b, 1)))
    mixed = np.where(a == b, a, mixed)
    out[both] = mixed[both]
    return out
