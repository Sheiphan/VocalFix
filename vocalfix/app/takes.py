"""The takes stage: several takes of one part, versions of each to compare, and the one the singer keeps.

A take and every version of it is a session of its own, marked as a draft in its session.json, so every tool that works
on a session works on a draft. Drafts stay off the session list until the singer keeps one. The app and the command
line share a stage through its files, so versions an agent makes show up in an open window.

server.py imports this module at its end, which adds the routes below. Import that one and use server.takes.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from vocalfix import core, measure
from vocalfix.app import handoff, server
from vocalfix.cover import align, separate, transfer

STAGE_ID = re.compile(r"[0-9a-f]{12}")
STATE_FILES = ("accepted", "protected", "assignment", "key", "song", "settings", "arrange")
OWN = re.compile(r"(preview|render|track|chain)-.*|preview\.json|exports|cli-history|from-file\.json")     # not copied to a new version
MAX_TAKES = 16
PREVIEW_LOCK = threading.Lock()             # one preview at a time in this process
JOBS = {}                                   # stage id -> {"process", "log"}: tuning started from the window


# ---------------------------------------------------------------- the stage and what is on it
def folder_of(stage):
    if not STAGE_ID.fullmatch(str(stage)):
        raise HTTPException(404, "That stage is no longer on this device.")
    return server.APP_DIR / "stages" / stage


def read(stage):
    try:
        return json.loads((folder_of(stage) / "stage.json").read_text())
    except (OSError, ValueError) as error:
        raise HTTPException(404, "That stage is no longer on this device.") from error


def _write(stage, info):
    server._save_json(folder_of(stage) / "stage.json", info)


def draft_info(info):
    """What marks a session as belonging to a stage, or None."""
    mark = info.get("stage")
    return mark if isinstance(mark, dict) and STAGE_ID.fullmatch(str(mark.get("id"))) else None


def hidden(info):
    """Drafts nobody has kept are not listed as sessions."""
    return isinstance(info.get("stage"), dict) and not info["stage"].get("kept")


def members(stage):
    """[(sid, session info)] of everything on the stage, oldest first."""
    found = []
    for path in server.APP_DIR.glob("*/session.json"):
        try:
            info = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        mark = draft_info(info)
        if mark and mark["id"] == stage:
            found.append((path.parent.name, info))
    return sorted(found, key=lambda m: m[1]["stage"]["made"])


def member(stage, sid):
    folder, info = server._saved(sid)
    mark = draft_info(info)
    if not mark or mark["id"] != stage:
        raise HTTPException(404, "That version is not on this stage.")
    return folder, info


def stages():
    out = []
    for path in (server.APP_DIR / "stages").glob("*/stage.json"):
        try:
            info = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        out.append({k: info.get(k) for k in ("id", "title", "made", "kept")})
    return sorted(out, key=lambda s: -s["made"])


def create(title=None):
    stage = uuid.uuid4().hex[:12]
    folder_of(stage).mkdir(parents=True)
    _write(stage, {"id": stage, "title": (title or "").strip()[:120] or time.strftime("Takes, %d %B %H:%M"), "made": time.time(),
                   "reference_name": None, "reference_path": None, "backing_name": None, "backing_path": None, "kept": None})
    return stage


def _audio_name(kind, name):
    path = kind + Path(name).suffix.lower()
    if not server.PACKAGED.fullmatch(path):
        raise HTTPException(400, f"{Path(name).name} is not audio VocalFix can read. Use WAV, MP3, FLAC, AIFF or M4A.")
    return path


def set_song(stage, reference=None, backing=None, separate_reference=False):
    """The reference and backing every take on the stage shares, as (name, bytes)."""
    info, folder = read(stage), folder_of(stage)
    if reference:
        path = _audio_name("input-reference", reference[0])
        (folder / path).write_bytes(reference[1])
        if separate_reference:
            separate.extract_vocals(folder / path, folder / "reference-vocals.wav")
            path = "reference-vocals.wav"
        info.update(reference_name=Path(reference[0]).name, reference_path=path)
    if backing:
        path = "backing" + Path(backing[0]).suffix.lower()
        if not server.BACKING_NAME.fullmatch(path):
            raise HTTPException(400, "Use a WAV, MP3, FLAC, AIFF, M4A, OGG or AAC backing track.")
        (folder / path).write_bytes(backing[1])
        info.update(backing_name=Path(backing[0]).name, backing_path=path)
    _write(stage, info)


def _fresh():
    sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    return sid, server.APP_DIR / sid


def add_take(stage, name, data, origin=None):
    """Put a take on the stage, lined up with the first one so switching between them stays in place."""
    info, here = read(stage), members(stage)
    originals = [(sid, i) for sid, i in here if i["stage"]["original"]]
    if len(originals) >= MAX_TAKES:
        raise HTTPException(400, f"A stage holds up to {MAX_TAKES} takes.")
    path, (sid, folder) = _audio_name("input-take", name), _fresh()
    folder.mkdir(parents=True)
    note = None
    try:
        (folder / path).write_bytes(data)
        try:
            audio = core.load_audio(folder / path, server.SR)
        except Exception as error:  # noqa: BLE001
            raise HTTPException(400, f"{Path(name).name} is not audio VocalFix can read.") from error
        if originals:
            first = core.load_audio(server.APP_DIR / originals[0][0] / originals[0][1]["take_path"], server.SR)
            lag = server.trackmod.find_lag(audio, first, server.SR)
            if lag is None:
                note = "Could not be lined up with the first take, so it starts where its file starts."
            elif abs(lag) >= 0.15:                      # closer than that is the singer's timing, not the file's
                audio = server.trackmod.shift_start(audio, server.SR, lag)
                (folder / path).unlink()
                path, origin = "input-take.wav", None   # no longer the same length as the file it came from
                sf.write(folder / path, audio, server.SR, subtype="PCM_24")
                note = f"Moved {abs(lag):.2f} s {'earlier' if lag > 0 else 'later'} to line up with the first take."
        for field in ("reference_path", "backing_path"):
            if info[field]:
                shutil.copyfile(folder_of(stage) / info[field], folder / info[field])
        number = 1 + max((i["stage"]["take"] for _, i in originals), default=0)
        server._save_json(folder / "session.json", {
            "take_name": Path(name).name, "take_path": path, "source": "vocal", "duration": round(len(audio) / server.SR, 2),
            **{k: info[k] for k in ("reference_name", "reference_path", "backing_name", "backing_path")}, "backing_beats": None,
            "stage": {"id": stage, "take": number, "label": "As sung", "note": note, "original": True, "kept": False, "made": time.time(),
                      "file": str(Path(origin).expanduser().resolve()) if origin else None}})
        server._load(sid)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        server.SESSIONS.pop(sid, None)
        raise
    return sid


def _label(stage, take, wanted):
    """Two versions of a take never share a name: the second one becomes Natural 2."""
    wanted = " ".join(str(wanted).split())[:60] or "Version"
    taken = {i["stage"]["label"].lower() for _, i in members(stage) if i["stage"]["take"] == take}
    label, k = wanted, 2
    while label.lower() in taken:
        label, k = f"{wanted} {k}", k + 1
    return label


def copy_session(source, mark):
    """A hidden copy of a session, with what marks it as a draft."""
    folder, info = server._saved(source)
    sid, target = _fresh()
    try:
        shutil.copytree(folder, target, ignore=lambda _, names: [n for n in names if OWN.fullmatch(n) or n == "session.json"])
        server._save_json(target / "session.json", {**{k: v for k, v in info.items() if k not in ("project", "title")}, "stage": mark})
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return sid


def new_version(stage, source, label, note=None):
    """A copy of a take or version to change, off the stage until show() puts it there."""
    _, info = member(stage, source)
    return copy_session(source, {**info["stage"], "label": label, "note": note, "original": False, "kept": False, "made": time.time(),
                                 "id": None, "for": stage, "pid": os.getpid()})


def show(sid):
    """Put a finished version on the stage, where the singer sees it."""
    path = server.APP_DIR / sid / "session.json"
    info = json.loads(path.read_text())
    mark = info["stage"]
    stage = mark.pop("for")
    mark.pop("pid", None)
    mark.update(id=stage, label=_label(stage, mark["take"], mark["label"]), made=time.time())
    server._save_json(path, info)
    preview(sid)
    return mark["label"]


def drop(sid):
    shutil.rmtree(server.APP_DIR / sid, ignore_errors=True)
    server.SESSIONS.pop(sid, None)


def tidy(stage):
    """Clear away versions for a stage, or proposals for a session, that were being made by a program that was stopped. True when nothing is left to wait for."""
    waiting = False
    for path in server.APP_DIR.glob("*/session.json"):
        try:
            mark = json.loads(path.read_text()).get("stage") or {}
        except (OSError, ValueError):
            continue
        if mark.get("for") == stage and "pid" in mark:
            if _alive(mark["pid"], mark["made"]):
                waiting = True
            else:
                drop(path.parent.name)
    return not waiting


# ---------------------------------------------------------------- hearing and measuring a version
def signature(folder, info):
    """Changes whenever the version would sound different, whichever program changed it."""
    h = hashlib.sha1(b"2")                              # raise it when previews hold something new
    for name in STATE_FILES:
        path = folder / f"{name}.json"
        h.update(name.encode() + (path.read_bytes() if path.exists() else b"-"))
    size = (folder / info["take_path"]).stat()
    h.update(f"{info['take_path']} {size.st_size} {size.st_mtime_ns}".encode())
    return h.hexdigest()[:12]


def known_preview(folder, info):
    """The preview made earlier, if it is still what the version sounds like."""
    try:
        made = json.loads((folder / "preview.json").read_text())
    except (OSError, ValueError):
        return None
    return made if made["sig"] == signature(folder, info) and (folder / f"preview-{made['sig']}.wav").is_file() else None


def _middles(s, edits, track):
    """The pitch in the middle of every note that is heard, in cents."""
    out = []
    for n in server._heard_notes(s, edits):
        a, b = int(n["start"] * 100), int(n["end"] * 100)
        middle = track.cents[a + (b - a) // 4:b - (b - a) // 4]
        if b - a >= 10 and np.isfinite(middle).sum() > 3:
            out.append(round(float(np.nanmedian(middle)), 1))
    return out


def _off_key(middles, scale_pcs, offset):
    """Mean distance in cents from the nearest note of a key."""
    scale = np.array([pc * 100 + 1200 * o + offset for o in range(11) for pc in scale_pcs])
    return round(float(np.mean([np.abs(scale - m).min() for m in middles])), 1) if middles else None


def _measured(s, edits, out):
    changed = bool(edits)
    track = measure.Heard(out).track if changed else s.an.track
    found = {"against": "key", "key": s.an.key["name"], "pitch_cents": None, "timing_ms": None}
    line = None
    if s.orig is not None and not s.steps:
        lag = s.cover_json["lag_ms"] / 1000
        offset = measure.shared_offset(lag)
        found.update(against="reference", reference_late_s=offset, pitch_cents=measure.pitch(out, track, s.orig, s.tr_or, s.orig_notes, offset)["mean_cents"],
                     timing_ms=measure.timing(out, s.orig, offset)["mean_ms"])
        up = transfer.octave_shifts(s.an.track.cents, align.warp(s.tr_or.cents, s.sync))
        n, late = min(len(up), len(s.tr_or.cents)), round(offset / core.FRAME_S)
        line = s.tr_or.cents[:n] + up[:n]
        line = np.r_[np.full(late, np.nan), line] if late > 0 else line[-late:]
    else:
        key = s.an.key["scale_pcs"], s.an.key["offset"]         # before and after are measured against the same key
        found.update(pitch_cents=_off_key(_middles(s, edits, track), *key), was_cents=_off_key(_middles(s, [], s.an.track), *key),
                     scale_pcs=[int(pc) for pc in s.an.key["scale_pcs"]])
    found["new_clicks"] = measure.new_clicks(s.take, out) if changed else []
    return found, track.cents, line


def _thin(cents):
    """A pitch line at 50 points a second, in semitones."""
    return [None if not np.isfinite(v) else round(float(v) / 100, 2) for v in np.asarray(cents)[::2]]


def preview(sid):
    """Render a version and measure it, unless that was done since it last changed."""
    folder, info = server._saved(sid)
    if made := known_preview(folder, info):
        return made
    with PREVIEW_LOCK:
        if made := known_preview(folder, info):
            return made
        sig = signature(folder, info)
        server.SESSIONS.pop(sid, None)                  # another program may have changed it since it was loaded here
        s = server._load(sid)
        edits = server._accepted(folder)
        with server.RENDER_LOCK:
            out = server._render_full(s, edits)["out"] if edits else s.take
            numbers, cents, line = _measured(s, edits, out)
        temp = folder / f"preview-{uuid.uuid4().hex}.tmp"
        sf.write(temp, out, server.SR, subtype="PCM_24", format="WAV")
        temp.replace(folder / f"preview-{sig}.wav")
        hop = max(1, len(out) // 600)
        low, high = server._peaks(out, hop)
        made = {"sig": sig, "seconds": round(len(out) / server.SR, 3), "lufs": measure.loudness(out), "peak_db": measure.true_peak(out),
                "numbers": numbers, "min": low, "max": high, "pitch": _thin(cents), "reference": None if line is None else _thin(line)}
        if info["stage"]["original"] and s.orig is None:
            made["notes"] = [[round(n.start, 3), round(n.end, 3), round(float(n.centre), 1)] for n in s.auto_notes if np.isfinite(n.centre)]
            made["middles"] = _middles(s, [], s.an.track)
        server._save_json(folder / "preview.json", made)
        for old in folder.glob("preview-*.wav"):
            if old.name != f"preview-{sig}.wav":
                old.unlink(missing_ok=True)
    return made


# ---------------------------------------------------------------- the key all takes share
ALIKE = 3.0                                 # cents: keys this close to the best one fit as well as it does
WORSE = 5.0                                 # cents: a key this much further off is probably not the song's


def _notes(stage):
    """The notes of every take as sung, or None while one is still to be measured."""
    out = []
    for sid, info in members(stage):
        if info["stage"]["original"]:
            made = known_preview(server.APP_DIR / sid, info)
            if made is None or "notes" not in made:
                return None
            out += made["notes"]
    return out or None


def scale_of(name):
    """The notes of a key by its name, such as F minor."""
    if name == "chromatic":
        return list(range(12))
    tonic, _, scale = name.partition(" ")
    return sorted((server.NAMES.index(tonic) + s) % 12 for s in server.SCALES[scale])


def keys(stage):
    """Which keys fit what was sung on all takes together, and the one to tune to. None with a reference, which decides
    the notes itself, or before every take is measured."""
    info = read(stage)
    notes = None if info["reference_path"] else _notes(stage)
    ranked = server.keymod.fits(notes) if notes else []
    if not ranked:
        return None
    best = ranked[0]["cents"]
    alike = [f for f in ranked if f["cents"] <= best + ALIKE]
    chosen = info.get("key")
    use = chosen or alike[0]["names"][0]
    cents, offset = server.keymod.miss(notes, scale_of(use))
    return {"chosen": chosen, "use": use, "fit": [f["names"] for f in alike], "sure": len(alike) == 1, "cents": round(cents, 1), "best_cents": best,
            "offset": offset, "poor": cents > best + WORSE}


def choose_key(stage, name):
    """Remember the song's key for every take. None goes back to the best fit."""
    info = read(stage)
    if name:
        from vocalfix import cli, commands
        try:
            tonic, scale = commands._key(name)
        except cli.Problem as error:
            raise HTTPException(400, str(error)) from error
        name = "chromatic" if scale == "chromatic" else f"{server.NAMES[tonic]} {scale}"
    _write(stage, {**info, "key": name or None})


