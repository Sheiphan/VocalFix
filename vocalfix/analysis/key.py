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


# Cents each step above the tonic sits from equal temperament.
TEMPERAMENTS = {
    "equal": [0] * 12,
    "just": [0, 11.7, 3.9, 15.6, -13.7, -2.0, -9.8, 2.0, 13.7, -15.6, 17.6, -11.7],
    "pythagorean": [0, -9.8, 3.9, -5.9, 7.8, -2.0, 11.7, 2.0, -7.8, 5.9, -3.9, 9.8],
}


def bend(temperament, tonic, cents=None):
    """The temperament's cents by pitch class, for a tonic. A custom one brings its own cents for each step."""
    steps = cents if temperament == "custom" else TEMPERAMENTS[temperament]
    return [steps[(pc - (tonic or 0)) % 12] for pc in range(12)]


def at(key, t):
    """The key in force t seconds into the take: the song's key, or the last change before t."""
    now = key
    for change in key.get("changes") or ():
        if change["start"] <= t:
            now = change
    return now


def nearest(key, cents, t, offset=0.0):
    now = at(key, t)
    return nearest_scale_cents(cents, now["scale_pcs"], offset, now.get("bend"), now.get("stretch"))


def options(key, limit=4):
    """Likely keys to choose from: the detected ones, and the relative major or minor of the best."""
    names = [key["name"], *(c[0] for c in key.get("candidates") or ())]
    if key.get("tonic") is not None:
        minor = key["name"].endswith("minor")
        names.insert(1, f"{NAMES[(key['tonic'] + (3 if minor else 9)) % 12]} {'major' if minor else 'minor'}")
    out = []
    for name in dict.fromkeys(names):
        tonic, _, scale = name.partition(" ")
        if scale in ("major", "minor"):
            out.append({"name": name, "tonic": NAMES.index(tonic), "scale": scale})
    return out[:limit]


def scale_ideas(notes, key, scales, limit=2):
    """Scales besides plain major and minor that suit what was sung, on the likely tonics."""
    if key.get("tonic") is None:
        return []
    hist = _hist(notes, key["offset"])
    if hist.sum() == 0 or np.count_nonzero(hist > 0.02 * hist.sum()) < 4:
        return []
    hist = hist / hist.sum()
    tonics = {key["tonic"], *(o["tonic"] for o in options(key))}
    found = []
    for tonic in tonics:
        plain = max(hist[[(tonic + s) % 12 for s in steps]].sum() for steps in (MAJOR_STEPS, MINOR_STEPS))
        for scale, steps in scales.items():
            if scale in ("major", "minor", "chromatic"):
                continue
            fit = hist[[(tonic + s) % 12 for s in steps]].sum()
            # A mode shares its notes with some major key, so it only counts on the tonic the melody rests on, and has to
            # explain more than major and minor do there. A smaller scale has to do nearly as well with fewer notes.
            if (tonic == key["tonic"] and fit >= plain + 0.03) or (len(steps) < 7 and fit >= max(0.95, plain - 0.02)):
                found.append((fit - 0.02 * len(steps) + 0.5 * hist[tonic] + 0.05 * (tonic == key["tonic"]), tonic, scale))
    found.sort(key=lambda x: -x[0])
    return [{"name": f"{NAMES[t]} {scale}", "tonic": t, "scale": scale} for _, t, scale in found[:limit]]


def miss(notes, scale_pcs):
    """(cents, offset): how far notes are from a scale on average, by length, at the tuning where they are closest.
    notes are (start, end, centre). A singer far from A440 is possible but less likely, so it costs a little."""
    c, w = (np.array(x, dtype=float) for x in zip(*((n[2], n[1] - n[0]) for n in notes if n[2] is not None and np.isfinite(n[2]))))
    grid = np.array([100 * pc + turn for pc in scale_pcs for turn in (-1200, 0, 1200)])
    far = lambda off: float(np.average(np.abs(((c - off) % 1200)[:, None] - grid).min(1), weights=w))       # noqa: E731
    cost, off = min((far(off) + 0.15 * abs(off), abs(off), off) for off in range(-45, 50, 5))[::2]
    return cost, off


def fits(notes):
    """The 12 major and relative minor pairs, best first: [{"names", "cents", "offset"}]. A melody of few notes fits
    several equally well, which a single detected key hides. Names are in order of how likely the tonic is."""
    if not any(n[2] is not None and np.isfinite(n[2]) for n in notes):
        return []
    out = []
    for t in range(12):
        cents, off = miss(notes, [(t + s) % 12 for s in MAJOR_STEPS])
        hist = np.zeros(12)
        for a, b, centre in notes:
            if centre is not None and np.isfinite(centre):
                hist[int(np.round((centre - off) / 100)) % 12] += b - a
        like = {f"{NAMES[k]} {q}": float(np.nan_to_num(np.corrcoef(hist, np.roll(prof, k))[0, 1])) for k, q, prof in ((t, "major", MAJOR), ((t + 9) % 12, "minor", MINOR))}
        out.append({"names": sorted(like, key=lambda n: -like[n]), "cents": round(cents, 1), "offset": off, "like": max(like.values())})
    out.sort(key=lambda f: (f["cents"], -f["like"]))
    return [{k: f[k] for k in ("names", "cents", "offset")} for f in out]


A_OCTAVES = tuple(range(21, 118, 12))  # A0 through A8


def grid_pitch(midi, offset=0.0, bend=None, stretch=None):
    """Grid pitch in cents. Interpolate stretch offsets between successive A's."""
    step = bend[midi % 12] if bend is not None else 0.0
    extra = float(np.interp(midi, A_OCTAVES, stretch)) if stretch is not None else 0.0
    return midi * 100 + offset + step + extra


def nearest_scale_cents(cents, scale_pcs, offset=0.0, bend=None, stretch=None):
    """Nearest scale note (in cents) to `cents`. offset != 0 keeps a sharp/flat take in its own tuning."""
    base = int(np.round((cents - offset) / 100))
    best = None
    for k in range(-8, 9):                          # a single-note scale can be far away, especially when stretched
        cand = base + k
        if cand % 12 in scale_pcs:
            c = grid_pitch(cand, offset, bend, stretch)
            if best is None or abs(c - cents) < abs(best - cents):
                best = c
    return float(best)
