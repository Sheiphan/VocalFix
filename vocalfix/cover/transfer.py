"""Turn the original's pitch into a target pitch line for my take.

modes:
  notes  (default) move the centre of each sung note toward the guide's note centre.
         Keep the sung contour, blending changes in the correction across note joins.
  curve  the original's full pitch line (its slides and vibrato too), mapped onto my timing.
Both: shifted by whole octaves where I sing in another octave, phrase by phrase (and `transpose` semitones if asked);
frames where I'm voiced but the original has no note nearby keep my own pitch.
"""
import numpy as np
from scipy.signal import medfilt

from vocalfix import core
from vocalfix.analysis.notes import _dwell_centre
from vocalfix.cover.align import warp
from vocalfix.curve.target import glide_joins


def octave_shift(my_cents, orig_cents_warped):
    m = np.isfinite(my_cents) & np.isfinite(orig_cents_warped)
    if m.sum() < 20:
        return 0
    return int(1200 * np.round(np.median(my_cents[m] - orig_cents_warped[m]) / 1200))


def octave_shifts(my_cents, orig_cents_warped, pause_s=0.35):
    """The octave between the two singers at every frame, phrase by phrase: a verse can be sung an octave above the
    guide and the chorus with it. A phrase that says too little goes with the nearest one that says enough."""
    base = octave_shift(my_cents, orig_cents_warped)
    out, sung = np.full(len(my_cents), float(base)), np.flatnonzero(np.isfinite(my_cents))
    if not len(sung):
        return out
    phrases = np.split(sung, np.flatnonzero(np.diff(sung) > pause_s / core.FRAME_S) + 1)
    found = []
    for frames in phrases:
        apart = my_cents[frames] - orig_cents_warped[frames]
        apart = apart[np.isfinite(apart)]
        if len(apart) >= 20:
            middle = float(np.median(apart))            # well past halfway, so a harmony isn't taken for an octave
            found.append((frames[0], frames[-1], base if abs(middle - base) < 900 else 1200.0 * round(middle / 1200)))
    for k, (start, _, shift) in enumerate(found):
        since = 0 if k == 0 else (found[k - 1][1] + start) // 2
        out[since:] = shift
    return out


def _note_indices(orig_notes, n_orig):
    indices = np.full(n_orig, np.nan)
    for index, nt in enumerate(orig_notes):
        if np.isfinite(nt.centre):
            indices[int(round(nt.start * 100)):min(n_orig, int(round(nt.end * 100)))] = index
    return indices


def _steady_octaves(cents, longest=12):
    """Undo short jumps of an octave in a pitch line: the tracker slipping, not the singer."""
    out, sung = cents.copy(), np.flatnonzero(np.isfinite(cents))
    for run in np.split(sung, np.flatnonzero(np.abs(np.diff(cents[sung])) > 900) + 1):
        if not 0 < len(run) <= longest:
            continue
        around = cents[max(0, run[0] - 15):run[-1] + 16]
        around = around[np.isfinite(around)]
        off = np.median(cents[run]) - np.median(around)
        if len(around) > 2 * len(run) and abs(abs(off) - 1200) < 200:
            out[run] -= 1200 * np.sign(off)
    return out


def _without_scraps(line, my, longest=15, far=300):
    """Leave out moments where the guide touches my singing only briefly and far from it, such as the start of its next
    phrase, or reverb that song separation left behind, under the end of a note I hold."""
    out, both = line.copy(), np.flatnonzero(np.isfinite(line) & np.isfinite(my))
    for run in np.split(both, np.flatnonzero(np.diff(both) > 1) + 1):
        if 0 < len(run) <= longest and np.median(np.abs(line[run] - my[run])) > far:
            out[run] = np.nan
    return out


def _bridge(line, longest, near=300):
    """Carry the guide over a short silence between two similar pitches, as a singer would."""
    out, sung = line.copy(), np.flatnonzero(np.isfinite(line))
    for a, b in zip(sung, sung[1:]):
        if 1 < b - a <= longest and abs(line[b] - line[a]) <= near:
            out[a:b + 1] = np.linspace(line[a], line[b], b - a + 1)
    return out


