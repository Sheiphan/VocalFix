"""A written melody (MIDI or CSV) as pitch targets for the sung notes."""
import csv
import io
import re
import struct

import numpy as np

NOTE = re.compile(r"([A-Ga-g])([#♯b♭]?)(-?\d)")
LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def read(data, name):
    """[(start, end, MIDI note)] from a file's bytes, in seconds."""
    found = midi_notes(data) if data[:4] == b"MThd" else csv_notes(data.decode("utf-8-sig"))
    if not found:
        raise ValueError(f"{name} has no notes in it.")
    return found


def pitch_number(text):
    """A4, Bb3 or 69."""
    m = NOTE.fullmatch(text.strip())
    if m:
        return 12 * (int(m[3]) + 1) + LETTERS[m[1].upper()] + {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[m[2]]
    return float(text)


def csv_notes(text):
    """Rows of start, end, note. A heading row is skipped."""
    out = []
    for k, row in enumerate(csv.reader(io.StringIO(text))):
        if not row or not "".join(row).strip():
            continue
        try:
            start, end, note = float(row[0]), float(row[1]), pitch_number(row[2])
        except (ValueError, IndexError):
            if k == 0:
                continue
            raise ValueError(f"Line {k + 1} of the melody needs start, end and note, such as 1.25, 1.80, G#3.") from None
        if not 0 <= start < end or not 0 <= note <= 127:
            raise ValueError(f"Line {k + 1} of the melody has a time or note that can't be right.")
        out.append((start, end, note))
    return sorted(out)


def midi_notes(data):
    """The notes of a MIDI file, in seconds from its start. Where notes overlap, the top one is the melody."""
    try:
        size, _, tracks, ppq = struct.unpack(">IHHH", data[4:14])
        if ppq & 0x8000 or not ppq:
            raise ValueError("That MIDI file is timed in seconds. Export it with beats instead.")
        tempos, notes, pos = {0: 500000}, [], 8 + size
        for _ in range(tracks):
            if data[pos:pos + 4] != b"MTrk":
                break
            end, held = pos + 8 + int.from_bytes(data[pos + 4:pos + 8], "big"), {}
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
                if status in (0xF0, 0xF7, 0xFF):
                    kind = data[pos] if status == 0xFF else None
                    pos += status == 0xFF
                    length = number()
                    if kind == 0x51 and length == 3:
                        tempos[now] = int.from_bytes(data[pos:pos + 3], "big")
                    pos += length
                    continue
                kind, channel = status & 0xF0, status & 0x0F
                a = data[pos]
                b = 0 if kind in (0xC0, 0xD0) else data[pos + 1]
                pos += 1 if kind in (0xC0, 0xD0) else 2
                if kind == 0x90 and b and channel != 9:
                    held.setdefault((channel, a), []).append(now)
                elif kind in (0x80, 0x90) and held.get((channel, a)):
                    notes.append((held[(channel, a)].pop(0), now, a))
            pos = end
    except (IndexError, struct.error):
        raise ValueError("That MIDI file is damaged.") from None
    marks = sorted(tempos.items())
    ticks, seconds = [marks[0][0]], [0.0]
    for (t0, tempo), (t1, _) in zip(marks, marks[1:]):
        seconds.append(seconds[-1] + (t1 - t0) / ppq * tempo / 1e6)
        ticks.append(t1)

    def at(tick):
        k = int(np.searchsorted(ticks, tick, side="right")) - 1
        return seconds[k] + (tick - ticks[k]) / ppq * marks[k][1] / 1e6
    out = []
    for start, end, note in sorted((at(a), at(b), n) for a, b, n in notes if b > a):
        if out and start < out[-1][1] - 1e-6:
            if note <= out[-1][2]:                      # an inner voice
                continue
            out[-1] = (out[-1][0], start, out[-1][2])
            if out[-1][1] - out[-1][0] < 0.02:
                out.pop()
        out.append((start, end, note))
    return out


def match(sung, melody):
    """Which melody note each sung note is, in order: [index or None]. sung and melody are (start, end, semitones).
    Several sung notes may share one melody note (a slide or a wobble split them), and melody notes may be skipped."""
    usable = [k for k, n in enumerate(sung) if np.isfinite(n[2])]
    out = [None] * len(sung)
    if not usable or not melody:
        return out, 0
    octave = 12 * round(float(np.median([sung[k][2] for k in usable]) - np.median([m[2] for m in melody])) / 12)
    m = len(melody)

    def cost(k, j):
        (a, b, p), (c, d, q) = sung[k], melody[j]
        return min(abs(p - q - octave), 6) + 4 * min(max(0.0, c - b, a - d) + 0.3 * abs(a - c), 2)
    total, back = np.array([cost(usable[0], j) for j in range(m)]), []
    for k in usable[1:]:
        best = np.empty(m, int)
        for j in range(m):                              # stay on the same note, or go on to any later one
            before = total[:j + 1] + 0.4 * np.maximum(0, j - np.arange(j + 1) - 1)
            best[j] = int(np.argmin(before))
        total = np.array([total[best[j]] + 0.4 * max(0, j - best[j] - 1) for j in range(m)]) + [cost(k, j) for j in range(m)]
        back.append(best)
    j = int(np.argmin(total))
    for k, best in zip(usable[:0:-1], back[::-1]):
        out[k], j = j, int(best[j])
    out[usable[0]] = j
    return out, octave
