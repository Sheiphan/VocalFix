"""How close a vocal is to a reference, and whether an edit left marks. Used by the command line's inspect and check.

These numbers find problems; they can't say whether a vocal sounds good.
"""
import librosa
import numpy as np
import pyloudnorm
from scipy.signal import resample_poly

from vocalfix import core
from vocalfix.analysis import notes as notesmod
from vocalfix.analysis import pitch as pitchmod
from vocalfix.cover import align

SR = 44100
OFF_CENTS = 30                      # a note further than this from its target is counted as off


def _fold(cents):
    return (np.asarray(cents, dtype=float) + 600) % 1200 - 600


def lag(track, ref_track):
    """Seconds the take starts after the reference, from where each of them sings."""
    return align._xcorr_lag(np.isfinite(track.cents).astype(float), np.isfinite(ref_track.cents).astype(float)) * core.FRAME_S


# ---------------------------------------------------------------- timing
def _rises(audio, hop=110):
    y = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=SR, target_sr=22050)
    mel = librosa.feature.melspectrogram(y=y, sr=22050, n_fft=512, hop_length=hop, n_mels=32, fmin=150, fmax=9000)
    return np.maximum(np.diff(np.log(mel + 1e-5 * mel.max() + 1e-12), axis=1), 0)


def timing(audio, reference, offset=0.0, reach=0.18, half=0.3, every=0.1, least=0.45):
    """How far each moment sits from the same moment of the reference, by comparing where sounds begin. This does not
    use the alignment that moves the notes, so it can judge it. offset: seconds the take runs behind on purpose."""
    step = 110 / 22050
    mine, theirs = _rises(audio), _rises(reference)
    w, m, by = round(half / step), round(reach / step), round(offset / step)
    gaps, places = [], 0
    for c in range(w, theirs.shape[1] - w, round(every / step)):
        there = theirs[:, c - w:c + w]
        energy = np.sqrt((there ** 2).sum())
        if energy < 1e-6 or c - w + by - m < 0 or c + w + by + m > mine.shape[1]:
            continue
        places += 1
        likeness = []
        for k in range(-m, m + 1):
            here = mine[:, c - w + by + k:c + w + by + k]
            likeness.append((there * here).sum() / (energy * np.sqrt((here ** 2).sum()) + 1e-9))
        best = int(np.argmax(likeness))
        if likeness[best] > least:
            gaps.append((best - m) * step * 1000)
    if len(gaps) < 3:
        return {"mean_ms": None, "p90_ms": None, "places": len(gaps), "of": places}
    size = np.abs(gaps)
    return {"mean_ms": round(float(size.mean()), 1), "p90_ms": round(float(np.percentile(size, 90)), 1),
            "usual_ms": round(float(np.median(gaps)), 1), "places": len(gaps), "of": places}


# ---------------------------------------------------------------- pitch
def pitch(audio, track, reference, ref_track, ref_notes, offset=0.0):
    """How far each of the reference's notes is from what the take sings on the same syllable, in cents."""
    path = align.syllables(reference, audio, -offset / core.FRAME_S, len(ref_track.f0), SR)
    mine, off = track.cents, []
    for n in ref_notes:
        a, b = int(n.start * 100) + 3, int(n.end * 100) - 2
        if n.end - n.start < 0.1 or not np.isfinite(n.centre) or b <= a:
            continue
        here = mine[np.clip(np.round(path[a:b]).astype(int), 0, len(mine) - 1)]
        there = ref_track.cents[a:b]
        if np.isfinite(here).sum() > 3 and np.isfinite(there).any():
            apart = _fold(here - there)                 # moment by moment, so a slide is compared with the same slide
            off.append((n.start, float(np.nanmedian(apart))))
    if not off:
        return {"notes": 0, "mean_cents": None, "off": 0, "worst": []}
    size = np.abs([d for _, d in off])
    worst = sorted((o for o in off if abs(o[1]) > OFF_CENTS), key=lambda o: -abs(o[1]))[:8]
    return {"notes": len(off), "mean_cents": round(float(size.mean()), 1), "off": int((size > OFF_CENTS).sum()),
            "worst": [{"at": round(t, 2), "cents": round(d)} for t, d in worst]}