# ---------------------------------------------------------------- who is working on it
@contextmanager
def working(stage, text):
    """Tell an open window what is being made, for as long as it takes. Call the value to change the text."""
    path = folder_of(stage) / f"working-{os.getpid()}-{uuid.uuid4().hex[:4]}.json"
    say = lambda words: server._save_json(path, {"text": words, "pid": os.getpid(), "at": time.time()})     # noqa: E731
    say(text)
    try:
        yield say
    finally:
        path.unlink(missing_ok=True)


def _alive(pid, at):
    if os.name != "posix":
        return time.time() - at < 900
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _busy(stage):
    out = []
    for path in sorted(folder_of(stage).glob("working-*.json")):
        try:
            job = json.loads(path.read_text())
            if _alive(job["pid"], job["at"]):
                out.append(job["text"])
            else:
                path.unlink(missing_ok=True)            # it was stopped half-way
        except (OSError, ValueError, KeyError):
            continue
    return out


def state(stage):
    """Everything the window and the command line show. Cheap: nothing is rendered or loaded."""
    info, takes, key = read(stage), {}, keys(stage)
    sung = _notes(stage) if key else None
    for sid, own in members(stage):
        mark, folder = own["stage"], server.APP_DIR / sid
        made = known_preview(folder, own)
        if made and key and made["numbers"]["against"] == "key":
            if mark["original"]:                        # as sung, against the key that would be used now
                made["numbers"].update(key=key["use"], pitch_cents=_off_key(made["middles"], scale_of(key["use"]), key["offset"]), was_cents=None)
            else:
                made["numbers"]["poor_key"] = server.keymod.miss(sung, made["numbers"]["scale_pcs"])[0] > key["best_cents"] + WORSE
        row = takes.setdefault(mark["take"], {"take": mark["take"], "name": own["take_name"], "note": None, "versions": []})
        if mark["original"]:
            row.update(name=own["take_name"], note=mark["note"])
        row["versions"].append({"sid": sid, "label": mark["label"], "note": None if mark["original"] else mark["note"], "original": mark["original"],
                                "kept": bool(mark.get("kept")), "sig": signature(folder, own), "seconds": own.get("duration"),
                                **({k: made[k] for k in ("lufs", "peak_db", "numbers")} if made else {"lufs": None, "peak_db": None, "numbers": None})})
    for row in takes.values():
        row["versions"].sort(key=lambda v: not v["original"])
    job = JOBS.get(stage)
    if job and (code := job["process"].poll()) is not None:
        job["log"].seek(0)
        lines = [x for x in job["log"].read().decode(errors="replace").splitlines() if x.strip()]
        job["log"].close()
        JOBS.pop(stage)
        tidy(stage)
        info["problem"] = None if code == 0 else (lines[-1].removeprefix("vocalfix: ") if lines else "It stopped before it was done.")
        _write(stage, info)
    doing = _busy(stage) or (["Starting…"] if stage in JOBS else [])
    return {**{k: info.get(k) for k in ("id", "title", "reference_name", "backing_name", "kept", "problem")}, "working": doing, "key": key,
            "takes": [takes[k] for k in sorted(takes)]}


