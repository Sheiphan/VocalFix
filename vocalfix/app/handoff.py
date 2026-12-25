"""Clips handed over by another program, such as a DAW: where each came from, and the tuned file saved beside it.

Every session keeps its own from-file.json. It is left out of session files on purpose: a path means nothing on
another computer, and a session file someone sends you must not decide where VocalFix writes.
"""
import hashlib
import json
import os
import uuid
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

RECORD = "from-file.json"
LOOSE = Path(os.environ.get("VOCALFIX_TUNED_DIR") or Path.home() / "Music" / "VocalFix")      # for takes that came without a path
MATCH_S = 0.02                      # a result this close to the original's length is made exactly as long


def _sum(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _write(folder, record):
    temp = folder / f".{RECORD}-{uuid.uuid4().hex}.tmp"
    temp.write_text(json.dumps(record), encoding="utf-8")
    temp.replace(folder / RECORD)


def read(folder):
    """{"file", "sum", "sent"} for a session whose clip came from a file on this computer, else None."""
    try:
        return json.loads((folder / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def remember(folder, path):
    path = Path(path).expanduser().resolve()
    _write(folder, {"file": str(path), "sum": _sum(path), "sent": None})


def session_of(app_dir, path):
    """The latest session made from this file, or that made this file. None if the audio has changed since."""
    path = Path(path).expanduser().resolve()
    found, now = [], None
    for place in app_dir.glob(f"*/{RECORD}"):
        record = read(place.parent) or {}
        for made in (record, record.get("sent") or {}):
            if made.get("file") == str(path):
                now = now or _sum(path)
                if made["sum"] == now:
                    found.append((place.stat().st_mtime, place.parent.name))
    return max(found)[1] if found else None


def _shape(path):
    """Sample rate, length and channels of the original, or None if it is gone or can't be read."""
    try:
        info = sf.info(path)
        return info.samplerate, info.frames, info.channels
    except (sf.LibsndfileError, OSError):
        return None


def _as_original(y, sr, shape):
    """The result with the original's sample rate, channels and, if it is as long, its exact length."""
    if shape is None:
        return y, sr
    rate, frames, channels = shape
    if rate != sr:
        y = librosa.resample(y, orig_sr=sr, target_sr=rate, axis=0)
    if abs(len(y) - frames) <= MATCH_S * rate:
        y = y[:frames]
        y = np.pad(y, [(0, frames - len(y))] + [(0, 0)] * (y.ndim - 1))
    if channels == 2 and y.ndim == 1:
        y = np.repeat(y[:, None], 2, 1)
    return y, rate


def _is_wide(path):
    """Whether a stereo file really differs between its sides, rather than holding one voice twice."""
    try:
        y = sf.read(path, dtype="float32", always_2d=True)[0]
    except (sf.LibsndfileError, OSError):
        return False
    return y.shape[1] == 2 and float(np.std(y[:, 0] - y[:, 1])) > 0.03 * float(np.std(y))


def _free(path):
    out, k = path, 2
    while out.exists():
        out, k = path.with_name(f"{path.stem} {k}{path.suffix}"), k + 1
    return out


def send(folder, y, sr, take, name, loose=False):
    """Save the result beside the original. The first time makes a new file. After that the same file is updated, so
    a DAW only has to reload it, unless someone has changed it since: then it is left alone and a new one is made.
    take is the session's own copy of the recording. A take dropped into the window has no known place: with loose, its
    result goes to the VocalFix folder in Music."""
    record = read(folder) or {"file": None, "sum": None, "sent": None}
    if record["file"]:
        original = Path(record["file"])
        if not original.parent.is_dir():
            raise ValueError(f"The folder this clip came from is gone: {original.parent}. Use Export.")
    elif loose:
        original = LOOSE / Path(name).name
        try:
            LOOSE.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ValueError(f"Could not make the folder {LOOSE}: {error.strerror}") from error
    else:
        raise ValueError("This take wasn't opened from a file on this computer, so there is nowhere to send it back to. Use Export.")
    sent = record.get("sent")
    ours = bool(sent) and Path(sent["file"]).is_file() and _sum(sent["file"]) == sent["sum"]
    out = Path(sent["file"]) if ours else _free(original.with_name(f"{original.stem} tuned.wav"))
    mono = y.ndim == 1
    y, rate = _as_original(y, sr, _shape(take))
    temp = out.with_name(f".{out.stem}-{uuid.uuid4().hex}.wav")
    try:
        sf.write(temp, y, rate, subtype="PCM_24")
        os.replace(temp, out)
    except (OSError, sf.LibsndfileError) as error:
        raise ValueError(f"Could not save to {out.parent}: {error}") from error
    finally:
        temp.unlink(missing_ok=True)
    _write(folder, {**record, "sent": {"file": str(out), "sum": _sum(out)}})
    return {"saved_to": str(out), "updated": ours, "made_mono": y.ndim == 2 and mono and _is_wide(take)}
