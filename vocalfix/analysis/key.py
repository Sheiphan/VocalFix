"""Key and tuning offset from note centres (duration-weighted pitch-class histogram)."""
import numpy as np

NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Krumhansl-Kessler key profiles
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
MAJOR_STEPS = [0, 2, 4, 5, 7, 9, 11]
MINOR_STEPS = [0, 2, 3, 5, 7, 8, 10]


def tuning_offset(notes):
    """Circular mean of (centre mod 100) in cents, range -50..50. Non-zero if the whole take is sharp/flat."""
    c = np.array([n.centre for n in notes if np.isfinite(n.centre)])
    w = np.array([n.duration for n in notes if np.isfinite(n.centre)])
    if len(c) == 0:
        return 0.0
    ang = 2 * np.pi * (c % 100) / 100
    off0 = np.angle(np.sum(w * np.exp(1j * ang))) / (2 * np.pi) * 100
    # refine with a weighted median of each note's deviation: a few badly sung notes can't drag it
    d = ((c - off0 + 50) % 100) - 50
    order = np.argsort(d)
    cw = np.cumsum(w[order])
    med = d[order][np.searchsorted(cw, cw[-1] / 2)]
    off = off0 + med
    return float(((off + 50) % 100) - 50)


def _hist(notes, off):
    hist = np.zeros(12)
    for n in notes:
        if np.isfinite(n.centre):
            hist[int(np.round((n.centre - off) / 100)) % 12] += n.duration
    return hist


def _best_key(hist):
    total = hist.sum()
    scores = []
    for t in range(12):
        for q, prof, steps in (("major", MAJOR, MAJOR_STEPS), ("minor", MINOR, MINOR_STEPS)):
            r = np.corrcoef(hist, np.roll(prof, t))[0, 1] if total > 0 else 0
            fit = hist[[(t + s) % 12 for s in steps]].sum() / total if total > 0 else 0
            scores.append((r + 2.0 * fit, r, fit, f"{NAMES[t]} {q}", t, steps))
    # profile correlation + how much of what was sung fits the scale: a short clip can fool the profile alone
    # (G and C sung, G# minor picked); fit alone ignores which notes matter (picks D major for a C# minor take)
    scores.sort(key=lambda x: -x[0])
    return scores


def detect(notes, mode="auto"):
    """Returns dict(name, tonic, scale_pcs, offset, candidates).
    Tuning offset and key are chosen together: the offset where the sung notes best fit a key wins, with a mild
    preference for A440, so a singer who sits between semitones (or a few bad notes) can't drag the grid away."""
    est = tuning_offset(notes)
    if mode == "chromatic":
        return {"name": "chromatic", "tonic": None, "scale_pcs": list(range(12)), "offset": est, "candidates": []}
    if mode != "auto":
        tonic_name, quality = mode.split()
        t = NAMES.index(tonic_name)
        steps = MAJOR_STEPS if quality.lower().startswith("maj") else MINOR_STEPS
        return {"name": mode, "tonic": t, "scale_pcs": sorted((t + s) % 12 for s in steps), "offset": est, "candidates": []}
    best = None
    for off in sorted(set(np.r_[np.arange(-45, 50, 5), round(est)])):
        h = _hist(notes, off)
        if h.sum() == 0:
            continue
        # refine the offset inside this grid position: weighted median deviation of in-scale notes
        sc = _best_key(h)
        total = sc[0][0] - 0.004 * abs(off)
        if best is None or total > best[0]:
            best = (total, off, sc)
    if best is None:
        return {"name": "chromatic", "tonic": None, "scale_pcs": list(range(12)), "offset": est, "candidates": []}
    _, off, sc = best
    # fine offset: weighted median of the notes' deviations from this grid
    c = np.array([n.centre for n in notes if np.isfinite(n.centre)])
    w = np.array([n.duration for n in notes if np.isfinite(n.centre)])
    d = ((c - off + 50) % 100) - 50
    o = np.argsort(d)
    cw = np.cumsum(w[o])
    off = float(off + d[o][np.searchsorted(cw, cw[-1] / 2)])
    _, r, fit, name, t, steps = sc[0]
    return {"name": name, "tonic": t, "scale_pcs": sorted((t + s) % 12 for s in steps), "offset": off,
            "scale_fit": round(float(fit), 3),
            "candidates": [(s[3], round(float(s[1]), 3), round(float(s[2]), 3)) for s in sc[:3]]}


def nearest_scale_cents(cents, scale_pcs, offset=0.0):
    """Nearest scale note (in cents) to `cents`. offset != 0 keeps a sharp/flat take in its own tuning."""
    base = np.round((cents - offset) / 100)
    best = None
    for k in range(-2, 3):
        cand = base + k
        if int(cand) % 12 in scale_pcs:
            c = cand * 100 + offset
            if best is None or abs(c - cents) < abs(best - cents):
                best = c
    return float(best)
