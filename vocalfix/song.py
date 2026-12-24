"""The song around the take: its bars and beats, and its chords. All times are on the heard timeline."""
import re

import librosa
import numpy as np

QUALITIES = {
    "": (0, 4, 7), "m": (0, 3, 7), "5": (0, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10),
    "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "9": (0, 2, 4, 7, 10), "maj9": (0, 2, 4, 7, 11), "m9": (0, 2, 3, 7, 10),
    "add9": (0, 2, 4, 7), "sus2": (0, 2, 7), "sus4": (0, 5, 7), "7sus4": (0, 5, 7, 10),
    "dim": (0, 3, 6), "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10), "aug": (0, 4, 8), "mmaj7": (0, 3, 7, 11),
}
ALIASES = {"maj": "", "M": "", "min": "m", "-": "m", "M7": "maj7", "min7": "m7", "-7": "m7", "sus": "sus4", "+": "aug",
           "o": "dim", "°": "dim", "o7": "dim7", "°7": "dim7", "ø": "m7b5", "mM7": "mmaj7", "M9": "maj9", "min9": "m9"}
LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
CHORD = re.compile(r"([A-G])([#b♯♭]?)([^/]*)(?:/([A-G])([#b♯♭]?))?")
DEFAULT = {"source": "backing", "tempo": 120.0, "first": 0.0, "meter": 4, "downbeat": 0, "changes": [], "chords": []}


