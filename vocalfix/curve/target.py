"""Target pitch line for a repair. No machine learning: keep my own movement, move what needs moving.

For each note inside a repair region:
  shift     = strength * (target - centre)                   pulls the note centre to the target
  deviation = my pitch - centre                              my scoops, drift, vibrato, wobble
  new pitch = centre + shift + humanize * deviation
Extra for notes flagged late_landing (when fix_landing is on):
  the approach (scoop) is shortened: it starts where I started, then decays to the note
  within `transition_ms` instead of the slow original approach.
Note-to-note offsets glide across boundaries. The singer's pitch contour is the starting point.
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


def _fade(frames):
    return 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, frames))


def _glide_frames(change, minimum):
    # A longer ramp for larger moves, capped at 250 ms before the note lengths are taken into account.
    return max(minimum, min(round(0.25 / core.FRAME_S), int(np.ceil(change / 12)) + 1))


def glide_joins(offsets, voiced, groups, transition_ms, *, keep_unedited=False, joins=None):
    """Ease changes in pitch *correction* at note or edit boundaries.

    A wider glide softens larger shifts. Leave breaths alone and keep the
    middle of each note or edit available for its full correction.
    transition_ms can be a single setting or an array of per-frame settings.
    With keep_unedited, negative group IDs are outside the edit and hold.
    joins maps a note's first frame to its own transition in ms. Zero is a hard separation.
    """
    out = offsets.copy()
    boundaries = np.flatnonzero((groups[1:] != groups[:-1]) | (voiced[1:] != voiced[:-1])) + 1
    edges = np.r_[0, boundaries, len(offsets)]
    glide = np.broadcast_to(transition_ms, offsets.shape)
    for lo, at, hi in zip(edges, edges[1:], edges[2:]):
        if not (voiced[at - 1] and voiced[at]):
            continue
        change = abs(offsets[at] - offsets[at - 1])
        if change < 1:
            continue
        own = next((joins[k] for k in (at, at - 1, at + 1) if k in joins), None) if joins else None
        if own == 0:
            continue
        if own is not None:
            frames = max(2, round(own / (1000 * core.FRAME_S)))
        else:
            minimum = max(2, round(max(glide[at - 1], glide[at]) / (1000 * core.FRAME_S)))
            frames = _glide_frames(change, minimum)
        if keep_unedited and groups[at - 1] < 0:
            right = min(frames, (hi - at + 1) // 2)
            out[at:at + right] = offsets[at:at + right] * _fade(right)
        elif keep_unedited and groups[at] < 0:
            left = min(frames, (at - lo + 1) // 2)
            out[at - left:at] = offsets[at - left:at] * _fade(left)[::-1]
        else:
            left = min(frames // 2, (at - lo + 1) // 2)
            right = min((frames + 1) // 2, (hi - at + 1) // 2)
            before, after = slice(at - left, at), slice(at, at + right)
            w = _fade(left + right)
            # Crossfade the two sides using their edge values. Keep correction movement already
            # present on each side, such as a drawn bend or a shaped note entry.
            out[before] = offsets[before] + w[:left] * (offsets[at] - offsets[before])
            out[after] = offsets[at - 1] + w[left:] * (offsets[after] - offsets[at - 1])
    return out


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


def build(track, notes, regions, cfg, targets=None, fix_landing=False, expression=None):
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
            L = min(i1 - i0, int(note.landing_s * fs))
            tau = max(1.0, rc["transition_ms"] / 1000 * fs / 2.3)
            t = np.arange(L)
            a = np.exp(-t / tau)                       # 1 -> 0 within ~transition_ms
            amount = rc["strength"] * (1 - a)
            tail = min(L, max(2, round(rc["transition_ms"] * fs / 1000)))
            if tail:
                amount[-tail:] *= _fade(tail)[::-1]
            landing_fix[i0:i0 + L] = amount
            body_dev_mask[i0:i0 + L] = 0               # the replacement for the scoop is the steady note

    voiced = np.isfinite(cents)
    own = {round(n.start * fs): n.glide for n in notes if getattr(n, "glide", None) is not None}
    shift = glide_joins(shift, voiced, shift, rc["transition_ms"], joins=own)
    centre_line = np.zeros(n)
    for note in notes:
        i0, i1 = int(round(note.start * fs)), min(n, int(round(note.end * fs)))
        if np.isfinite(note.centre):
            centre_line[i0:i1] = note.centre
    # frames between notes: use own pitch as centre (deviation 0)
    no_note = centre_line == 0
    centre_line[no_note] = np.where(np.isfinite(cents[no_note]), cents[no_note], 0)
    sung_dev = np.where(voiced, cents - centre_line, 0.0)
    dev = shape_expression(sung_dev, cents, notes, cfg, expression)
    expression_shift = rc["strength"] * (rc["humanize"] * dev - sung_dev)
    scoop_shift = landing_fix * (body_dev_mask - 1) * rc["humanize"] * dev
    new = cents + shift + expression_shift + scoop_shift

    out = cents.copy()
    sel = in_region & voiced
    out[sel] = new[sel]
    return core.cents_to_hz(out)



def _fast_movement(cents, notes, cfg, fs, limit_c=40):
    """My own vibrato and wobble, note by note: pitch minus a moving average one vibrato period long (which
    cancels the vibrato exactly, as in analysis.notes.decompose). Scoops, drift and note jumps stay out."""
    dc = cfg["decompose"]
    dev = np.zeros(len(cents))
    groups = np.full(len(cents), -1, dtype=int)
    for index, note in enumerate(notes or []):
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
        groups[i0:i1] = index
    return glide_joins(dev, np.isfinite(cents), groups, cfg["repair"]["transition_ms"])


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


def from_curves(track, curves, cfg, notes=None, bounds=None):
    """Target pitch that follows drawn lines. curves: list of point lists [[t, cents], ...]. Returns f0 (Hz).
    Glide blends the line into the take at its first and last voiced frames and on either side of a breath.
    Keep the middle of each voiced span available for the full correction."""
    rc = cfg["repair"]
    fs = 1 / core.FRAME_S
    cents = core.hz_to_cents(track.f0)
    n = len(cents)
    minimum = max(2, round(rc["transition_ms"] * fs / 1000))
    expression = rc["humanize"] * rc.get("vibrato", 1.0)
    dev = _fast_movement(cents, notes, cfg, fs) if expression and notes else np.zeros(n)
    out = cents.copy()
    for index, points in enumerate(curves):
        if len(points) < 2:
            continue
        t0, t1 = min(p[0] for p in points), max(p[0] for p in points)
        if bounds and index < len(bounds) and bounds[index] is not None:
            a, b = bounds[index]
            t0, t1 = max(t0, a), min(t1, b)
        i0, i1 = max(0, int(np.ceil(t0 * fs))), min(n, int(np.floor(t1 * fs)) + 1)
        if i1 - i0 < 2:
            continue
        line = line_from_points(points, np.arange(i0, i1) / fs)
        sung = cents[i0:i1]
        correction = rc["strength"] * (line + expression * dev[i0:i1] - sung)
        voiced = np.flatnonzero(np.isfinite(correction))
        # Brief tracking gaps shouldn't create a new attack. Longer gaps are separate voiced spans.
        spans = np.split(voiced, np.flatnonzero(np.diff(voiced) > round(0.05 * fs)) + 1)
        for span in spans:
            if not len(span):
                continue
            a, b = span[0], span[-1] + 1
            limit = (b - a) // 3
            if limit:
                left = min(limit, _glide_frames(abs(correction[a]), minimum))
                right = min(limit, _glide_frames(abs(correction[b - 1]), minimum))
                correction[a:a + left] *= _fade(left)
                correction[b - right:b] *= _fade(right)[::-1]
        out[i0 + voiced] = sung[voiced] + correction[voiced]
    return core.cents_to_hz(out)
