"""Per-note tools: shaping, levels, fades, formants, tone, note timing, note assignment and MIDI.

Everything is keyed by a note's persistent id (uid). A detected note's uid is its original position, so edits
saved before notes could be split still point at the right note. Splits get new ids; merges keep the first.
All positions are in source time; the caller maps them through a timing edit.
"""
import struct
from dataclasses import replace

import librosa
import numpy as np

from vocalfix import core
from vocalfix.analysis import key as keymod
from vocalfix.analysis import notes as notesmod
from vocalfix.curve import target as targetmod

SR = 44100
FS = 1 / core.FRAME_S
LINK_S = 0.03            # notes closer than this share a boundary
MIN_NOTE_S = 0.05
ENV_HZ = 500             # gain envelope resolution


# ---------------------------------------------------------------- note identity and assignment
def uid(note, position):
    return position if getattr(note, "uid", None) is None else note.uid


def by_uid(notes):
    return {uid(n, i): n for i, n in enumerate(notes)}


def position_of(notes):
    return {uid(n, i): i for i, n in enumerate(notes)}


def assignment(notes):
    """What a session has to store to rebuild its notes."""
    return [{"uid": uid(n, i), "start": n.start, "end": n.end, "midi": n.midi_game, "octave": n.octave,
             "glide": n.glide, "onset": n.onset, "edited": n.edited} for i, n in enumerate(notes)]


def retrack(raw_f0, spec):
    """The detected pitch with each note's octave override applied."""
    f0 = np.array(raw_f0, dtype=np.float64)
    for s in spec:
        if s.get("octave"):
            f0[round(s["start"] * FS):round(s["end"] * FS)] *= 2.0 ** s["octave"]
    return f0


def rebuild(spec, old, track, key, cfg, offset=0.0):
    """Notes for an assignment. Untouched notes keep their analysis; changed ones are measured again."""
    before = by_uid(old)
    out = []
    for s in sorted(spec, key=lambda s: s["start"]):
        was = before.get(s["uid"])
        same = was is not None and abs(was.start - s["start"]) < 1e-6 and abs(was.end - s["end"]) < 1e-6 \
            and was.octave == s.get("octave", 0)
        if same:
            out.append(replace(was, uid=s["uid"], glide=s.get("glide"), onset=s.get("onset"), edited=s.get("edited", False)))
            continue
        note = notesmod.Note(s["start"], s["end"], s["midi"], uid=s["uid"], octave=s.get("octave", 0),
                             glide=s.get("glide"), onset=s.get("onset"), edited=s.get("edited", True))
        notesmod.decompose(note, track, cfg)
        if np.isfinite(note.centre):
            note.target = keymod.nearest(key, note.centre, (note.start + note.end) / 2, offset)
        out.append(note)
    return out


def _trill_points(note, track, min_run_s=0.05):
    """Where a trill changes note: the smoothed pitch settles on another semitone for at least min_run_s."""
    i0, i1 = round(note.start * FS), round(note.end * FS)
    c = notesmod._fill_gaps(core.hz_to_cents(track.f0[i0:i1]), max_gap=5)
    ok = np.isfinite(c)
    if ok.sum() < 10:
        return []
    c = np.where(ok, c, np.interp(np.arange(len(c)), np.flatnonzero(ok), c[ok]))
    lo, hi = np.percentile(c, [10, 90])
    if hi - lo < 70:                          # one note with vibrato, not a trill
        return []
    high = c > (lo + hi) / 2
    edges = [0, *(np.flatnonzero(high[1:] != high[:-1]) + 1), len(c)]
    need = max(round(min_run_s * FS), round(MIN_NOTE_S * FS))
    points = []
    for k in range(1, len(edges) - 1):
        last = points[-1] if points else 0
        if edges[k] - last >= need and edges[k + 1] - edges[k] >= need:
            points.append(edges[k])
    return [(i0 + p) / FS for p in points]