def key_pitch(notes):
    """How far each sung note is from the nearest note of the key."""
    size = np.abs([n.centre - n.target for n in notes if np.isfinite(n.centre) and np.isfinite(n.target) and n.end - n.start >= 0.1])
    if not len(size):
        return {"notes": 0, "mean_cents": None, "off": 0}
    return {"notes": len(size), "mean_cents": round(float(size.mean()), 1), "off": int((size > OFF_CENTS).sum())}


def same_song(track, ref_track, mapping):
    """Share of the singing where both sing about the same note (any octave), once lined up. Unrelated vocals in the
    same key also meet by chance, so this only catches clearly wrong references."""
    theirs = align.warp(ref_track.cents, mapping)
    n = min(len(theirs), len(track.cents))
    both = np.isfinite(theirs[:n]) & np.isfinite(track.cents[:n])
    if both.sum() < 50:
        return 0.0
    return round(float((np.abs(_fold(track.cents[:n][both] - theirs[:n][both])) < 150).mean()), 2)


# ---------------------------------------------------------------- marks an edit can leave
def clicks(audio):
    """Times of sample jumps far sharper than the sound around them. Consonants count too, so compare with the take."""
    jump, step = np.abs(np.diff(audio, 2)), 220
    peak = np.array([jump[i:i + step].max() for i in range(0, len(jump), step)])
    near = np.array([np.percentile(jump[max(0, i - 441):i + 441], 90) for i in range(0, len(jump), step)])
    return [round(i * step / SR, 2) for i in np.flatnonzero((peak > 12 * near) & (peak > 0.02))]


def new_clicks(before, after, moved=0.2):
    """Clicks in after with no counterpart nearby in before."""
    was, now = clicks(before), clicks(after)
    pairs = sorted((abs(a - b), i, j) for i, a in enumerate(was) for j, b in enumerate(now) if abs(a - b) <= moved)
    used, found = set(), set()
    for _, i, j in pairs:                               # the closest pairs belong together
        if i not in used and j not in found:
            used.add(i)
            found.add(j)
    return [t for j, t in enumerate(now) if j not in found]


def holes(audio):
    """Times where sound drops to nothing for 1.5 to 30 ms and comes back."""
    quiet = np.abs(audio) < 2e-4
    edges = np.flatnonzero(np.diff(np.r_[0, quiet.astype(int), 0]))
    level = lambda x: np.sqrt(np.mean(x ** 2)) if len(x) else 0.0       # noqa: E731
    return [round(a / SR, 3) for a, b in zip(edges[::2], edges[1::2])
            if 66 < b - a < 1300 and level(audio[max(0, a - 600):a]) > 0.004 and level(audio[b:b + 600]) > 0.004]


def clearness(audio, f0):
    """Median dB of the voice's harmonics over what lies between them, on steady notes. A clear drop means the voice
    got rougher or more artificial."""
    spec = np.abs(librosa.stft(np.asarray(audio, dtype=np.float32), n_fft=4096, win_length=1764, hop_length=441)) ** 2
    width, out = SR / 4096, []
    for k in range(2, min(spec.shape[1], len(f0) - 2)):
        near = f0[k - 2:k + 3]
        if (near <= 0).any() or np.ptp(1200 * np.log2(near / near[2])) > 60:
            continue
        on = sum(spec[int(round(j * f0[k] / width)), k] for j in range(1, 13))
        between = sum(spec[int(round((j + .5) * f0[k] / width)), k] for j in range(1, 13))
        out.append(10 * np.log10(on / (between + 1e-12) + 1e-12))
    return round(float(np.median(out)), 1) if out else None