def keep(stage, sid):
    """The singer's choice: the version becomes a normal session. Only the window offers this."""
    folder, info = member(stage, sid)
    mark, about = info["stage"], read(stage)
    if not mark.get("kept"):
        mark["kept"] = True
        info["title"] = info.get("title") or f"{about['title']}: take {mark['take']}, {mark['label'].lower()}"[:120]
        server._save_json(folder / "session.json", info)
        origin = mark.get("file")
        if origin and Path(origin).is_file():
            try:
                handoff.remember(folder, origin)        # so Send back knows where the take came from
            except OSError:
                pass
    _write(stage, {**about, "kept": sid})
    return info["title"]


def discard(stage, sid):
    """Remove a version, or with the take as sung, the take and all its versions. Kept ones are sessions now and stay."""
    _, info = member(stage, sid)
    mark = info["stage"]
    gone = [s for s, i in members(stage) if s == sid or mark["original"] and i["stage"]["take"] == mark["take"]]
    if any(server._saved(s)[1]["stage"].get("kept") for s in gone):
        raise HTTPException(400, "You kept that one, so it stays. It is in your sessions.")
    for s in gone:
        drop(s)
    return gone


# ---------------------------------------------------------------- routes
class TuneReq(BaseModel):
    style: str = Field("natural", pattern="^(natural|polished|tight|robotic)$")
    key: str | None = Field(None, max_length=40)
    takes: list[int] = Field(default_factory=list, max_length=MAX_TAKES)


