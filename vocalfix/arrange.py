"""Changing how long the take is: room at the end, time put in or taken out, and a new tempo.

Each change is a step. It says where every part of the take goes, so the audio, the pitch track, the notes and the
fixes all move together. Steps are saved with the session and played back over the original recording when it opens.

    step = insert(duration, at, gap)       # or remove, room, fit
    y = audio(step, y, f0)                 # the longer or shorter take
    start = forward(step, start)           # where a sound ends up
    chord = place(step, chord)             # where a time in the song ends up

A step holds pieces, each a pair of matching time lists (before, after). Whatever no piece covers is silence. A step
made for one track may give way a little so it doesn't cut a note; its grid keeps the times that were asked for.
"""
import numpy as np

from vocalfix import core
from vocalfix.render import stretch

SR = 44100
FRAME = core.FRAME_S
MAX_LENGTH = 3600.0


def _step(kind, was, length, pieces, grid=None):
    if not 0.2 <= length <= MAX_LENGTH:
        raise ValueError("That would leave nothing of the take." if length < 0.2 else "A take can be up to an hour long.")
    pieces = [[[float(t) for t in src], [float(t) for t in dst]] for src, dst in pieces if src[-1] - src[0] > 1e-6]
    return {"kind": kind, "was": float(was), "length": float(length), "pieces": pieces, **({"grid": grid} if grid else {})}


def _clear(notes, t, early=0.06, lead=0.08):
    """Where to cut so that no note is split. notes: (start, end, heard start). A note belongs after t when it is heard
    to start there, or a moment early, and it takes the consonant that leads into it along."""
    before = 0.0
    for start, end, heard in notes:
        if heard >= t - early:
            return min(max(t, before), max(before, start - lead))
        before = max(before, end)
    return max(t, before)


def room(duration, seconds):
    return _step("room", duration, duration + seconds, [[[0, duration], [0, duration]]])


def insert(duration, at, gap, notes=()):
    """Silence of length gap at a point; everything after it comes later."""
    if at >= duration:                              # a track that has already ended only needs the room
        return room(duration, gap)
    t = min(_clear(notes, at), duration)
    parts = lambda t: [[[0, t], [0, t]], [[t, duration], [t + gap, duration + gap]]]       # noqa: E731
    return _step("insert", duration, duration + gap, parts(t), parts(at))


def remove(duration, start, end, notes=()):
    """Take a stretch out; everything after it comes earlier. The note that follows keeps its attack."""
    end = min(end, duration)
    if end <= start:
        return room(duration, 0)
    gap = end - start
    parts = lambda a, b: [[[0, a], [0, a]], [[b, duration], [b - gap, duration - gap]]]       # noqa: E731
    b = min(_clear(notes, end), duration)
    a = min(_clear(notes, start), b - gap)
    if a < 0:
        a, b = start, end
    return _step("remove", duration, duration - gap, parts(a, b), parts(start, end))


def fit(duration, before, after, onsets, stretchy):
    """Stretch the take so its beats move from the times in before to those in after. Vowels and pauses take the
    change; every note still starts where the beat puts it."""
    before, after = np.asarray(before, dtype=float), np.asarray(after, dtype=float)
    if before[-1] < duration:                       # carry the last beat's rate on past the end
        rate = (after[-1] - after[-2]) / (before[-1] - before[-2])
        before, after = np.r_[before, duration + 1], np.r_[after, after[-1] + rate * (duration + 1 - before[-1])]
    if before[0] > 0:
        before, after = np.r_[0.0, before], np.r_[0.0, after]
    ideal = lambda t: float(np.interp(t, before, after))        # noqa: E731
    start = ideal(0)
    pins, marks = [0.0], sorted(onsets)
    near = lambda t: any(abs(t - m) < 0.1 for m in marks)       # noqa: E731
    for t in sorted([*marks, *(b for b in before if 0 < b < duration and not near(b))]):
        if t - pins[-1] >= 0.08 and duration - t >= 0.08:
            pins.append(float(t))
    pins.append(duration)
    bp = [(0.0, 0.0)]
    for a, b in zip(pins, pins[1:]):
        bp += stretch._segment(a, b, ideal(a) - start, ideal(b) - start, stretchy)
    src, dst = zip(*bp)
    inside = [k for k, t in enumerate(before) if 0 < t < duration]
    line = [[0.0, *(float(before[k]) for k in inside), duration],
            [0.0, *(float(after[k]) - start for k in inside), ideal(duration) - start]]
    return _step("fit", duration, dst[-1], [[src, dst]], [line])