def _fill_nearby(x, max_gap):
    """Hold the nearest note value across gaps up to max_gap frames (timing slop between singers)."""
    out = x.copy()
    v = np.where(np.isfinite(x))[0]
    if not len(v):
        return out
    for i in np.where(~np.isfinite(x))[0]:
        k = np.searchsorted(v, i)
        cands = [v[j] for j in (k - 1, k) if 0 <= j < len(v)]
        j = min(cands, key=lambda c: abs(c - i))
        if abs(j - i) <= max_gap:
            out[i] = x[j]
    return out


def build(my_track, orig_track, orig_notes, mapping, cfg, mode="notes", transpose=0, max_gap_s=0.15):
    rc = cfg["repair"]
    my = my_track.cents
    n = len(my)
    gap = int(max_gap_s / core.FRAME_S)
    orig_curve_w = warp(orig_track.cents, mapping)
    shift = octave_shifts(my, orig_curve_w) + 100 * transpose
    if mode == "curve":
        line = _bridge(_without_scraps(_steady_octaves(orig_curve_w) + shift, my), 2 * gap)
        tgt = _fill_nearby(line, gap)
        # Where the original is silent, its last pitch is only held if that is about what I sing there.
        with np.errstate(invalid="ignore"):
            tgt[~np.isfinite(line) & (np.abs(tgt - my) > 250)] = np.nan
        new = tgt
    else:
        ids = warp(_note_indices(orig_notes, len(orig_track.cents)), mapping)
        nearby = _fill_nearby(ids, gap)
        voiced = np.isfinite(my)
        centres = np.asarray([note.centre for note in orig_notes])
        corrections = np.full(len(centres), np.nan)
        tgt = np.full(n, np.nan)
        offsets = np.zeros(n)
        # Each guide note owns a span of the take. Estimate the pitch the
        # singer dwells on from its body, away from the attack and release.
        note_ids = np.where(np.isfinite(ids), ids, -1).astype(int)
        edges = np.r_[0, np.flatnonzero(note_ids[1:] != note_ids[:-1]) + 1, n]
        for a, b in zip(edges, edges[1:]):
            if a == b or note_ids[a] < 0:
                continue
            index = note_ids[a]
            margin = min(10, (b - a) // 5)
            body = my[a + margin:b - margin]
            body = body[np.isfinite(body)]
            if len(body) < 4:
                continue
            corrections[index] = centres[index] + np.median(shift[a:b]) - _dwell_centre(body)
        matched = np.flatnonzero(np.isfinite(nearby))
        matches = nearby[matched].astype(int)
        valid = np.isfinite(corrections[matches])
        matched, matches = matched[valid], matches[valid]
        tgt[matched] = centres[matches] + shift[matched]
        offsets[matched] = corrections[matches]
        offsets = glide_joins(offsets, voiced, offsets, rc["transition_ms"])
        keep = rc["humanize"] * rc.get("vibrato", 1.0)
        if keep != 1.0 and voiced.any():
            # Expression changes only the small fluctuations. The original
            # slide still supplies the larger pitch movement between notes.
            idx = np.arange(n)
            filled = np.interp(idx, idx[voiced], my[voiced])
            window = min(2 * int(0.10 / core.FRAME_S) + 1, n if n % 2 else n - 1)
            slow = medfilt(np.pad(filled, window // 2, mode="edge"), window)
            slow = slow[window // 2:window // 2 + n]
            present = np.isfinite(tgt) & voiced
            offsets[present] += (keep - 1) * np.clip(my[present] - slow[present], -40, 40)
        new = my + offsets
    out = my.copy()
    sel = np.isfinite(my) & np.isfinite(new)
    # strength: how far toward the original (1 = all the way)
    out[sel] = my[sel] + rc["strength"] * (new[sel] - my[sel])
    retargeted = sel & (np.isfinite(tgt) | (out != my))
    info = {"octave_shift_c": octave_shift(my, orig_curve_w), "transpose": transpose,
            "frames_retargeted": float(retargeted.sum() / max(1, np.isfinite(my).sum()))}
    return core.cents_to_hz(out), tgt, info