def _pc(letter, accidental):
    return (LETTERS[letter] + {"": 0, None: 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[accidental]) % 12


def parse(name):
    """(root, bass, pitch classes) of a chord name such as F#m7 or C/E."""
    m = CHORD.fullmatch(name.strip())
    quality = m and ALIASES.get(m[3], m[3])
    if quality is None or quality not in QUALITIES:
        raise ValueError(f"{name.strip() or 'An empty chord'} is not a chord VocalFix knows. Try C, Am, G7, Fmaj7 or Dsus4.")
    root = _pc(m[1], m[2])
    bass = _pc(m[4], m[5]) if m[4] else root
    return root, bass, sorted({(root + step) % 12 for step in QUALITIES[quality]} | {bass})


def tidy(chords, duration):
    """Chords in order, inside the take, with a later one cutting short the one it overlaps."""
    out = []
    for c in sorted(chords, key=lambda c: c["start"]):
        start, end = max(0.0, float(c["start"])), min(duration, float(c["end"]))
        if end - start < 0.02:
            continue
        root, bass, pcs = parse(c["name"])
        if out and out[-1]["end"] > start:
            out[-1]["end"] = round(start, 3)
            if out[-1]["end"] - out[-1]["start"] < 0.02:
                out.pop()
        out.append({"start": round(start, 3), "end": round(end, 3), "name": c["name"].strip(), "root": root, "bass": bass, "pcs": pcs})
    return out


def chord_at(chords, t):
    return next((c for c in chords if c["start"] <= t < c["end"]), None)


def tempo_at(song, beat):
    """BPM of a beat counted from bar 1. A ramp speeds up or slows down evenly from the change before it."""
    turns = {round((c["bar"] - 1) * song["meter"]): c for c in song.get("changes") or ()}
    now, at = song["tempo"], 0
    for k in sorted(turns):
        if k <= max(beat, 0):
            now, at = turns[k]["tempo"], k
        elif turns[k].get("ramp") and beat >= 0:
            return now + (turns[k]["tempo"] - now) * (beat + 0.5 - at) / (k - at)
        else:
            break
    return now


def position(grid, t):
    """Beats from bar 1 to a time, and the time of such a position, by carrying the outer beats' tempo on."""
    beats, k = np.asarray(grid["beats"], dtype=float), np.arange(len(grid["beats"])) - grid["bar"]
    if t < beats[0]:
        return float(k[0] + (t - beats[0]) / (beats[1] - beats[0]))
    if t > beats[-1]:
        return float(k[-1] + (t - beats[-1]) / (beats[-1] - beats[-2]))
    return float(np.interp(t, beats, k))


def grid(song, backing, duration):
    """{"tempo", "beats", "bar"}: beat times, and the index of the beat bar 1 starts on. None without a grid."""
    if song["source"] == "tempo":
        beat = 60 / tempo_at(song, -1)
        before = int(song["first"] / beat + 1e-9)
        beats = [song["first"] - beat * k for k in range(before, 0, -1)] + [song["first"]]
        k = 0
        while beats[-1] < duration + beat or k < 1:
            beat = 60 / tempo_at(song, k)
            beats.append(beats[-1] + beat)
            k += 1
        return {"tempo": song["tempo"], "beats": [round(float(b), 6) for b in beats], "bar": before}
    if song["source"] == "backing" and backing:
        return {**backing, "bar": song["downbeat"] % song["meter"]}
    return None


FOUND = ("", "m", "7", "maj7", "m7")                # the qualities detection tells apart
SEVENTH = 0.25                                      # how much clearer a seventh must be than its plain triad


def key_hint(chords):
    """The major or minor key the chords point to: how much of them fits, and where they start and rest."""
    if not chords:
        return None
    total = sum(c["end"] - c["start"] for c in chords)
    best = None
    for tonic in range(12):
        for scale, steps, third in (("major", (0, 2, 4, 5, 7, 9, 11), 4), ("minor", (0, 2, 3, 5, 7, 8, 10), 3)):
            pcs = {(tonic + s) % 12 for s in steps}
            home = [c["root"] == tonic and (tonic + third) % 12 in c["pcs"] for c in chords]
            fit = sum((c["end"] - c["start"]) * sum(pc in pcs for pc in c["pcs"]) / len(c["pcs"]) for c in chords) / total
            rest = sum(c["end"] - c["start"] for c, h in zip(chords, home) if h) / total
            score = 3 * fit + 0.5 * rest + 0.3 * home[0] + 0.15 * home[-1]
            if best is None or score > best[0] + 1e-9:
                best = (score, {"name": f"{NAMES[tonic]} {scale}", "tonic": tonic, "scale": scale})
    return best[1]


def detect(audio, sr, beats, duration):
    """Major, minor and seventh chords of a backing track, changing only on beats (or every half second without them)."""
    marks = np.asarray(beats if beats is not None and len(beats) > 1 else np.arange(0, duration + 0.5, 0.5), dtype=float)
    marks = marks[(marks >= 0) & (marks < min(duration, len(audio) / sr))]
    marks = np.unique(np.r_[0.0, marks, min(duration, len(audio) / sr)])
    if len(marks) < 2:
        return []
    hop = 512
    tuning = librosa.estimate_tuning(y=audio, sr=sr)
    harmonic = librosa.effects.harmonic(audio, margin=2)
    chroma = librosa.feature.chroma_cqt(y=harmonic, sr=sr, hop_length=hop, tuning=tuning, norm=None)
    low = librosa.feature.chroma_cqt(y=harmonic, sr=sr, hop_length=hop, tuning=tuning, norm=None, fmin=librosa.note_to_hz("C1"), n_octaves=3)
    frames = np.clip(librosa.time_to_frames(marks, sr=sr, hop_length=hop), 0, chroma.shape[1])
    parts = [(a, max(a + 1, b)) for a, b in zip(frames, frames[1:])]
    unit = lambda x: x / (np.linalg.norm(x, axis=0, keepdims=True) + 1e-9)            # noqa: E731
    seg = np.stack([chroma[:, a:b].mean(1) for a, b in parts], 1)
    bass = np.stack([low[:, a:b].mean(1) for a, b in parts], 1)
    loud = np.linalg.norm(seg, axis=0)
    states = [(root, quality) for quality in FOUND for root in range(12)]
    shapes = np.zeros((len(states), 12))
    for k, (root, quality) in enumerate(states):
        for step, weight in zip(QUALITIES[quality], (1.0, 0.9, 0.8, 0.7)):
            shapes[k, (root + step) % 12] = weight
    score = 12 * (unit(shapes.T).T @ unit(seg)) + 1.5 * np.tile(unit(bass), (len(FOUND), 1))
    score[24:] -= SEVENTH
    # The best path, where changing chord has to earn its keep.
    change, best, back = 1.6, score[:, 0], []
    for k in range(1, score.shape[1]):
        top = int(np.argmax(best))
        move = best[top] - change > best
        back.append(np.where(move, top, np.arange(len(states))))
        best = np.where(move, best[top] - change, best) + score[:, k]
    path = [int(np.argmax(best))]
    for step in reversed(back):
        path.append(int(step[path[-1]]))
    path.reverse()
    out, quiet = [], loud < 0.03 * max(float(loud.max()), 1e-9)
    for k, state in enumerate(path):
        if quiet[k]:
            continue
        name = NAMES[states[state][0]] + states[state][1]
        if out and out[-1]["name"] == name and out[-1]["end"] == marks[k]:
            out[-1]["end"] = marks[k + 1]
        else:
            out.append({"start": marks[k], "end": marks[k + 1], "name": name})
    return tidy(out, duration)