def undone(step):
    """The step that takes this one back, for fixes made after it."""
    flip = lambda pieces: [[dst, src] for src, dst in pieces]       # noqa: E731
    return {"kind": step["kind"], "was": step["length"], "length": step["was"], "pieces": flip(step["pieces"]),
            **({"grid": flip(step["grid"])} if "grid" in step else {})}


def _move(pieces, t, length, end):
    if not pieces:
        return float(np.clip(t, 0, length))
    if end:                                         # an end belongs to the sound before it
        src, dst = next((p for p in reversed(pieces) if t > p[0][0]), pieces[0])
    else:
        src, dst = next((p for p in pieces if t < p[0][-1]), pieces[-1])
    return float(np.clip(np.interp(t, src, dst), 0, length))


def forward(step, t, end=False):
    """Where the sound at t goes."""
    return _move(step["pieces"], t, step["length"], end)


def place(step, t, end=False):
    """Where a point in the song goes: a beat, a chord, a time a note was moved to."""
    pieces = step.get("grid") or step["pieces"]
    last = pieces[-1] if pieces else None
    if last and t > last[0][-1]:                    # after the take ends, the song carries on
        return float(t - last[0][-1] + last[1][-1])
    return _move(pieces, t, float("inf"), end)


def kept(step, t):
    return any(src[0] - 1e-9 <= t <= src[-1] + 1e-9 for src, _ in step["pieces"])


def span(step, start, end, least=0.02, move=forward):
    """The stretch after the step, or None when nothing of it is left."""
    a, b = move(step, start), move(step, end, end=True)
    return (a, b) if b - a >= least else None


def longest(step, start, end, least=0.03):
    """The longest part of a note that stays in one piece."""
    best = None
    for src, dst in step["pieces"]:
        a, b = max(start, src[0]), min(end, src[-1])
        if b - a < least:
            continue
        a, b = float(np.interp(a, src, dst)), float(np.interp(b, src, dst))
        if best is None or b - a > best[1] - best[0]:
            best = (a, b)
    return best


