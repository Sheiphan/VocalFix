"""Target pitch line for a repair. No machine learning: keep my own movement, move what needs moving.

For each note inside a repair region:
  shift     = strength * (target - centre)                   pulls the note centre to the target
  deviation = my pitch - centre                              my scoops, drift, vibrato, wobble
  new pitch = centre + shift + humanize * deviation
Extra for notes flagged late_landing (when fix_landing is on):
  the approach (scoop) is shortened: it starts where I started, then decays to the note
  within `transition_ms` instead of the slow original approach.
The note-to-note shift is smoothed over `transition_ms` so corrections fade in and out.
Outside the region the pitch line is untouched.

Expression (optional, per edit; 1 keeps it as sung):
  each note splits into its entry (until the pitch settles), body and exit (after it leaves the note).
  body pitch = centre + drift * (slow line - centre) + vibrato * (my pitch - slow line)
  entry and exit keep `entry` / `exit` of their own movement, so a scoop or a fall can be softened alone.
  The slow line is a moving average one vibrato period long (as in analysis.notes.decompose).

Drawn lines (from_curves): the singer sketches the pitch they want and refines it with points.
  line      = monotone cubic through the points (never overshoots them)
  new pitch = line + humanize * my vibrato and wobble (per note; scoops, drift and note jumps excluded)
  target    = my pitch + strength * (new pitch - my pitch), eased in and out at the line's ends
Unvoiced frames stay unvoiced: a line drawn across a breath does not sing through it.
"""
import numpy as np
from scipy.interpolate import PchipInterpolator

from vocalfix import core
from vocalfix.analysis.notes import _fill_gaps, _movavg


def _raised_cosine_smooth(x, n):
    if n < 2:
        return x
    k = np.hanning(n)
    k /= k.sum()
    pad = n // 2
    return np.convolve(np.pad(x, (pad, n - 1 - pad), mode="edge"), k, mode="valid")


EXPRESSION_DEFAULT = {"drift": 1.0, "vibrato": 1.0, "entry": 1.0, "exit": 1.0}


def _settle_frames(near, run=5):
    """Frames before the pitch first stays near the note for `run` frames (len(near) if it never does)."""
    count = 0
    for i, ok in enumerate(near):
        count = count + 1 if ok else 0
        if count >= run:
            return i - run + 1
    return len(near)


def shape_expression(dev, cents, notes, cfg, expression, tol_c=25, fade_s=0.03, max_edge=0.4):
    """Rescale each note's own movement (dev = pitch - note centre) part by part. See the module docstring."""
    ex = {**EXPRESSION_DEFAULT, **(expression or {})}
    if all(abs(ex[k] - 1.0) < 1e-9 for k in ex):
        return dev
    fs = 1 / core.FRAME_S
    win_default = cfg["decompose"]["drift_window_s"] * fs
    fade = max(1, int(round(fade_s * fs)))
    out = dev.copy()
    for note in notes:
        if not np.isfinite(note.centre):
            continue
        i0, i1 = int(round(note.start * fs)), min(len(cents), int(round(note.end * fs)))
        length = i1 - i0
        seg = cents[i0:i1]
        ok = np.isfinite(seg)
        if length < 6 or ok.sum() < 4:
            continue
        idx = np.arange(length)
        filled = np.where(ok, seg, np.interp(idx, idx[ok], seg[ok]))
        # one period of the note's own 3-9 Hz movement cancels it exactly, regular vibrato or not
        win = fs / note.vibrato_hz if note.vibrato_hz > 0 else win_default
        slow = _movavg(filled, int(round(win)))
        drift_part, fast_part = slow - note.centre, filled - slow
        near = ok & (np.abs(seg - note.centre) <= tol_c)
        cap = int(max_edge * length)
        n_in, n_out = min(cap, _settle_frames(near)), min(cap, _settle_frames(near[::-1]))
        entry, exit_ = np.zeros(length), np.zeros(length)
        entry[:n_in] = 1
        exit_[length - n_out:] = 1
        entry, exit_ = _movavg(entry, fade), _movavg(exit_, fade)      # cross-fade the parts, no steps
        body = np.clip(1 - entry - exit_, 0, 1)
        total = body + entry + exit_
        shaped = (body * (ex["drift"] * drift_part + ex["vibrato"] * fast_part)
                  + (entry * ex["entry"] + exit_ * ex["exit"]) * (drift_part + fast_part)) / total
        out[i0:i1] = np.where(ok, shaped, out[i0:i1])
    return out


