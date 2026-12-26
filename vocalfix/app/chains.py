"""The Vocal chain page: finished versions of the tuned vocal in a session, for the singer to compare and export.

A session keeps its versions in chain.json. Each one is a full chain (chain.py), so an old song sounds the same later.
The sound always starts from the take with its accepted fixes, and is made again when either changes. An agent can only
add versions; the ones the singer has may only be changed by them. server.py imports this module at its end.
"""
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import librosa
import numpy as np
import soundfile as sf
from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from vocalfix import audit, chain, measure, mixdown
from vocalfix.app import handoff, server

SR = server.SR
MEASURED = 2                                            # raise it when versions are measured differently, so kept numbers are made again
TUNED = "tuned"                                         # the vocal before any chain, to compare with
MOST = 24
VERSION_ID = re.compile(r"[0-9a-f]{8}")
LOCK, MAKING, HEARING = threading.RLock(), threading.Lock(), threading.Lock()       # changes to chain.json; one version, and one vocal, at a time
VOICES = {}                                             # the last voices made, before their space
HEARD = {}                                              # session -> (tuned file, Heard)
PARTS = {"prepared": "prepared", "finished": "finished", "dry": "without space", "space": "echo and reverb", "moments": "moments"}


# ---------------------------------------------------------------- the tuned vocal, measured once
class Heard:
    """The tuned vocal of a session with what the chain needs to know about it."""
    def __init__(self, s, path):
        self.audio = sf.read(path, dtype="float64")[0]
        kept = s.dir / f"chain-heard-{path.stem.removeprefix('track-')}.npz"
        if kept.exists():
            with np.load(kept) as z:
                self.f0, said = z["f0"], json.loads(str(z["said"]))
        else:
            with server.RENDER_LOCK:                    # the pitch tracker is shared
                self.f0 = np.asarray(measure.Heard(self.audio.astype(np.float32)).track.f0, dtype=float)
            try:
                p = audit.Parts(self.audio, self.f0)
                said = {"reading": audit.read(self.audio, self.f0), "phrases": [[a / 100, b / 100] for a, b in p.phrases], "refs": []}
            except ValueError as error:
                raise HTTPException(400, "There is less than a second of singing here, which is too little for a chain.") from error
            if s.orig is not None and s.tr_or is not None:
                try:
                    said["refs"] = [audit.read(s.orig, s.tr_or.f0)]
                except ValueError:
                    pass
            for old in s.dir.glob("chain-heard-*.npz"):
                old.unlink(missing_ok=True)
            np.savez(kept, f0=self.f0, said=json.dumps(said))
        fix = lambda r: {**r, "bands_db": {int(k): v for k, v in r["bands_db"].items()}}                 # noqa: E731 - JSON keys are text
        self.reading, self.refs, self.phrases = fix(said["reading"]), [fix(r) for r in said["refs"]], said["phrases"]
        self.sung = self.f0 > 0


def heard(sid):
    s = server._load(sid)
    if s.source != "vocal":
        raise HTTPException(400, "The vocal chain works on vocals. Analyse this as a vocal to use it.")
    path = server._track_audio(s)
    with HEARING:
        if HEARD.get(sid, (None,))[0] != path.name:
            HEARD[sid] = (path.name, Heard(s, path))
            while len(HEARD) > 3:
                HEARD.pop(next(iter(HEARD)))
        return s, path, HEARD[sid][1]


def _tempo(s):
    if s.beats is None:                                 # opened without the page, such as from the command line
        s.beats = server._saved(s.sid)[1].get("backing_beats")
    grid = server._grid(s)
    return grid["tempo"] if grid else None


# ---------------------------------------------------------------- the versions
def _file(sid):
    return server._saved(sid)[0] / "chain.json"


def read(sid):
    """The versions and the balance. The file may come from someone else's session, so nothing in it is taken as it is."""
    try:
        kept = json.loads(_file(sid).read_text())
        rows, balance = list(kept["versions"])[:MOST], float(np.clip(float(kept.get("balance", 3)), -6, 15))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"versions": [], "balance": 3.0}
    out = []
    for v in rows:
        try:
            if VERSION_ID.fullmatch(v["id"]) and v["id"] not in [x["id"] for x in out]:
                out.append({"id": v["id"], "label": str(v["label"])[:40], "note": v.get("note") and str(v["note"])[:160], "by": "agent" if v.get("by") == "agent" else "singer",
                            "made": float(v.get("made") or 0), "own": {str(k): x for k, x in dict(v.get("own") or {}).items()}, "chain": chain.tidy(v["chain"])})
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return {"versions": out, "balance": balance}


