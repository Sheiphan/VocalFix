"""Notes (GAME boundaries) + per-note decomposition of the pitch line.

Each note's pitch (cents) is split into:
  centre   median of the note body (transition trimmed off)
  drift    slow movement (moving average ~0.3 s)
  vibrato  3-9 Hz periodic part, accepted only if periodic enough and wide enough
  jitter   fast leftover wobble
"""
from dataclasses import asdict, dataclass, field

import librosa
import numpy as np

from vocalfix import core


@dataclass
class Note:
    start: float
    end: float
    midi_game: float                 # GAME's own estimate
    centre: float = np.nan           # cents (MIDI*100)
    drift_c: float = 0.0             # last third minus first third (smoothed)
    stability_sd: float = 0.0        # SD after removing vibrato (0.25 s moving average)
    vibrato_hz: float = 0.0
    vibrato_extent_c: float = 0.0    # half peak-to-peak
    vibrato_periodicity: float = 0.0
    has_vibrato: bool = False
    jitter_c: float = 0.0
    voiced_fraction: float = 0.0
    uncertain_fraction: float = 0.0
    target: float = np.nan           # cents of the note it should be (set by key/flags)
    landing_s: float = np.nan        # time to get within tolerance of target
    flags: list = field(default_factory=list)
    uid: int | None = None           # persistent id; None means its position in the detected list
    octave: int = 0                  # the singer's octave correction of the detected pitch
    glide: float | None = None       # ms into this note from the one before; 0 = hard separation, None = automatic
    onset: float | None = None       # where the note is felt to start, set by hand; None finds it
    edited: bool = False             # boundaries or octave changed by hand

    @property
    def duration(self):
        return self.end - self.start

    def to_dict(self):
        d = asdict(self)
        return {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in d.items()}


def _movavg(x, n):
    n = max(1, int(n))
    if n == 1 or len(x) < n:
        return np.full_like(x, np.mean(x)) if len(x) else x
    k = np.ones(n) / n
    pad = n // 2
    xp = np.pad(x, (pad, n - 1 - pad), mode="edge")
    return np.convolve(xp, k, mode="valid")


def _fill_gaps(c, max_gap):
    """Interpolate nan gaps shorter than max_gap frames."""
    c = c.copy()
    nan = ~np.isfinite(c)
    if nan.all() or not nan.any():
        return c
    idx = np.arange(len(c))
    filled = np.interp(idx, idx[~nan], c[~nan])
    # only fill short gaps
    run_start = None
    for i in range(len(c) + 1):
        is_nan = i < len(c) and nan[i]
        if is_nan and run_start is None:
            run_start = i
        elif not is_nan and run_start is not None:
            if i - run_start <= max_gap and run_start > 0 and i < len(c):
                c[run_start:i] = filled[run_start:i]
            run_start = None
    return c


def _dwell_centre(body, width=40.0):
    """Pitch the note dwells on most: median of the 40-cent band holding the most frames.
    Unlike a plain median, it isn't dragged off by a scoop or a slide through the note."""
    s = np.sort(body)
    j = np.searchsorted(s, s + width, side="right")
    i = int(np.argmax(j - np.arange(len(s))))
    return float(np.median(s[i:j[i]]))


def decompose(note, track, cfg):
    dc, nc = cfg["decompose"], cfg["notes"]
    fs = 1 / core.FRAME_S
    i0, i1 = int(round(note.start * fs)), int(round(note.end * fs))
    cents = core.hz_to_cents(track.f0[i0:i1])
    if len(cents) == 0:
        return note
    note.voiced_fraction = float(np.mean(np.isfinite(cents)))
    note.uncertain_fraction = float(np.mean(track.uncertain[i0:i1]))
    cents = _fill_gaps(cents, max_gap=5)
    # trim the transitions; short notes keep their middle 60%
    t0, t1 = int(nc["trim_start_s"] * fs), int(nc["trim_end_s"] * fs)
    if len(cents) - t0 - t1 < 8:
        t0, t1 = int(len(cents) * 0.2), int(len(cents) * 0.2)
    body = cents[t0:len(cents) - t1]
    body = body[np.isfinite(body)]
    if len(body) < 4:
        return note
    x = np.arange(len(body))
    lin = np.polyval(np.polyfit(x, body, 1), x) if len(body) >= 3 else np.full(len(body), body.mean())
    # 1) vibrato rate from the autocorrelation peak (3-9 Hz) of the de-trended body
    lo, hi = int(fs / dc["vibrato_max_hz"]), int(np.ceil(fs / dc["vibrato_min_hz"]))
    period = None
    if len(body) > hi + 2:
        d0 = body - lin
        d0 = d0 - d0.mean()
        ac = np.correlate(d0, d0, mode="full")[len(d0) - 1:]
        if ac[0] > 0:
            ac = ac / ac[0]
            lag = lo + int(np.argmax(ac[lo:hi + 1]))
            note.vibrato_periodicity = float(ac[lag])
            note.vibrato_hz = float(fs / lag)
            if note.vibrato_periodicity >= dc["vibrato_min_periodicity"]:
                period = lag
    # 2) slow line: a moving average one vibrato period long cancels the vibrato exactly
    win = period if period else dc["drift_window_s"] * fs
    drift = _movavg(body, win)
    note.centre = _dwell_centre(drift)       # dwell on the slow line, not on vibrato peaks
    third = max(1, len(body) // 3)
    note.drift_c = float(np.mean(drift[-third:]) - np.mean(drift[:third])) if len(body) >= 9 else 0.0
    stab = _movavg(body, max(win, dc["stability_window_s"] * fs))
    trend = np.polyval(np.polyfit(np.arange(len(stab)), stab, 1), np.arange(len(stab)))
    note.stability_sd = float(np.std(stab - trend))   # a straight glide is drift, not shakiness
    det = body - drift
    edge = int(win // 2)                     # moving-average edges are unreliable
    core_det = det[edge:len(det) - edge] if len(det) > 2 * edge + 4 else det
    note.vibrato_extent_c = float(np.sqrt(2) * np.std(core_det))
    note.has_vibrato = (note.vibrato_periodicity >= dc["vibrato_min_periodicity"]
                        and note.vibrato_extent_c >= dc["vibrato_min_extent_c"])
    smooth = _movavg(det, dc["jitter_window_s"] * fs)
    note.jitter_c = float(np.std(det - smooth))
    return note


def _game_notes_cached(y, sr, language):
    """GAME samples randomly (D3PM), so cache its result per audio: the same take always gets the same notes."""
    import hashlib
    import json
    key = hashlib.sha1(np.asarray(y, dtype=np.float32).tobytes() + f"{sr}{language}".encode()).hexdigest()
    path = core.CACHE_DIR / "game" / f"{key}.json"
    if path.exists():
        return [tuple(n) for n in json.loads(path.read_text())]
    notes = core.game().extract(y, language=language)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(notes))
    return notes


def extract(audio, sr, track, cfg=None, language="en"):
    cfg = cfg or core.load_config()
    g = core.game()
    y = audio if sr == g.sr else librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=g.sr)
    notes = [Note(s, e, m) for s, e, m in _game_notes_cached(y, g.sr, language) if e - s >= cfg["notes"]["min_note_s"]]
    return [decompose(n, track, cfg) for n in notes]