# ---------------------------------------------------------------- the take
def audio(step, y, f0, fade_s=0.005):
    n = int(round(step["length"] * SR))
    out = np.zeros((n, *y.shape[1:]), dtype=np.float64)
    if step["kind"] == "fit" and step["pieces"]:
        bp = tuple(np.asarray(p) for p in step["pieces"][0])
        cuts = stretch._attacks(stretch.frame_kinds(y, f0), 0.0, step["was"])
        out[:] = stretch._wsola_cut(y, 0, n, bp, cuts)
        return out.astype(y.dtype, copy=False)
    for src, dst in step["pieces"]:
        i, j = int(round(src[0] * SR)), int(round(dst[0] * SR))
        part = np.array(y[i:int(round(src[-1] * SR))], dtype=np.float64)[: max(0, n - j)]
        k = min(int(fade_s * SR), len(part) // 2)
        if k and src[0] > 0:
            part[:k] *= core.across(np.linspace(0, 1, k), part)
        if k and src[-1] < step["was"] - 1e-6:
            part[-k:] *= core.across(np.linspace(1, 0, k), part)
        out[j:j + len(part)] += part
    return out.astype(y.dtype, copy=False)


def _sources(step, n):
    """The time each new 10 ms frame comes from; NaN where the step put silence."""
    t = np.arange(n) * FRAME
    out = np.full(n, np.nan)
    for src, dst in step["pieces"]:
        inside = (t >= dst[0] - 1e-9) & (t <= dst[-1] + 1e-9)
        out[inside] = np.interp(t[inside], dst, src)
    return out


def frame_count(step, n):
    return max(1, n + int(round(step["length"] / FRAME)) - int(round(step["was"] / FRAME)))


def frames(step, values, fill=0):
    """Any 10 ms track, moved with the take."""
    values = np.asarray(values)
    at = _sources(step, frame_count(step, len(values)))
    found = np.isfinite(at)
    out = np.full(len(at), fill, dtype=np.result_type(values.dtype, type(fill)))
    out[found] = values[np.clip(np.round(at[found] / FRAME).astype(int), 0, len(values) - 1)]
    return out


def steady(step, values):
    """A 10 ms track of times that must never jump back: silence holds the last value."""
    values = np.asarray(values, dtype=float)
    at = _sources(step, frame_count(step, len(values)))
    found = np.flatnonzero(np.isfinite(at))
    at = np.interp(np.arange(len(at)), found, at[found]) if len(found) else np.zeros(len(at))
    return np.interp(at / FRAME, np.arange(len(values)), values)


# ---------------------------------------------------------------- fixes
def edit(step, e, starts):
    """One fix (as saved) after the step, or None when what it changed is gone. starts: note id -> start, for the
    notes that are left."""
    e = dict(e)
    # Time put in or taken out leaves a small move as it is; a new tempo scales it.
    moved = (lambda a, b: place(step, b) - place(step, a)) if step["kind"] == "fit" else (lambda a, b: b - a)
    r = lambda t: round(t, 4)       # noqa: E731
    if e.get("method") == "paste":
        clips = []
        for c in e.get("clips") or ():
            part, there = span(step, c["start"], c["end"], 0.03), span(step, c["at"], c["at"] + 0.03, 0.01, place)
            if part and there:
                clips.append({**c, "start": r(part[0]), "end": r(part[1]), "at": r(there[0])})
        if not clips:
            return None
        return {**e, "clips": clips, "start": min(c["at"] for c in clips), "end": max(c["at"] + c["end"] - c["start"] for c in clips)}
    whole = span(step, e["start"], e["end"])
    if whole is None:
        return None
    e["start"], e["end"] = r(whole[0]), r(whole[1])
    if e.get("spots"):
        e["spots"] = [{**s, "start": r(part[0]), "end": r(part[1])} for s in e["spots"] if (part := span(step, s["start"], s["end"]))]
    if e.get("curves"):
        bounds = e.get("curve_bounds") or [None] * len(e["curves"])
        left = []
        for line, bound in zip(e["curves"], bounds):
            line = [(r(forward(step, t)), c) for t, c in line if kept(step, t)]
            if len(line) >= 2:
                left.append((line, span(step, *bound) if bound else None))
        if not left:
            return None
        e["curves"] = [line for line, _ in left]
        if e.get("curve_bounds"):
            e["curve_bounds"] = [bound for _, bound in left]
    if e.get("anchors"):
        e["anchors"] = [(r(forward(step, a)), r(forward(step, a) + moved(a, b))) for a, b in e["anchors"] if kept(step, a)]
        if not e["anchors"]:
            return None
    known = {str(i) for i in starts}
    for field in ("targets", "shapes"):
        if e.get(field):
            e[field] = {i: v for i, v in e[field].items() if str(i) in known}
            if not e[field]:
                return None
    if e.get("shapes"):
        shapes = {}
        for i, shape in e["shapes"].items():
            shape, start = dict(shape), starts[int(i)]
            for field in ("dt_start", "dt_end"):
                if shape.get(field):
                    shape[field] = float(np.clip(r(moved(start, start + shape[field])), -5, 5))
            shapes[i] = shape
        e["shapes"] = shapes
    if e.get("note_scope") is not None:
        e["note_scope"] = [i for i in e["note_scope"] if str(i) in known]
        if not e["note_scope"]:
            return None
    if e.get("centering"):
        spec = dict(e["centering"])
        for field in ("notes", "selection"):
            if spec.get(field) is not None:
                spec[field] = [i for i in spec[field] if str(i) in known]
        e["centering"] = spec
    return e


# ---------------------------------------------------------------- the song
def song(step, s, beats=0.0, at_beat=0.0):
    """Chords, the start of bar 1 and tempo changes after time was put in (beats > 0) or taken out at a beat counted
    from bar 1."""
    out = {**s, "chords": [{**c, "start": part[0], "end": part[1]} for c in s["chords"]
                           if (part := span(step, c["start"], c["end"], move=place))]}
    if step["kind"] in ("insert", "remove") and s["source"] == "tempo":
        if at_beat <= 1e-6:                         # before bar 1: the whole count moves, whatever was cut from it
            out["first"] = round(place(step, s["first"]), 6)
            beats = min(0.0, beats - at_beat) if beats < 0 else 0.0
            at_beat = 0.0
        moved = []
        for c in s.get("changes") or ():
            k = (c["bar"] - 1) * s["meter"]
            if k >= at_beat - 1e-6 and k > 0:
                k = max(at_beat, k + beats)
            moved.append({**c, "bar": round(k / s["meter"] + 1, 4)})
        out["changes"] = list({c["bar"]: c for c in moved}.values())
    return out
