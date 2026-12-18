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
"""
import numpy as np

from vocalfix import core


def _raised_cosine_smooth(x, n):
    if n < 2:
        return x
    k = np.hanning(n)
    k /= k.sum()
    pad = n // 2
    return np.convolve(np.pad(x, (pad, n - 1 - pad), mode="edge"), k, mode="valid")


def build(track, notes, regions, cfg, targets=None, fix_landing=True):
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
    dev_scoop_removed = dev * body_dev_mask
    dev_new = (1 - landing_fix) * dev + landing_fix * dev_scoop_removed
    new = centre_line + shift + rc["humanize"] * dev_new

    out = cents.copy()
    sel = in_region & np.isfinite(cents)
    out[sel] = new[sel]
    return core.cents_to_hz(out)