def _one(kept, vid):
    v = next((v for v in kept["versions"] if v["id"] == vid), None)
    if v is None:
        raise HTTPException(404, "That version is gone.")
    return v


def _label(kept, wanted, own=None):
    names = {v["label"].lower() for v in kept["versions"] if v["id"] != own} | {"tuned only"}
    wanted = " ".join(str(wanted).split())[:40] or "Version"
    label, k = wanted, 2
    while label.lower() in names:
        label, k = f"{wanted} {k}", k + 1
    return label


def _problem(run):
    try:
        return run()
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise HTTPException(400, str(error) if isinstance(error, ValueError) else "Those settings can't be read.") from error


def fitted(sid, vibe, amount, own=None, moments=()):
    """The chain a vibe gives this voice, with what the singer set themselves on top."""
    _, _, h = heard(sid)
    made = _problem(lambda: chain.suggest(h.reading, vibe, amount, h.refs))
    made = _problem(lambda: chain.change(made, own)) if own else made
    return {**made, "moments": list(moments)}


def add(sid, vibe="clean", amount=chain.USUAL, label=None, note=None, source=None, own=None, moments=None, by="singer"):
    """A new version from a vibe, or from another version."""
    if source:
        base = _one(read(sid), source)
        own = {**base["own"], **(own or {})}
        made = _problem(lambda: chain.change(base["chain"], own))
        vibe, title = base["chain"]["vibe"], label or base["label"]
        made["moments"] = base["chain"]["moments"]
    else:
        made, title = fitted(sid, vibe, amount, own), label or chain.VIBES[vibe]["title"]
    if moments is not None:
        made["moments"] = moments
    made = _problem(lambda: chain.tidy(made))
    with LOCK:
        kept = read(sid)
        if len(kept["versions"]) >= MOST:
            raise HTTPException(400, f"A vocal can have up to {MOST} versions. Discard one first.")
        v = {"id": uuid.uuid4().hex[:8], "label": _label(kept, title), "note": (note or "").strip()[:160] or None, "by": by, "made": time.time(), "own": own or {}, "chain": made}
        kept["versions"].append(v)
        server._save_json(_file(sid), kept)
    return v


def update(sid, vid, settings=None, vibe=None, amount=None, moments=None, label=None, reset=False):
    """What the singer does to a version. Choosing a vibe or amount fits the chain again and keeps what they set by hand."""
    was = _one(read(sid), vid)
    own, now = {} if reset else {**was["own"], **(settings or {})}, was["chain"]
    vibe_now = vibe or now["vibe"] or "clean"
    if vibe or amount is not None or reset:
        now = fitted(sid, vibe_now, now["amount"] if amount is None else amount, own, now["moments"])
    elif settings:
        now = {**_problem(lambda: chain.change(now, settings)), "moments": now["moments"]}
    if moments is not None:
        now = {**now, "moments": moments}
    now = _problem(lambda: chain.tidy(now))
    with LOCK:
        kept = read(sid)
        v = _one(kept, vid)
        v.update(chain=now, own=own)
        if label:
            v["label"] = _label(kept, label, vid)
        elif vibe and was["label"].rstrip(" 0123456789") == chain.VIBES[was["chain"]["vibe"] or "clean"]["title"]:
            v["label"] = _label(kept, chain.VIBES[vibe]["title"], vid)       # a name the singer gave stays
        server._save_json(_file(sid), kept)
    return v


def discard(sid, vid):
    with LOCK:
        kept = read(sid)
        _one(kept, vid)
        kept["versions"] = [v for v in kept["versions"] if v["id"] != vid]
        server._save_json(_file(sid), kept)
    for f in server._saved(sid)[0].glob(f"chain-{vid}-*"):
        f.unlink(missing_ok=True)


def ideas(sid, vid):
    """Add moments that would fit, without touching the ones that are there."""
    s, _, h = heard(sid)
    now = _one(read(sid), vid)["chain"]
    there = {(m["kind"], m["start"]) for m in now["moments"]}
    fresh = [m for m in chain.ideas(h.phrases, _tempo(s), now["vibe"]) if (m["kind"], m["start"]) not in there]
    return update(sid, vid, moments=[*now["moments"], *fresh]), len(fresh)