def reassign(spec, op, ids, track, notes, at=None, value=None):
    """Apply one assignment change and return the new spec. Raises ValueError with a message for the singer."""
    spec = sorted((dict(s) for s in spec), key=lambda s: s["start"])
    where = {s["uid"]: k for k, s in enumerate(spec)}
    ids = [i for i in ids if i in where]
    if not ids:
        raise ValueError("Select a note first.")
    first = spec[where[ids[0]]]
    if op in ("split", "trill"):
        fresh = max(where) + 1
        for i in ids:
            s = spec[where[i]]
            cuts = [at] if op == "split" else _trill_points(by_uid(notes)[i], track)
            if op == "split" and not (at is not None and s["start"] + MIN_NOTE_S <= at <= s["end"] - MIN_NOTE_S):
                if len(ids) > 1:
                    continue
                raise ValueError("Move the playhead further inside the note to split it.")
            for cut in cuts:
                new = {**s, "uid": fresh, "start": round(float(cut), 4), "glide": None, "onset": None, "edited": True}
                fresh += 1
                s["end"], s["edited"] = new["start"], True
                spec.append(new)
                s = new
        if fresh == max(where) + 1:
            raise ValueError("There is nothing to split there." if op == "split" else "No trill found in this note.")
    elif op == "merge":
        order = sorted(where[i] for i in ids)
        if len(order) < 2:
            raise ValueError("Select two or more neighbouring notes to merge.")
        if order != list(range(order[0], order[-1] + 1)):
            raise ValueError("Only neighbouring notes can be merged.")
        if any(spec[b]["start"] - spec[a]["end"] > 0.3 for a, b in zip(order, order[1:])):
            raise ValueError("These notes have a pause between them, so they stay separate.")
        keep = spec[order[0]]
        keep["end"], keep["edited"] = spec[order[-1]]["end"], True
        spec = [s for k, s in enumerate(spec) if k not in order[1:]]
    elif op in ("start", "end"):
        k = where[ids[0]]
        prev, following = (spec[k - 1] if k else None), (spec[k + 1] if k + 1 < len(spec) else None)
        limit = len(track.f0) / FS
        if op == "start":
            linked = prev is not None and first["start"] - prev["end"] < LINK_S
            low = 0.0 if prev is None else prev["start"] + MIN_NOTE_S if linked else prev["end"]
            t = float(np.clip(at, low, first["end"] - MIN_NOTE_S))
            if linked:
                prev["end"], prev["edited"] = round(t, 4), True
        else:
            linked = following is not None and following["start"] - first["end"] < LINK_S
            high = limit if following is None else following["end"] - MIN_NOTE_S if linked else following["start"]
            t = float(np.clip(at, first["start"] + MIN_NOTE_S, high))
            if linked:
                following["start"], following["edited"] = round(t, 4), True
        first[op], first["edited"] = round(t, 4), True
    elif op == "octave":
        for i in ids:
            s = spec[where[i]]
            s["octave"], s["edited"] = int(np.clip(s.get("octave", 0) + int(value), -3, 3)), True
    elif op == "glide":
        for i in ids:
            spec[where[i]]["glide"] = None if value is None else float(np.clip(value, 0, 250))
    elif op == "onset":
        if at is not None and not first["start"] <= at < first["end"] - 0.02:
            raise ValueError("Put the playhead inside the note, where its beat should land.")
        first["onset"] = None if at is None else round(float(at), 4)
    else:
        raise ValueError("Unknown note change.")
    return sorted(spec, key=lambda s: s["start"])