class KeyChoice(BaseModel):
    key: str = Field("", max_length=40)


class PickReq(BaseModel):
    sid: str


def _data(upload):
    return (upload.filename, upload.file.read()) if upload is not None and upload.filename else None


@server.app.get("/api/stages")
def list_stages():
    return stages()


@server.app.post("/api/stages")
def new_stage(takes: list[UploadFile] = File(...), reference: UploadFile | None = File(None), backing: UploadFile | None = File(None),
              title: str = Form("", max_length=120), separate_reference: bool = Form(False)):
    stage = create(title)
    try:
        set_song(stage, _data(reference), _data(backing), separate_reference)
        for take in takes:
            add_take(stage, *_data(take))
    except Exception as error:
        for sid, _ in members(stage):
            drop(sid)
        shutil.rmtree(folder_of(stage), ignore_errors=True)
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(400, f"Could not open the takes: {error}") from error
    return state(stage)


@server.app.get("/api/stages/{stage}")
def get_stage(stage: str):
    return state(stage)


@server.app.post("/api/stages/{stage}/takes")
def add_takes(stage: str, takes: list[UploadFile] = File(...)):
    for take in takes:
        add_take(stage, *_data(take))
    return state(stage)


@server.app.post("/api/stages/{stage}/tune")
def tune(stage: str, req: TuneReq):
    """Tune takes with the command line in the background, exactly as an agent does. Versions appear as they are done."""
    read(stage)
    if stage in JOBS and JOBS[stage]["process"].poll() is None:
        raise HTTPException(400, "It is already tuning. Wait until that is done.")
    command = [sys.executable, "-m", "vocalfix", "tune", "--stage", stage, "--style", req.style]
    if req.key is not None:
        choose_key(stage, req.key.strip())
    if req.takes:
        command += ["--takes", ",".join(map(str, req.takes))]
    env = {**os.environ, "PYTHONPATH": str(core.ROOT), "PYTHONDONTWRITEBYTECODE": "1", "VOCALFIX_DATA_DIR": str(server.APP_DIR.parent)}
    log = tempfile.TemporaryFile()
    info = read(stage)
    _write(stage, {**info, "problem": None})
    JOBS[stage] = {"process": subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=server.APP_DIR), "log": log}
    return state(stage)