# ---------------------------------------------------------------- making and measuring a version
def _signature(path, made, tempo):
    sound = {"steps": {k: {a: b for a, b in v.items() if a != "why"} for k, v in made["steps"].items()}, "moments": [{k: v for k, v in m.items() if k != "why"} for m in made["moments"]]}
    return hashlib.sha1(json.dumps([chain.VERSION, path.name, sound, tempo], sort_keys=True).encode()).hexdigest()[:12]


def _shown(y, sung, more):
    hop = max(1, len(y) // 700)
    mono, both = (y, np.stack([y, y], 1)) if y.ndim == 1 else (y.mean(1), y)               # one channel plays from both speakers
    low, high = server._peaks(mono, hop)
    with ThreadPoolExecutor(3) as pool:
        loud, peak, power = pool.submit(measure.loudness, both), pool.submit(measure.true_peak, y), pool.submit(lambda: audit._power(audit._perceived(y))[:len(sung)])
    power = power.result()
    return {"seconds": round(len(y) / SR, 3), "lufs": loud.result(), "peak_db": peak.result(), "sung_db": round(float(audit._db(power[sung[:len(power)]].mean())), 2),
            "min": low, "max": high, "measured": MEASURED, **more}


def _keep(folder, name, sig, made, audio=None):
    if audio is not None:
        temp = folder / f"chain-{uuid.uuid4().hex}.tmp"
        sf.write(temp, audio, SR, subtype="PCM_24", format="WAV")
        temp.replace(folder / f"chain-{name}-{sig}.wav")
    server._save_json(folder / f"chain-{name}-{sig}.json", made)
    for kind in ("wav", "json"):                        # the page may still be fetching the one before
        for old in sorted(folder.glob(f"chain-{name}-*.{kind}"), key=lambda f: f.stat().st_mtime)[:-3]:
            old.unlink(missing_ok=True)


def _voice(path, h, made):
    """The voice of a chain and what the audit says about it. The last few are kept, so turning a reverb knob is quick."""
    key = (path.name, chain.voice_key(made))
    if key not in VOICES:
        voice = chain.voice(h.audio, h.f0, made)
        try:
            reading = audit.read(voice["voice"], h.f0)
        except ValueError:                              # nothing left to measure, such as after a very narrow band
            reading = None
        VOICES[key] = (voice, reading)
        while len(VOICES) > 4:
            VOICES.pop(next(iter(VOICES)))
    return VOICES[key]


def preview(sid, vid):
    """Make a version, unless it is there already, and say what it did."""
    s, path, h = heard(sid)
    folder, made = s.dir, None if vid == TUNED else _one(read(sid), vid)["chain"]
    tempo = _tempo(s)
    sig = path.stem.removeprefix("track-") if made is None else _signature(path, made, tempo)
    known = folder / f"chain-{vid}-{sig}.json"
    with MAKING:
        if known.exists() and (made is None or known.with_suffix(".wav").exists()):
            kept = json.loads(known.read_text())
            if kept.get("measured") == MEASURED:
                return kept
        if made is None:
            out = _shown(h.audio, h.sung, {"sig": sig, "check": None})
            _keep(folder, vid, sig, out)
            return out
        voice, reading = _voice(path, h, made)
        parts = chain.render(h.audio, h.f0, made, tempo, voice)
        check = chain.check(h.reading, reading, parts) if reading else {"warnings": []}
        out = _shown(parts["finished"], h.sung, {"sig": sig, "check": check})
        _keep(folder, vid, sig, out, parts["finished"])
    return out


def _backing(s):
    path = server._backing_file(s)
    if path is None:
        return None
    try:
        y = np.atleast_2d(librosa.load(path, sr=SR, mono=False)[0])[:2]
    except Exception as error:  # noqa: BLE001
        raise HTTPException(400, f"Could not read the backing track: {error}") from error
    return (np.repeat(y, 2, 0) if len(y) == 1 else y).T.astype(np.float64)


def _backing_db(s, h):
    """How loud the backing is while the vocal sings, or None without one. Kept, since reading the file takes a moment."""
    path = server._backing_file(s)
    if path is None:
        return None
    stat = path.stat()
    key = hashlib.sha1(f"{MEASURED} {path.name} {stat.st_size} {stat.st_mtime_ns} {len(h.sung)} {int(h.sung.sum())}".encode()).hexdigest()[:12]
    known = s.dir / f"chain-backing-{key}.json"
    if known.exists():
        return json.loads(known.read_text())["db"]
    y = _backing(s)
    power = audit._power(audit._perceived(y))
    n = min(len(power), len(h.sung))
    db = round(float(audit._db(power[:n][h.sung[:n]].mean())), 2) if h.sung[:n].sum() > 50 else None
    for old in s.dir.glob("chain-backing-*.json"):
        old.unlink(missing_ok=True)
    server._save_json(known, {"db": db})
    return db


def _found(h):
    """The audit's findings in few words. What to do about them is on the steps."""
    found, fine, _ = audit.findings(h.reading, h.refs, False, bool(h.refs))
    return [{"what": x["what"], "measured": x["measured"], "matters": x["matters"], "at": x.get("at_s", [])[:6]} for x in found], fine


def state(sid):
    s, path, h = heard(sid)
    kept, tempo = read(sid), _tempo(s)
    info = server._saved(sid)[1]
    found, fine = _found(h)
    versions = [{"id": TUNED, "label": "Tuned only", "note": None, "by": None, "sig": path.stem.removeprefix("track-"), "chain": None}]
    versions += [{**{k: v[k] for k in ("id", "label", "note", "by", "chain", "own")}, "sig": _signature(path, v["chain"], tempo)} for v in kept["versions"]]
    return {"sid": sid, "title": info.get("title") or info["take_name"], "seconds": round(len(h.audio) / SR, 2), "fixes": len(server._accepted(s.dir)), "tempo": tempo, "phrases": h.phrases,
            "found": found, "fine": fine, "against_reference": bool(h.refs), "versions": versions, "balance": kept["balance"],
            "backing": info.get("backing_name") if server._backing_file(s) else None, "backing_db": _backing_db(s, h)}


# ---------------------------------------------------------------- files for a DAW
def export(sid, vid, parts, folder=None, loose=False):
    """The parts of a version as files that all start with the take and have one length, with the settings for FL Studio."""
    s, _, h = heard(sid)
    kept = read(sid)
    v, tempo = _one(kept, vid), _tempo(s)
    out = chain.render(h.audio, h.f0, v["chain"], tempo)
    stem = re.sub(r'[/:\\]', "-", Path(s.take_name).stem)
    label = re.sub(r'[/:\\]', "-", v["label"])
    n, files = len(out["finished"]), {}
    for part in PARTS:
        if part in parts and (part != "moments" or np.abs(out["moments"]).max() > 1e-5) and (part != "space" or np.abs(out["space"]).max() > 1e-5):
            y = out[part]
            files[f"{stem} - {label} - {PARTS[part]}.wav"] = np.pad(y, [(0, n - len(y))] + [(0, 0)] * (y.ndim - 1))
    if "tuned" in parts:
        files[f"{stem} - tuned.wav"] = np.pad(h.audio, (0, n - len(h.audio)))
    if "mix" in parts:
        files[f"{stem} - {label} - rough mix.wav"] = rough_mix(s, h, out["finished"], kept["balance"])
    exports = s.dir / "exports"
    exports.mkdir(exist_ok=True)
    for name, y in files.items():
        sf.write(exports / name, y, SR, subtype="PCM_24")
    if "card" in parts:
        name = f"{stem} - {label} - FL Studio settings.txt"
        (exports / name).write_text(chain.card(v["chain"], h.reading, tempo, f"{stem}, {label}", kept["balance"] if server._backing_file(s) else None), encoding="utf-8")
        files[name] = None
    if not files:
        raise HTTPException(400, "This version has none of those parts. Turn on echo, reverb or a moment first.")
    saved = []
    if loose:
        folder = handoff.LOOSE / stem
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise HTTPException(400, f"Could not make the folder {folder}: {error.strerror}") from error
    if folder:
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            raise HTTPException(400, f"Folder not found: {folder}")
        for name in files:
            target = handoff._free(folder / name)       # never overwrite anything in a project
            shutil.copyfile(exports / name, target)
            saved.append(str(target))
    name = next(iter(files))
    if len(files) > 1:
        name = f"{stem} - {label}.zip"
        with zipfile.ZipFile(exports / name, "w") as z:
            for f in files:
                z.write(exports / f, f)
    return {"download": f"/api/session/{sid}/download/{quote(name, safe='')}", "name": name, "files": list(files), "saved_to": saved}


def rough_mix(s, h, vocal, balance):
    """The finished vocal over the backing, to judge it in place. Not a master."""
    y, db = _backing(s), _backing_db(s, h)
    if y is None or db is None:
        raise HTTPException(400, "Add a backing track in the editor to export a mix.")
    now = audit._power(audit._perceived(vocal))[:len(h.sung)]
    now = float(audit._db(now[h.sung[:len(now)]].mean()))
    n = max(len(vocal), len(y))
    out = np.pad(vocal, ((0, n - len(vocal)), (0, 0))) + 10 ** ((now - balance - db) / 20) * np.pad(y, ((0, n - len(y)), (0, 0)))
    for _ in range(2):
        out = mixdown._limit(out * 10 ** ((-14 - (measure.loudness(out) or -14)) / 20))
    return out


# ---------------------------------------------------------------- routes
class NewVersion(BaseModel):
    vibe: str = Field("clean", max_length=30)
    amount: float = Field(chain.USUAL, ge=0, le=1)
    source: str | None = Field(None, max_length=20)     # copy this version instead


class ChangeVersion(BaseModel):
    settings: dict[str, float | bool | str] | None = None       # such as {"presence.db": 3, "echo.on": false}
    vibe: str | None = Field(None, max_length=30)
    amount: float | None = Field(None, ge=0, le=1)
    moments: list[dict] | None = Field(None, max_length=chain.MOST_MOMENTS)
    label: str | None = Field(None, max_length=40)
    reset: bool = False                                 # forget what was set by hand


class Balance(BaseModel):
    db: float = Field(ge=-6, le=15)


class ChainExport(BaseModel):
    version: str = Field(max_length=20)
    parts: list[Literal["prepared", "finished", "dry", "space", "moments", "tuned", "mix", "card"]] = Field(min_length=1)
    folder: str | None = None
    loose: bool = False                                 # to the VocalFix folder in Music, to drag from there


@server.app.get("/api/chain")
def about_chains():
    """The vibes, steps and moments there are, so the page and the engine can't disagree."""
    steps = {name: {"title": chain.TITLES[name], "settings": {k: {"low": lo if not isinstance(lo, tuple) else None, "high": hi, "unit": unit, "says": says,
                                                                 "choices": list(lo) if isinstance(lo, tuple) else None} for k, (lo, hi, unit, says) in settings.items()}}
             for name, settings in chain.STEPS.items()}
    return {"vibes": [{"id": k, "title": v["title"], "says": v["says"]} for k, v in chain.VIBES.items()], "steps": steps, "moments": chain.MOMENTS, "usual": chain.USUAL}


@server.app.get("/api/session/{sid}/chain")
def get_chain(sid: str):
    return state(sid)


@server.app.post("/api/session/{sid}/chain/versions")
def new_chain(sid: str, req: NewVersion):
    v = add(sid, req.vibe, req.amount, source=req.source)
    return {"made": v["id"], **state(sid)}


@server.app.post("/api/session/{sid}/chain/versions/{vid}")
def change_chain(sid: str, vid: str, req: ChangeVersion):
    update(sid, vid, req.settings, req.vibe, req.amount, req.moments, req.label, req.reset)
    return state(sid)


@server.app.post("/api/session/{sid}/chain/versions/{vid}/ideas")
def chain_ideas(sid: str, vid: str):
    _, count = ideas(sid, vid)
    return {"added": count, **state(sid)}


@server.app.post("/api/session/{sid}/chain/versions/{vid}/discard")
def discard_chain(sid: str, vid: str):
    discard(sid, vid)
    return state(sid)


@server.app.get("/api/session/{sid}/chain/versions/{vid}")
def chain_preview(sid: str, vid: str):
    return preview(sid, vid)


@server.app.get("/api/session/{sid}/chain/versions/{vid}/audio/{sig}")
def chain_audio(sid: str, vid: str, sig: str):
    folder = server._saved(sid)[0]
    if vid != TUNED and not VERSION_ID.fullmatch(vid) or not re.fullmatch(r"[0-9a-f]{12}", sig):
        raise HTTPException(404)
    path = folder / (f"track-{sig}.wav" if vid == TUNED else f"chain-{vid}-{sig}.wav")
    if not path.is_file():
        raise HTTPException(404, "That sound was replaced by a newer one.")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@server.app.post("/api/session/{sid}/chain/balance")
def chain_balance(sid: str, req: Balance):
    with LOCK:
        kept = read(sid)
        kept["balance"] = round(req.db, 1)
        server._save_json(_file(sid), kept)
    return {"balance": kept["balance"]}


@server.app.post("/api/session/{sid}/chain/export")
def export_chain(sid: str, req: ChainExport):
    return export(sid, req.version, req.parts, req.folder, req.loose)
