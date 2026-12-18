"""Turn the original's pitch into a target pitch line for my take.

modes:
  notes  (default) the original's NOTES (GAME + dwell centre) become my targets; my own vibrato and
         small movement ride on top (humanize). Note changes glide over transition_ms.
  curve  the original's full pitch line (its slides and vibrato too), mapped onto my timing.
Both: shifted by whole octaves if I sing in another octave (and `transpose` semitones if asked);
frames where I'm voiced but the original has no note nearby keep my own pitch.
"""
import numpy as np

from vocalfix import core
from scipy.signal import medfilt
from vocalfix.cover.align import warp


def octave_shift(my_cents, orig_cents_warped):
    m = np.isfinite(my_cents) & np.isfinite(orig_cents_warped)
    if m.sum() < 20:
        return 0
    return int(1200 * np.round(np.median(my_cents[m] - orig_cents_warped[m]) / 1200))


def _note_line(orig_notes, n_orig):
    line = np.full(n_orig, np.nan)
    for nt in orig_notes:
        if np.isfinite(nt.centre):
            line[int(round(nt.start * 100)):min(n_orig, int(round(nt.end * 100)))] = nt.centre
    return line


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
    shift = octave_shift(my, orig_curve_w) + 100 * transpose
    if mode == "curve":
        tgt = _fill_nearby(orig_curve_w, gap) + shift
        new = tgt
    else:
        note_w = warp(_note_line(orig_notes, len(orig_track.cents)), mapping)
        tgt = _fill_nearby(note_w, gap) + shift
        # smooth note changes, but only within runs of defined target
        k = max(1, int(rc["transition_ms"] / 1000 / core.FRAME_S))
        filled = np.where(np.isfinite(tgt), tgt, np.nan)
        idx = np.arange(n)
        ok = np.isfinite(filled)
        if ok.any():
            interp = np.interp(idx, idx[ok], filled[ok])
            win = np.hanning(k + 2)[1:-1]
            win /= win.sum()
            sm = np.convolve(np.pad(interp, (k // 2, k - 1 - k // 2), mode="edge"), win, mode="valid")
            tgt = np.where(ok, sm, np.nan)
        # my own movement on top: deviation from my slow line (vibrato, small wobble), clamped
        # median filter keeps my note jumps as steps (a moving average would smear them into spikes)
        filled_my = np.where(np.isfinite(my), my, np.interp(idx, idx[np.isfinite(my)], my[np.isfinite(my)]))
        slow = medfilt(filled_my, 2 * int(0.10 / core.FRAME_S) + 1)
        dev = np.clip(np.where(np.isfinite(my), my - slow, 0), -40, 40)
        new = tgt + rc["humanize"] * rc.get("vibrato", 1.0) * dev
    out = my.copy()
    sel = np.isfinite(my) & np.isfinite(new)
    # strength: how far toward the original (1 = all the way)
    out[sel] = my[sel] + rc["strength"] * (new[sel] - my[sel])
    info = {"octave_shift_c": shift - 100 * transpose, "transpose": transpose,
            "frames_retargeted": float(sel.sum() / max(1, np.isfinite(my).sum()))}
    return core.cents_to_hz(out), tgt, info