def musical_onset(note, f0, audio):
    """Where the note is felt to start: its vowel, after any consonant. A singer lands the vowel on the beat."""
    if note.onset is not None and note.start <= note.onset < note.end:
        return note.onset
    a, b = round(note.start * FS), min(len(f0), round(note.end * FS))
    voiced = np.asarray(f0[a:b]) > 0
    if len(voiced) < 5 or voiced[:3].all():
        return note.start
    hop = int(SR * core.FRAME_S)
    level = np.array([np.sqrt(np.mean(np.square(audio[k * hop:(k + 1) * hop])) + 1e-12) if k * hop < len(audio) else 0 for k in range(a, b)])
    loud = level > 0.25 * np.median(level[voiced]) if voiced.any() else voiced
    ok = voiced & loud
    for k in range(min(len(ok) - 2, max(3, len(ok) // 2))):
        if ok[k:k + 3].all():
            return round((a + k) / FS, 4)
    return note.start


def joins(notes):
    """Frame -> transition (ms) for boundaries with their own setting. 0 is a hard separation."""
    return {round(n.start * FS): n.glide for n in notes if getattr(n, "glide", None) is not None}


def remap_edits(edits, before, after):
    """Carry note-keyed settings across a split or merge: a moved note's halves both keep its shift."""
    old, new = by_uid(before), by_uid(after)
    parents = {}
    for i, n in new.items():
        if i in old:
            parents[i] = i
            continue
        mid = (n.start + n.end) / 2
        parents[i] = next((k for k, o in old.items() if o.start <= mid < o.end), None)
    out = []
    for e in edits:
        e = dict(e)
        if e.get("targets"):
            targets = {}
            for i, n in new.items():
                p = parents[i]
                if p is None or str(p) not in e["targets"] or not np.isfinite(n.centre):
                    continue
                was = old[p].centre
                target = e["targets"][str(p)]
                targets[str(i)] = target if i == p and was == n.centre else round(n.centre + target - was, 2)
            e["targets"] = targets
        if e.get("note_scope") is not None:
            scope = set(e["note_scope"])
            e["note_scope"] = [i for i in new if parents[i] in scope]
        if e.get("centering"):
            spec = dict(e["centering"])
            for field in ("notes", "selection"):
                if spec.get(field) is not None:
                    chosen = set(spec[field])
                    spec[field] = [i for i in new if parents[i] in chosen]
            e["centering"] = spec
        if e.get("shapes"):
            shapes = {}
            for i in new:
                shape = e["shapes"].get(str(parents[i]))
                tail = None
                if i == parents[i] and new[i].end > old[i].end + 1e-6:      # merged: the last part owns the end
                    last = next((k for k, o in old.items() if k not in new and abs(o.end - new[i].end) < 1e-6), None)
                    tail = e["shapes"].get(str(last), {}) if last is not None else None
                if shape is None and not tail:
                    continue
                shape = dict(shape or {})
                if tail is not None:
                    shape.update(dt_end=tail.get("dt_end", 0.0), fade_out=tail.get("fade_out", 0.0))
                if i != parents[i]:                     # the right half of a split
                    shape.update(dt_start=0.0, fade_in=0.0)
                elif new[i].end < old[i].end - 1e-6:    # the left half
                    shape.update(dt_end=0.0, fade_out=0.0)
                shapes[str(i)] = shape
            e["shapes"] = shapes
        if e.get("targets") == {} and e.get("method") == "manual":
            continue
        if e.get("shapes") == {} and e.get("method") == "notes":
            continue
        out.append(e)
    return out


# ---------------------------------------------------------------- sibilants, breaths, levels
def unvoiced_events(audio, f0, sibilants=0.5, breaths=0.5):
    """Sibilants and breaths: [{"kind", "start", "end"}]. Bright and noisy is a sibilant; soft and long a breath.
    Sensitivities run from 0 (only the clearest) to 1."""
    hop = int(SR * core.FRAME_S)
    n = min(len(f0), len(audio) // hop)
    if n < 3:
        return []
    spec = np.abs(librosa.stft(np.asarray(audio, dtype=np.float32), n_fft=1024, hop_length=hop, center=True)) ** 2
    n = min(n, spec.shape[1])
    spec = spec[:, :n]
    freqs = librosa.fft_frequencies(sr=SR, n_fft=1024)
    total = spec.sum(0) + 1e-12
    bright = spec[freqs >= 4000].sum(0) / total
    db = 10 * np.log10(total / max(np.percentile(total, 98), 1e-9) + 1e-12)
    free = np.asarray(f0[:n]) <= 0
    split = 0.65 - 0.4 * sibilants
    out = []
    for kind, mask, shortest in (("sibilant", free & (bright > split) & (db > -32 - 20 * sibilants), 0.03),
                                 ("breath", free & (bright <= split) & (db > -48 - 20 * breaths) & (db < -14), 0.2 - 0.16 * breaths)):
        edges = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int)))
        for a, b in zip(edges[::2], edges[1::2]):
            if (b - a) * core.FRAME_S >= shortest:
                out.append({"kind": kind, "start": round(a / FS, 2), "end": round(b / FS, 2)})
    return sorted(out, key=lambda e: e["start"])


def mark_events(events, detected, kind, start, end):
    """The events with start..end marked as one kind, cleared ("none"), or put back as detected ("auto")."""
    out = []
    for e in events:
        for a, b in ((e["start"], min(e["end"], start)), (max(e["start"], end), e["end"])):
            if b - a >= 0.01:
                out.append({**e, "start": round(a, 3), "end": round(b, 3)})
    if kind == "auto":
        fresh = [(e["kind"], max(e["start"], start), min(e["end"], end)) for e in detected]
    else:
        fresh = [] if kind == "none" else [(kind, start, end)]
    joined = []
    for e in sorted(out + [{"kind": k, "start": a, "end": b} for k, a, b in fresh if b > a], key=lambda e: e["start"]):
        if joined and joined[-1]["kind"] == e["kind"] and e["start"] - joined[-1]["end"] < 0.001:
            joined[-1] = {**joined[-1], "end": max(joined[-1]["end"], e["end"])}
        else:
            joined.append(e)
    return joined


def event_note(event, notes):
    """The uid of the note an event belongs to: the one it sits in, else the one it leads into, else the last."""
    mid = (event["start"] + event["end"]) / 2
    best, distance = None, 0.6
    for i, n in enumerate(notes):
        gap = 0 if n.start <= mid < n.end else n.start - mid if mid < n.start else (mid - n.end) + 0.3
        if gap < distance:
            best, distance = uid(n, i), gap
    return best


def levels(audio, notes):
    """RMS of each note in dB, by uid."""
    out = {}
    for i, n in enumerate(notes):
        seg = np.asarray(audio[int(n.start * SR):int(n.end * SR)], dtype=np.float64)
        if len(seg):
            out[uid(n, i)] = round(float(10 * np.log10(np.mean(seg ** 2) + 1e-10)), 1)
    return out


def leveling(audio, notes, ids, quiet=0.5, loud=0.5, limit_db=12.0):
    """Gain per note: quiet ones come up and loud ones come down toward the average level of the selection."""
    level = {i: v for i, v in levels(audio, notes).items() if i in ids and v > -70}
    if len(level) < 2:
        return {}
    lengths = {i: n.end - n.start for i, n in by_uid(notes).items()}
    mean = np.average(list(level.values()), weights=[lengths[i] for i in level])
    # Far below the rest is a breath, a pause or the tail of a word: raising it would only bring up noise.
    usual = float(np.median(list(level.values())))
    return {i: round(float(np.clip((quiet if v < mean else loud) * (mean - v), -limit_db, limit_db)), 2)
            for i, v in level.items() if v > usual - 20}


def _extents(notes, duration):
    """The audio each note owns: its own span plus the consonant leading in and the tail, up to its neighbours."""
    out = {}
    for i, n in enumerate(notes):
        left = notes[i - 1].end if i else 0.0
        right = notes[i + 1].start if i + 1 < len(notes) else duration
        out[uid(n, i)] = (max(min(left, n.start), n.start - 0.12), min(max(right, n.end), n.end + 0.08))
    return out


def gain_envelope(notes, shapes, events, duration, amount=1.0, glide_ms=30):
    """Linear gain over source time at ENV_HZ, or None when no note changes level."""
    n = int(np.ceil(duration * ENV_HZ)) + 1
    db = np.zeros(n)
    fades = np.ones(n)
    changed = False
    extents = _extents(notes, duration)
    index = lambda t: int(np.clip(round(t * ENV_HZ), 0, n - 1))        # noqa: E731
    muted = np.zeros(n)
    owned = np.zeros(n, bool)
    for i, note in by_uid(notes).items():
        s = shapes.get(str(i))
        if s is None:
            continue
        a, b = (index(t) for t in extents[i])
        if s.gain_db:
            db[a:b] = amount * s.gain_db
            changed = True
        if s.mute:
            muted[a:b] = amount
            changed = True
        for seconds, side in ((s.fade_in, 1), (s.fade_out, -1)):
            length = min(b - a, int(seconds * ENV_HZ))
            if length < 2 or amount == 0:
                continue
            ramp = np.linspace(0, 1, length) ** (4.0 ** s.fade_curve)
            ramp = 1 - amount * (1 - ramp)
            if side > 0:
                fades[a:a + length] *= ramp
            else:
                fades[b - length:b] *= ramp[::-1]
            changed = True
    for event in events:
        s = shapes.get(str(event_note(event, notes)))
        gain = 0 if s is None else s.sibilant_db if event["kind"] == "sibilant" else s.breath_db
        if gain:
            a, b = index(event["start"]), index(event["end"])
            free = ~owned[a:b]
            db[a:b] += np.where(free, amount * gain, 0)
            owned[a:b] = True
            changed = True
    if not changed:
        return None
    k = max(3, int(np.clip(glide_ms, 6, 250) / 1000 * ENV_HZ)) | 1
    window = np.hanning(k + 2)[1:-1]
    window /= window.sum()
    smooth = lambda x: np.convolve(np.pad(x, k // 2, mode="edge"), window, mode="valid")       # noqa: E731
    env = 10 ** (smooth(db) / 20) * fades
    return env * (1 - smooth(muted)) if muted.any() else env


def apply_gain(audio, env, to_source=None):
    """Multiply by the envelope. to_source maps output seconds to source seconds after a timing edit."""
    t = np.arange(len(audio)) / SR
    gain = np.interp(to_source(t) if to_source else t, np.arange(len(env)) / ENV_HZ, env)
    gain = core.across(gain, audio)
    touched = np.abs(gain - 1) > 1e-6
    return np.where(touched, audio * gain, audio).astype(np.asarray(audio).dtype, copy=False)


# ---------------------------------------------------------------- pitch shape
def shape_correction(track, notes, shapes, cfg, amount=1.0, glide_ms=90, *, pitch_only=None):
    """Cents to add for each note's own modulation, drift, entry, exit and pitch offset."""
    cents = track.cents if hasattr(track, "cents") else core.hz_to_cents(track.f0)
    out, groups = np.zeros(len(cents)), np.full(len(cents), -1)
    voiced = np.isfinite(cents)
    touched = []
    for i, note in by_uid(notes).items():
        s = shapes.get(str(i))
        if s is None or not np.isfinite(note.centre):
            continue
        expression = {"drift": s.drift, "vibrato": s.vibrato, "entry": s.entry, "exit": s.exit}
        if not s.pitch and all(v == 1 for v in expression.values()):
            continue
        i0, i1 = round(note.start * FS), min(len(cents), round(note.end * FS))
        dev = np.where(voiced, cents - note.centre, 0.0)
        shaped = targetmod.shape_expression(dev, cents, [note], cfg, expression)
        movement = shaped[i0:i1] - dev[i0:i1]
        if pitch_only is not None:
            movement[pitch_only[i0:i1]] = 0
        out[i0:i1] = amount * np.where(voiced[i0:i1], movement + s.pitch, 0.0)
        groups[i0:i1] = i
        touched.append((note.start, note.end))
    if touched:
        out = targetmod.glide_joins(out, voiced, groups, glide_ms, keep_unedited=True, joins=joins(notes))
    return out, touched


# ---------------------------------------------------------------- timing from note edges
def timing_edits(notes, shapes, duration, amount=1.0, gap=0.03):
    """Knot lists [(source, wanted), ...] for moved or resized notes. Linked notes share their boundary; pauses
    absorb the change otherwise. The unmoved boundary on each side holds."""
    pts = []                                       # [source, wanted, moved]
    for i, n in enumerate(notes):
        s = shapes.get(str(uid(n, i)))
        ds, de = (amount * s.dt_start, amount * s.dt_end) if s else (0.0, 0.0)
        if pts and n.start - pts[-1][0] < LINK_S:
            if ds:
                pts[-1][1:] = [pts[-1][0] + ds, True]     # the later note's attack decides a shared boundary
        else:
            pts.append([n.start, n.start + ds, bool(ds)])
        if s and s.attack != 1:
            head = min(0.12, 0.4 * (n.end - n.start))
            pts.append([n.start + head, n.start + ds + head * (1 + amount * (1 / s.attack - 1)), True])
        pts.append([n.end, n.end + de, bool(de)])
    pts = [[0.0, 0.0, False], *(p for p in pts if 0.02 < p[0] < duration - 0.02), [duration, duration, False]]
    for a, b in zip(pts, pts[1:]):                 # keep order without moving a boundary the singer left alone
        if b[2]:
            b[1] = max(b[1], a[1] + gap)
    for b, a in zip(pts[::-1], pts[-2::-1]):
        if a[2]:
            a[1] = min(a[1], b[1] - gap)
    spans, k = [], 1
    while k < len(pts) - 1:
        if not pts[k][2]:
            k += 1
            continue
        j = k
        while pts[j][2]:
            j += 1
        run = [(p[0], p[1]) for p in pts[k:j]]
        if all(b[1] - a[1] >= 0.012 for a, b in zip(pts[k - 1:j], pts[k:j + 1])):
            spans.append((pts[k - 1][0], pts[j][0], run))
        else:
            raise ValueError("There isn't enough room to move this note that far.")
        k = j
    return spans


def quantize(notes, ids, grid, strength=1.0, reach=0.25, onsets=None):
    """dt_start / dt_end per uid: each note moves so its musical start nears the closest grid time. Lengths stay."""
    grid = np.asarray(sorted(grid), dtype=float)
    out = {}
    if not len(grid):
        return out
    ordered = [(uid(n, i), n) for i, n in enumerate(notes)]
    for i, n in ordered:
        if i not in ids:
            continue
        felt = (onsets or {}).get(i, n.start)
        d = float(grid[np.argmin(np.abs(grid - felt))] - felt)
        if abs(d) <= reach:
            out[i] = {"dt_start": round(strength * d, 4), "dt_end": round(strength * d, 4)}
    return _link_ends(ordered, out)


def follow(notes, onsets, wanted, strength=1.0, reach=0.3):
    """Like quantize, but each note has its own time to go to: {uid: seconds}. None or too far away stays put."""
    out = {}
    for i, t in onsets.items():
        if wanted.get(i) is not None and abs(wanted[i] - t) <= reach:
            d = round(strength * (wanted[i] - t), 4)
            out[i] = {"dt_start": d, "dt_end": d}
    return _link_ends([(uid(n, i), n) for i, n in enumerate(notes)], out)


def _link_ends(ordered, out):
    for (i, a), (j, b) in zip(ordered, ordered[1:]):
        if i in out and b.start - a.end < LINK_S:             # a linked end follows the next note's start
            out[i]["dt_end"] = out.get(j, {}).get("dt_start", 0.0)
    return out


# ---------------------------------------------------------------- formants
def formant_curve(notes, shapes, duration, amount=1.0, glide_ms=60):
    """Formant shift in cents per 10 ms frame, eased between notes, or None."""
    n = int(np.ceil(duration * FS)) + 1
    curve = np.zeros(n)
    for i, note in by_uid(notes).items():
        s = shapes.get(str(i))
        if s is not None and s.formant:
            curve[round(note.start * FS):round(note.end * FS)] = amount * s.formant
    if not curve.any():
        return None
    k = max(3, int(np.clip(glide_ms, 20, 250) / 1000 * FS)) | 1
    window = np.hanning(k + 2)[1:-1]
    return np.convolve(np.pad(curve, k // 2, mode="edge"), window / window.sum(), mode="valid")


def shift_formants(audio, cents_at, f0_at=None, n_fft=2048):
    """Move the spectral envelope and leave the harmonics where they are. cents_at(seconds) gives the shift."""
    if np.ndim(audio) == 2:
        return np.stack([shift_formants(c, cents_at, f0_at, n_fft) for c in audio.T], 1)
    x = np.asarray(audio, dtype=np.float32)
    hop = n_fft // 4
    spec = librosa.stft(x, n_fft=n_fft, hop_length=hop)
    shift = np.asarray(cents_at(np.arange(spec.shape[1]) * hop / SR))
    active = np.flatnonzero(np.abs(shift) > 0.5)
    if not len(active):
        return audio
    logmag = np.log(np.abs(spec[:, active]) + 1e-7)
    cep = np.fft.irfft(logmag, n=n_fft, axis=0)
    f0 = np.asarray(f0_at(active * hop / SR)) if f0_at else np.zeros(len(active))
    order = np.clip(np.where(f0 > 0, 0.55 * SR / np.maximum(f0, 60), 80), 24, 220).astype(int)
    q = np.minimum(np.arange(n_fft), n_fft - np.arange(n_fft))[:, None]
    lifter = np.clip((order * 1.15 - q) / (0.3 * order), 0, 1)
    env = np.fft.rfft(cep * lifter, axis=0).real
    bins = np.arange(env.shape[0])
    gain = np.empty_like(env)
    for k in range(env.shape[1]):
        moved = np.interp(bins / 2 ** (shift[active[k]] / 1200), bins, env[:, k])
        gain[:, k] = np.clip(moved - env[:, k], -3.0, 3.0)
    spec[:, active] *= np.exp(gain)
    y = librosa.istft(spec, hop_length=hop, length=len(x))
    # keep the take's own samples wherever nothing moves, and the same loudness where it does
    mask = np.zeros(spec.shape[1])
    mask[active] = 1
    w = np.clip(np.interp(np.arange(len(x)) / hop, np.arange(len(mask)), mask), 0, 1)
    on = w > 0.99
    if on.any():
        y = y * float(np.clip(np.sqrt(np.mean(x[on] ** 2) / max(np.mean(y[on] ** 2), 1e-12)), 0.5, 2))
    return np.where(w > 0, x * (1 - w) + y * w, audio).astype(np.asarray(audio).dtype, copy=False)


# ---------------------------------------------------------------- tone: EQ and overtones
EQ_HZ = (80, 160, 320, 640, 1250, 2500, 5000, 10000)
EQ_KEYS = tuple(f"eq_{k}" for k in range(1, 9))
OVERTONES = 9            # the fundamental and the seven overtones above it, then everything higher as one
OVER_KEYS = tuple(f"over_{k}" for k in range(1, OVERTONES + 1))


def tone_curves(notes, shapes, duration, amount=1.0, glide_ms=60):
    """(EQ dB per band and frame, overtone dB per overtone and frame), eased between notes, or None."""
    n = int(np.ceil(duration * FS)) + 1
    out = np.zeros((len(EQ_KEYS) + OVERTONES, n))
    extents = _extents(notes, duration)
    for i, note in by_uid(notes).items():
        s = shapes.get(str(i))
        if s is None:
            continue
        values = amount * np.array([getattr(s, k) for k in EQ_KEYS + OVER_KEYS])
        if values.any():
            a, b = extents[i]                          # the consonant before a note takes on its tone too
            out[:, round(a * FS):max(round(a * FS) + 1, round(b * FS))] = values[:, None]
    if not out.any():
        return None
    k = max(3, int(np.clip(glide_ms, 20, 250) / 1000 * FS)) | 1
    window = np.hanning(k + 2)[1:-1]
    out = np.apply_along_axis(lambda x: np.convolve(np.pad(x, k // 2, mode="edge"), window / window.sum(), mode="valid"), 1, out)
    return out[:len(EQ_KEYS)], out[len(EQ_KEYS):]


def shape_tone(audio, eq_at, over_at, f0_at, n_fft=2048):
    """Filter the sound over time without touching its pitch or phase. eq_at and over_at give dB per band at seconds."""
    if np.ndim(audio) == 2:
        return np.stack([shape_tone(c, eq_at, over_at, f0_at, n_fft) for c in audio.T], 1)
    x = np.asarray(audio, dtype=np.float32)
    hop = n_fft // 4
    times = np.arange(len(x) // hop + 1) * hop / SR
    eq, over = eq_at(times), over_at(times)
    active = np.flatnonzero((np.abs(eq).max(0) > 0.01) | (np.abs(over).max(0) > 0.01))
    if not len(active):
        return audio
    lo, hi = max(0, active[0] - 4), min(len(times), active[-1] + 5)           # only the part that changes
    part = x[lo * hop:min(len(x), hi * hop)]
    spec = librosa.stft(part, n_fft=n_fft, hop_length=hop)
    freqs = np.maximum(librosa.fft_frequencies(sr=SR, n_fft=n_fft), 1.0)
    octave = np.log2(freqs)
    f0 = np.nan_to_num(np.asarray(f0_at(times), dtype=float))
    # flat around each overtone and crossing halfway to the next; the fundamental's setting stops below it
    centers = np.arange(1, OVERTONES + 1)
    knots = np.r_[0.3, np.stack([centers - 0.3, centers + 0.3], 1).ravel()]
    for j in active:
        if j - lo >= spec.shape[1]:
            break
        db = np.interp(octave, np.log2(EQ_HZ), eq[:, j])
        if f0[j] > 0 and over[:, j].any():
            db = db + np.interp(freqs / f0[j], knots, np.r_[0.0, np.repeat(over[:, j], 2)])
        spec[:, j - lo] *= 10 ** (db / 20)
    y = librosa.istft(spec, hop_length=hop, length=len(part))
    touched = np.zeros(len(times), bool)
    touched[active] = True
    near = np.convolve(touched, np.ones(5), mode="same") > 0                   # a frame reaches two hops each way
    keep = ~np.repeat(near, hop)[lo * hop:lo * hop + len(part)]
    y[:len(keep)][keep] = part[:len(keep)][keep]
    out = np.array(audio, copy=True)
    out[lo * hop:lo * hop + len(part)] = y
    return out


def tone_profile(audio, notes, f0, points=96):
    """Average sound of some notes in dB: a fine spectrum to draw, the level in each EQ band and of each overtone."""
    n_fft, hop = 4096, 1024
    power, heard, over, voiced = np.zeros(n_fft // 2 + 1), 0, np.zeros(OVERTONES), 0
    freqs = librosa.fft_frequencies(sr=SR, n_fft=n_fft)
    for note in notes:
        part = np.asarray(audio[int(note.start * SR):int(note.end * SR)], dtype=np.float32)
        if len(part) < hop:
            continue
        spec = np.abs(librosa.stft(part, n_fft=n_fft, hop_length=hop, pad_mode="constant")) ** 2
        power += spec.sum(1)
        heard += spec.shape[1]
        at = np.clip(np.round((note.start + np.arange(spec.shape[1]) * hop / SR) * FS).astype(int), 0, len(f0) - 1)
        for j, hz in enumerate(f0[at]):
            if not hz > 0:
                continue
            number = np.round(freqs / hz)
            near = np.abs(freqs / hz - number) < 0.3
            over[:-1] += [spec[near & (number == k), j].sum() for k in range(1, OVERTONES)]
            over[-1] += spec[number >= OVERTONES, j].sum()
            voiced += 1
    if not heard:
        return None
    db = lambda v: np.round(10 * np.log10(np.maximum(v, 1e-12)), 1).tolist()   # noqa: E731
    grid = np.geomspace(50, 16000, points)
    ratio = (grid[1] / grid[0]) ** 0.5
    band = lambda hz, r: power[(freqs >= hz / r) & (freqs < hz * r)].sum() / heard      # noqa: E731
    fine = np.interp(grid, freqs, power / heard)
    fine = [max(band(hz, ratio) / max(1, np.sum((freqs >= hz / ratio) & (freqs < hz * ratio))), 0) or f for hz, f in zip(grid, fine)]
    return {"hz": np.round(grid, 1).tolist(), "db": db(np.array(fine)), "bands": db(np.array([band(hz, 2 ** 0.5) for hz in EQ_HZ])),
            "overtones": db(over / voiced) if voiced else None}


# ---------------------------------------------------------------- MIDI
def _varlen(v):
    out = [v & 0x7F]
    while v := v >> 7:
        out.append((v & 0x7F) | 0x80)
    return bytes(reversed(out))


def _beat_ticks(beats, bar, meter, ppq):
    """(times, ticks) that put bar 1 on a bar line of the file while every beat keeps its real time."""
    beats = np.asarray(beats, dtype=float)
    down = float(beats[bar])
    if down < 0.005:
        return beats[bar:], ppq * np.arange(len(beats) - bar)
    natural = down / (beats[bar + 1] - down)
    lead = max(1, round(natural / meter)) * meter              # the lead-in fills whole bars at its own tempo
    if lead * 60 / down > 400:
        lead = natural
    return np.r_[0.0, beats[bar:]], np.r_[0, np.round(ppq * (lead + np.arange(len(beats) - bar)))]


def midi_file(events, tempo=120.0, ppq=480, grid=None, meter=4):
    """A one-track MIDI file. events: [(start_s, end_s, midi_note, velocity)]. With a beat grid the file carries
    its tempo map and meter, so the notes keep their times and sit against the right bars."""
    msgs = []
    if grid and len(grid["beats"]) > grid["bar"] + 1:
        times, ticks = _beat_ticks(grid["beats"], grid["bar"], meter, ppq)
        last = (ticks[-1] - ticks[-2]) / (times[-1] - times[-2])
        tick = lambda t: round(float(np.interp(t, times, ticks) + max(0, t - times[-1]) * last))        # noqa: E731
        msgs.append((0, 0, b"\xff\x58\x04" + bytes([meter, 2, 24, 8])))
        was = None
        for t0, t1, k0, k1 in zip(times, times[1:], ticks, ticks[1:]):
            micros = round(1e6 * (t1 - t0) / ((k1 - k0) / ppq))
            if was is None or abs(micros - was) > 100:
                msgs.append((int(k0), 0, b"\xff\x51\x03" + min(micros, 0xFFFFFF).to_bytes(3, "big")))
                was = micros
    else:
        tick = lambda t: round(t * ppq * tempo / 60)               # noqa: E731
        msgs.append((0, 0, b"\xff\x51\x03" + round(60e6 / tempo).to_bytes(3, "big")))
    for start, end, pitch, velocity in events:
        a = tick(start)
        msgs += [(a, 2, bytes([0x90, pitch, velocity])), (max(a + 1, tick(end)), 1, bytes([0x80, pitch, 0]))]
    body, now = b"", 0
    for t, _, data in sorted(msgs, key=lambda m: m[:2]):
        body += _varlen(t - now) + data
        now = t
    body += b"\x00\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, ppq) + b"MTrk" + struct.pack(">I", len(body)) + body


def read_tempo_map(data):
    """{"tempo", "first", "meter", "changes": [{"bar", "tempo"}]} from a MIDI file."""
    if data[:4] != b"MThd" or len(data) < 22:
        raise ValueError("That is not a MIDI file.")
    size, _, tracks, ppq = struct.unpack(">IHHH", data[4:14])
    if ppq & 0x8000 or not ppq:
        raise ValueError("That MIDI file is timed in seconds, so it has no tempo map.")
    tempos, meters, pos = {}, {}, 8 + size
    try:
        for _ in range(tracks):
            if data[pos:pos + 4] != b"MTrk":
                break
            end = pos + 8 + int.from_bytes(data[pos + 4:pos + 8], "big")
            pos, now, status = pos + 8, 0, 0

            def number():
                nonlocal pos
                value = 0
                while True:
                    byte = data[pos]
                    pos += 1
                    value = value << 7 | byte & 0x7F
                    if byte < 0x80:
                        return value
            while pos < end:
                now += number()
                if data[pos] >= 0x80:
                    status = data[pos]
                    pos += 1
                if status == 0xFF:
                    kind = data[pos]
                    pos += 1
                    length = number()
                    body = data[pos:pos + length]
                    if kind == 0x51 and length == 3 and any(body):
                        tempos[now] = 60e6 / int.from_bytes(body, "big")
                    if kind == 0x58 and length >= 2:
                        meters[now] = max(1, round(body[0] * 4 / 2 ** body[1]))
                    pos += length
                elif status in (0xF0, 0xF7):
                    length = number()
                    pos += length
                elif status >= 0x80:
                    pos += 1 if 0xC0 <= status < 0xE0 else 2
                else:
                    raise ValueError
            pos = end
    except (IndexError, ValueError):
        raise ValueError("That MIDI file is damaged.") from None
    if not tempos:
        raise ValueError("That MIDI file has no tempo in it.")
    meter = meters[min(meters)] if meters else 4
    marks = sorted(tempos.items())
    if any(not 20 <= v <= 400 for _, v in marks):
        raise ValueError("That tempo map goes outside 20 to 400 BPM.")
    return {"tempo": round(marks[0][1] if marks[0][0] == 0 else 120.0, 2), "first": 0.0, "meter": min(meter, 12),
            "changes": [{"bar": round(1 + t / ppq / meter, 4), "tempo": round(v, 3)} for t, v in marks if t > 0]}