# ---------------------------------------------------------------- level
def loudness(audio):
    """Integrated loudness (LUFS), or None for silence or less than half a second."""
    if len(audio) < SR // 2:
        return None
    value = pyloudnorm.Meter(SR).integrated_loudness(np.asarray(audio, dtype=np.float64))
    return round(float(value), 1) if np.isfinite(value) else None


def true_peak(audio):
    """Peak between the samples too (dBTP)."""
    return round(20 * float(np.log10(max(np.abs(resample_poly(audio, 4, 1, axis=0)).max(), 1e-9))), 1)


def noise_floor(audio):
    """Level of the quietest tenth (dBFS). Files with pauses cut to digital silence read very low."""
    rms = librosa.feature.rms(y=np.asarray(audio, dtype=np.float32), frame_length=2048, hop_length=1024)[0]
    return round(20 * float(np.log10(max(np.percentile(rms, 10), 1e-6))), 1)


# ---------------------------------------------------------------- everything about one file
class Heard:
    """A vocal with its pitch track, and its notes when asked for."""
    def __init__(self, audio, cfg=None):
        self.cfg = cfg or core.load_config()
        self.audio, self._notes = np.asarray(audio, dtype=np.float32), None
        self.track = pitchmod.track(self.audio, SR, self.cfg)

    @property
    def notes(self):
        if self._notes is None:
            self._notes = notesmod.extract(self.audio, SR, self.track, self.cfg)
        return self._notes


def compare(before, after, reference=None, offset=None):
    """What an edit changed. before, after and reference are Heard. offset: seconds both run behind the reference on
    purpose (None works it out from before, treating small differences as lateness rather than intent)."""
    out = {"same_length": len(before.audio) == len(after.audio),
           "new_clicks": new_clicks(before.audio, after.audio), "holes": holes(after.audio),
           "clearness_db": [clearness(x.audio, x.track.f0) for x in (before, after)],
           "loudness_lufs": [loudness(x.audio) for x in (before, after)],
           "true_peak_db": [true_peak(x.audio) for x in (before, after)]}
    if reference is not None:
        if offset is None:
            offset = shared_offset(lag(before.track, reference.track))
        out["offset_s"] = offset
        out["timing"] = [timing(x.audio, reference.audio, offset) for x in (before, after)]
        out["pitch"] = [pitch(x.audio, x.track, reference.audio, reference.track, reference.notes, offset) for x in (before, after)]
    out["warnings"] = _warnings(out)
    return out


def shared_offset(seconds, near=0.15):
    """Files that start within 150 ms of each other are taken to share a timeline: the difference is lateness to fix."""
    return 0.0 if abs(seconds) < near else round(float(seconds), 3)


def _warnings(r):
    out = []
    if not r["same_length"]:
        out.append("The length changed, so it may no longer line up with the song.")
    if r["new_clicks"]:
        out.append(f"Possible clicks at {', '.join(f'{t:.2f}' for t in r['new_clicks'][:8])} s. Listen there.")
    if r["holes"]:
        out.append(f"Tiny silent gaps at {', '.join(f'{t:.2f}' for t in r['holes'][:8])} s.")
    a, b = r["clearness_db"]
    if a is not None and b is not None and b < a - 2:
        out.append(f"The voice got rougher ({a} to {b} dB; this only means something for a solo vocal). Try a lower pitch strength or the other renderer.")
    if r["true_peak_db"][1] > -0.1:
        out.append("It peaks at full scale and may clip.")
    if "pitch" in r and None not in (p := [x["mean_cents"] for x in r["pitch"]]) and p[1] > p[0]:
        out.append("The notes are further from the reference than before.")
    if "timing" in r and None not in (t := [x["mean_ms"] for x in r["timing"]]) and t[1] > t[0] + 2:
        out.append("The timing is further from the reference than before.")
    return out