def build(track, notes, regions, cfg, targets=None, fix_landing=True, expression=None):
    """track: PitchTrack (10 ms). notes: analysed notes. regions: list of (start, end) seconds.
    targets: optional {note_index: target_cents} overriding note.target (cover mode).
    Returns new f0 (Hz) on the track grid."""
    rc = cfg["repair"]
    fs = 1 / core.FRAME_S
    cents = core.hz_to_cents(track.f0)
    n = len(cents)
    in_region = np.zeros(n, bool)
    for a, b in regions:
        in_region[max(0, int(a * fs)):min(n, int(np.ceil(b * fs)))] = True

    shift = np.zeros(n)
    landing_fix = np.zeros(n)   # deviation multiplier for scoop shortening (0 = keep as sung)
    body_dev_mask = np.ones(n)
    for k, note in enumerate(notes):
        i0, i1 = int(round(note.start * fs)), min(n, int(round(note.end * fs)))
        if i1 <= i0 or not in_region[i0:i1].any() or not np.isfinite(note.centre):
            continue
        tgt = targets.get(k, note.target) if targets else note.target
        if not np.isfinite(tgt):
            continue
        shift[i0:i1] = rc["strength"] * (tgt - note.centre)
        if fix_landing and "late_landing" in note.flags and np.isfinite(note.landing_s):
            L = int(note.landing_s * fs)
            tau = max(1.0, rc["transition_ms"] / 1000 * fs / 2.3)
            t = np.arange(L)
            a = np.exp(-t / tau)                       # 1 -> 0 within ~transition_ms
            landing_fix[i0:i0 + L] = rc["strength"] * (1 - a)
            body_dev_mask[i0:i0 + L] = 0               # the replacement for the scoop is the steady note

    shift = _raised_cosine_smooth(shift, int(rc["transition_ms"] / 1000 * fs))
    centre_line = np.zeros(n)
    for note in notes:
        i0, i1 = int(round(note.start * fs)), min(n, int(round(note.end * fs)))
        if np.isfinite(note.centre):
            centre_line[i0:i1] = note.centre
    # frames between notes: use own pitch as centre (deviation 0)
    no_note = centre_line == 0
    centre_line[no_note] = np.where(np.isfinite(cents[no_note]), cents[no_note], 0)
    dev = np.where(np.isfinite(cents), cents - centre_line, 0.0)
    dev = shape_expression(dev, cents, notes, cfg, expression)
    dev_scoop_removed = dev * body_dev_mask
    dev_new = (1 - landing_fix) * dev + landing_fix * dev_scoop_removed
    new = centre_line + shift + rc["humanize"] * dev_new

    out = cents.copy()
    sel = in_region & np.isfinite(cents)
    out[sel] = new[sel]
    return core.cents_to_hz(out)



def _fast_movement(cents, notes, cfg, fs, limit_c=40):
    """My own vibrato and wobble, note by note: pitch minus a moving average one vibrato period long (which
    cancels the vibrato exactly, as in analysis.notes.decompose). Scoops, drift and note jumps stay out."""
    dc = cfg["decompose"]
    dev = np.zeros(len(cents))
    for note in notes or []:
        i0, i1 = int(round(note.start * fs)), min(len(cents), int(round(note.end * fs)))
        if i1 - i0 < 4:
            continue
        seg = _fill_gaps(cents[i0:i1], max_gap=5)
        ok = np.isfinite(seg)
        if ok.sum() < 4:
            continue
        idx = np.arange(len(seg))
        seg = np.where(ok, seg, np.interp(idx, idx[ok], seg[ok]))
        win = fs / note.vibrato_hz if note.vibrato_hz > 0 else dc["drift_window_s"] * fs
        part = seg - _movavg(seg, int(round(win)))
        dev[i0:i1] = np.where(np.isfinite(cents[i0:i1]), np.clip(part, -limit_c, limit_c), 0.0)
    return dev


def line_from_points(points, times):
    """Monotone cubic (PCHIP) through [(t, cents), ...], evaluated at times. Duplicate times keep the first."""
    pts = np.asarray(sorted(points), dtype=np.float64)
    t, first = np.unique(pts[:, 0], return_index=True)
    c = pts[first, 1]
    if len(t) < 2:
        raise ValueError("a drawn line needs at least two points")
    if len(t) == 2:
        return np.interp(times, t, c)
    return PchipInterpolator(t, c, extrapolate=False)(times)


def _ease(n, frames):
    """Raised-cosine ramp 0 -> 1 over `frames` frames (excluding both ends)."""
    return 0.5 - 0.5 * np.cos(np.pi * np.arange(1, frames + 1) / (frames + 1)) if frames > 0 else np.zeros(0)


def from_curves(track, curves, cfg, notes=None, anchor_s=0.04, ease_c_per_s=2000):
    """Target pitch that follows drawn lines. curves: list of point lists [[t, cents], ...]. Returns f0 (Hz).
    Each end eases in from the sung pitch over at least `anchor_s`, longer for a bigger jump (about
    `ease_c_per_s`), so a redraw joins the phrase instead of snapping to it."""
    rc = cfg["repair"]
    fs = 1 / core.FRAME_S
    cents = core.hz_to_cents(track.f0)
    n = len(cents)
    dev = _fast_movement(cents, notes, cfg, fs)
    out = cents.copy()
    for points in curves:
        if len(points) < 2:
            continue
        t0, t1 = min(p[0] for p in points), max(p[0] for p in points)
        i0, i1 = max(0, int(np.ceil(t0 * fs))), min(n, int(np.floor(t1 * fs)) + 1)
        if i1 - i0 < 2:
            continue
        line = line_from_points(points, np.arange(i0, i1) / fs)
        sung = cents[i0:i1]
        wanted = line + rc["humanize"] * rc.get("vibrato", 1.0) * dev[i0:i1]
        target = sung + rc["strength"] * (wanted - sung)
        gap = np.abs(target - sung)
        voiced = np.flatnonzero(np.isfinite(gap))
        w = np.ones(i1 - i0)
        if len(voiced):
            longest = (i1 - i0) // 3
            for at, flip in ((voiced[0], False), (voiced[-1], True)):
                frames = min(longest, max(int(round(anchor_s * fs)), int(np.ceil(gap[at] / ease_c_per_s * fs))))
                ramp = _ease(i1 - i0, frames)
                if flip:
                    w[len(w) - frames:] = np.minimum(w[len(w) - frames:], ramp[::-1])
                else:
                    w[:frames] = np.minimum(w[:frames], ramp)
        blended = sung + w * (target - sung)
        sel = np.isfinite(sung) & np.isfinite(blended)
        out[i0:i1][sel] = blended[sel]
    return core.cents_to_hz(out)
