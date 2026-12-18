"""Auto-flags. Suggestions only: the user accepts or rejects each one.

Single take: off_pitch, shaky, drift, late_landing, uncertain.
Tuned pair (original + Auto-Tune/Melodyne output): large_correction, step_transition, flattened.
"""
from dataclasses import asdict, dataclass

import numpy as np

from vocalfix import core
from vocalfix.analysis import key as keymod


@dataclass
class Flag:
    kind: str
    start: float
    end: float
    severity: str        # "check" | "likely"
    reason: str
    note_index: int = -1
    id: str = ""

    def to_dict(self):
        return asdict(self)


def _landing_time(note, track, tol):
    fs = 1 / core.FRAME_S
    i0, i1 = int(round(note.start * fs)), int(round(note.end * fs))
    c = core.hz_to_cents(track.f0[i0:i1])
    within = np.isfinite(c) & (np.abs(c - note.target) <= tol)
    if not within.any():
        return np.inf
    # first frame from which it stays within tolerance for >= 50 ms
    run = 0
    for i, w in enumerate(within):
        run = run + 1 if w else 0
        if run >= 5:
            return (i - 4) / fs
    return np.inf


def flag_take(notes, track, key_info, cfg):
    fc = cfg["flags"]
    offset = key_info["offset"] if cfg["key"].get("respect_tuning_offset") else 0.0
    flags = []
    pad = fc["region_pad_s"]
    for i, n in enumerate(notes):
        if not np.isfinite(n.centre):
            continue
        n.target = keymod.nearest_scale_cents(n.centre, key_info["scale_pcs"], offset)
        err = n.centre - n.target
        s, e = max(0.0, n.start - pad), n.end + pad

        def add(kind, sev, reason):
            flags.append(Flag(kind, s, e, sev, reason, i))
            n.flags.append(kind)

        if n.uncertain_fraction > fc["uncertain_fraction"]:
            add("uncertain", "check", f"pitch trackers disagree on {n.uncertain_fraction:.0%} of this note "
                                      "(breathy, creaky or octave confusion), not necessarily a mistake")
            continue
        if abs(err) >= fc["off_pitch_check_c"]:
            sev = "likely" if abs(err) >= fc["off_pitch_likely_c"] else "check"
            add("off_pitch", sev, f"{abs(err):.0f} c {'sharp' if err > 0 else 'flat'} of the nearest scale note")
        irregular = (n.vibrato_extent_c >= fc["wobble_extent_c"] and not n.has_vibrato
                     and n.duration >= fc["wobble_min_note_s"])
        if n.stability_sd >= fc["shaky_sd_c"] or irregular:
            why = (f"unsteady by {n.stability_sd:.0f} c once vibrato is removed" if n.stability_sd >= fc["shaky_sd_c"]
                   else f"wobble of {n.vibrato_extent_c:.0f} c that is not regular vibrato")
            add("shaky", "check", why)
        if n.duration >= fc["drift_min_note_s"] and abs(n.drift_c) >= fc["drift_c"]:
            add("drift", "check", f"drifts {n.drift_c:+.0f} c from start to end of the note")
        if n.duration >= fc["late_landing_min_note_s"]:
            n.landing_s = _landing_time(n, track, fc["landing_tolerance_c"])
            if n.landing_s >= fc["late_landing_s"] and np.isfinite(n.landing_s):
                add("late_landing", "check", f"takes {n.landing_s*1000:.0f} ms to settle on the note")
    return flags


def flag_tuned_pair(notes, track_orig, track_tuned, cfg):
    """Robotic-sound flags from comparing the original and tuned pitch lines frame by frame."""
    fc = cfg["flags"]
    fs = 1 / core.FRAME_S
    co, ct = track_orig.cents, track_tuned.cents
    n_frames = min(len(co), len(ct))
    co, ct = co[:n_frames], ct[:n_frames]
    flags = []
    pad = fc["region_pad_s"]
    for i, n in enumerate(notes):
        i0, i1 = int(round(n.start * fs)), min(int(round(n.end * fs)), n_frames)
        d = ct[i0:i1] - co[i0:i1]
        d = d[np.isfinite(d)]
        s, e = max(0.0, n.start - pad), n.end + pad
        if len(d) >= 5 and np.median(np.abs(d)) >= fc["large_correction_c"]:
            flags.append(Flag("large_correction", s, e, "check",
                              f"tuner moved this note {np.median(d):+.0f} c (artifacts most likely here)", i))
        # flattened vibrato / micro-movement
        body_t = ct[i0:i1][np.isfinite(ct[i0:i1])]
        if n.has_vibrato and len(body_t) > 10:
            ext_t = np.sqrt(2) * np.std(body_t - np.convolve(body_t, np.ones(30) / 30, mode="same"))
            if ext_t < fc["flattened_tuned_extent_c"]:
                flags.append(Flag("flattened", s, e, "likely",
                                  f"vibrato of {n.vibrato_extent_c:.0f} c was flattened to {ext_t:.0f} c", i))
    # step-like transitions between consecutive notes
    for i in range(len(notes) - 1):
        a, b = notes[i], notes[i + 1]
        if not (np.isfinite(a.centre) and np.isfinite(b.centre)) or abs(b.centre - a.centre) < fc["step_jump_min_c"]:
            continue
        w0, w1 = int((a.end - 0.15) * fs), min(int((b.start + 0.15) * fs), n_frames)
        seg_t, seg_o = ct[w0:w1], co[w0:w1]
        tt, to = _transition_ms(seg_t, a.centre, b.centre), _transition_ms(seg_o, a.centre, b.centre)
        if tt is not None and tt <= fc["step_max_ms"] and (to is None or to >= 2 * tt):
            flags.append(Flag("step_transition", a.end - 0.1, b.start + 0.1, "likely",
                              f"note change done in {tt:.0f} ms after tuning"
                              + (f" (you sang it in {to:.0f} ms)" if to else ""), i))
    return flags


def _transition_ms(seg, c_from, c_to):
    """10-90 % transition time between two note centres, in ms."""
    if len(seg) < 3:
        return None
    frac = (seg - c_from) / (c_to - c_from)
    ok = np.isfinite(frac)
    if ok.sum() < 3:
        return None
    idx = np.arange(len(seg))[ok]
    f = frac[ok]
    try:
        i10 = idx[np.argmax(f >= 0.1)] if (f >= 0.1).any() else None
        i90 = idx[np.argmax(f >= 0.9)] if (f >= 0.9).any() else None
    except ValueError:
        return None
    if i10 is None or i90 is None or i90 < i10:
        return None
    return float((i90 - i10) * core.FRAME_S * 1000)


def number(flags):
    flags.sort(key=lambda f: f.start)
    for k, f in enumerate(flags):
        f.id = f"f{k:03d}"
    return flags