@server.app.post("/api/stages/{stage}/key")
def set_stage_key(stage: str, req: KeyChoice):
    choose_key(stage, req.key.strip())
    return state(stage)


@server.app.get("/api/stages/{stage}/versions/{sid}")
def version(stage: str, sid: str):
    member(stage, sid)
    return preview(sid)


@server.app.get("/api/stages/{stage}/versions/{sid}/audio")
def version_audio(stage: str, sid: str):
    folder, _ = member(stage, sid)
    return FileResponse(folder / f"preview-{preview(sid)['sig']}.wav", media_type="audio/wav", headers={"Cache-Control": "no-store"})


@server.app.get("/api/stages/{stage}/audio/{kind}")
def song_audio(stage: str, kind: str):
    path = read(stage).get(f"{kind}_path") if kind in ("reference", "backing") else None
    if not path or not (folder_of(stage) / path).is_file():
        raise HTTPException(404)
    return FileResponse(folder_of(stage) / path, headers={"Cache-Control": "no-store"})


@server.app.post("/api/stages/{stage}/keep")
def keep_version(stage: str, req: PickReq):
    return {"sid": req.sid, "title": keep(stage, req.sid)}


@server.app.post("/api/stages/{stage}/discard")
def discard_version(stage: str, req: PickReq):
    discard(stage, req.sid)
    return state(stage)
