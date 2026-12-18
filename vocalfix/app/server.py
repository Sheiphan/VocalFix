"""VocalFix local app: FastAPI server + one-page editor (vocalfix/app/static).

Start:  .venv/bin/python -m vocalfix.app          (opens http://127.0.0.1:8770 in your browser)

Everything runs on this Mac. Your files are copied into outputs/app/<session>/; the recording you open is
never changed. An edit list (regions + how to fix each) is rendered on request; export writes a new WAV.
"""
import io
import json
import os
import shutil
import threading
import time
import uuid
import warnings
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from vocalfix import core
from vocalfix.analysis import analyze
from vocalfix.analysis import notes as notesmod
from vocalfix.analysis import pitch as pitchmod
from vocalfix.analysis.notes import _dwell_centre
from vocalfix.cover import align as alignmod
from vocalfix.cover import transfer
from vocalfix.curve import target as targetmod
from vocalfix.render import hifigan_engine, soulx_engine, splice, td_psola

warnings.filterwarnings("ignore")
SR = 44100
APP_DIR = core.DATA_DIR / "app"
STATIC = Path(__file__).parent / "static"
FEEDBACK = APP_DIR / "feedback.jsonl"
DESKTOP = os.environ.get("VOCALFIX_DESKTOP") == "1"
LAST_SESSION = APP_DIR / "last-session.json"
SESSIONS = {}
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
RENDERERS = {"hifigan": hifigan_engine.render_window, "td-psola": td_psola.render_window}

def _warm_up():
    """Load every model and run each once on a second of audio, so the first Analyse and Preview
    don't pay for model loading or first-call GPU compilation."""
    try:
        t0 = time.time()
        y = (0.1 * np.sin(2 * np.pi * 220 * np.arange(SR) / SR)).astype(np.float32)
        pitchmod.track(y, SR)
        game = core.game()
        game.extract(y[: game.sr], runs=1)     # direct call: the cached path would store a junk entry
        voc = core.hifigan()
        mel = voc.mel(y)
        voc.synth(mel, np.full(mel.shape[0], 220.0))
        print(f"models warm in {time.time() - t0:.1f}s on {core.torch_device()}", flush=True)
    except Exception as e:  # noqa: BLE001 - warm-up is best effort; real requests report real errors
        print(f"model warm-up skipped: {e}", flush=True)


@asynccontextmanager
async def _lifespan(_app):
    threading.Thread(target=_warm_up, daemon=True).start()
    yield


app = FastAPI(title="VocalFix", lifespan=_lifespan)


def _clean(x):
    """numpy arrays / nan -> JSON-safe lists (nan -> null)."""
    a = np.asarray(x, dtype=np.float64)
    return [None if not np.isfinite(v) else round(float(v), 2) for v in a]


def _note_name(c):
    k = int(round(c / 100))
    return f"{NAMES[k % 12]}{k // 12 - 1}"


def _peaks(y, hop):
    n = len(y) // hop
    b = y[: n * hop].reshape(n, hop)
    return np.round(b.min(1), 3).tolist(), np.round(b.max(1), 3).tolist()


class Session:
    def __init__(self, sid, folder, take_name):
        self.sid, self.dir, self.take_name = sid, folder, take_name
        self.take = self.an = None
        self.orig = self.tr_or = self.orig_notes = self.mapping = None
        self.orig_name = None
        self.cover_f0 = {}


# ---------------------------------------------------------------- analysis
def _cover_setup(s, cfg):
    s.tr_or = pitchmod.track(s.orig, SR, cfg)
    s.orig_notes = notesmod.extract(s.orig, SR, s.tr_or, cfg)
    s.mapping, lag0 = alignmod.align(s.take, s.an.track, s.orig, s.tr_or, SR)
    my = s.an.track.cents
    orig_w = alignmod.warp(s.tr_or.cents, s.mapping)
    shift = transfer.octave_shift(my, orig_w)
    # original's notes in MY time, and where I'm off them (cover flags)
    notes_mine, flags = [], []
    for k, nt in enumerate(s.orig_notes):
        if not np.isfinite(nt.centre):
            continue
        a = int(np.searchsorted(s.mapping, nt.start * 100))
        b = int(np.searchsorted(s.mapping, nt.end * 100))
        if b <= a:
            continue
        notes_mine.append({"start": a / 100, "end": b / 100, "centre": nt.centre + shift})
        if nt.end - nt.start < 0.12:
            continue
        fr = np.arange(a + 4, max(a + 5, b - 3))
        c = my[fr[fr < len(my)]]
        c = c[np.isfinite(c)]
        if len(c) < 5:
            continue
        d = _dwell_centre(c) - (nt.centre + shift)
        d = ((d + 600) % 1200) - 600      # a pitch-tracker octave slip is not a wrong note
        if abs(d) >= 30:
            flags.append({"id": f"c{len(flags):03d}", "kind": "off_original", "start": a / 100, "end": b / 100,
                          "severity": "likely" if abs(d) >= 50 else "check",
                          "reason": f"{abs(d):.0f} c {'sharp' if d > 0 else 'flat'} of the original's {_note_name(nt.centre + shift)}"})
    return {"name": s.orig_name, "duration": len(s.orig) / SR, "lag_ms": int(lag0 * 10), "octave_shift_c": int(shift),
            "pitch_warped": _clean(orig_w + shift), "mapping": [round(float(m), 1) for m in s.mapping],
            "notes": notes_mine, "flags": flags}


def _session_json(s):
    an = s.an
    mn, mx = _peaks(s.take, int(SR * 0.01))
    d = {"sid": s.sid, "take_name": s.take_name, "duration": len(s.take) / SR, "sr": SR,
         "peaks": {"hop_s": 0.01, "min": mn, "max": mx},
         "pitch": _clean(an.track.cents), "uncertain": [int(i) for i in np.where(an.track.uncertain)[0]],
         "key": {k: v for k, v in an.key.items() if k != "candidates"},
         "notes": [{"i": i, "start": n.start, "end": n.end, "centre": n.centre if np.isfinite(n.centre) else None,
                    "target": n.target if np.isfinite(n.target) else None, "flags": n.flags,
                    "has_vibrato": bool(n.has_vibrato)} for i, n in enumerate(an.notes)],
         "flags": [f.to_dict() for f in an.flags],
         "defaults": core.load_config()["repair"],
         "renderers": [*RENDERERS, "soulx"] if soulx_engine.available() else list(RENDERERS), "cover": None}
    if s.orig is not None:
        d["cover"] = s.cover_json
    return d


def _analyze_session(s, take_path, original_path=None):
    s.take = core.load_audio(take_path, SR)
    cfg = core.load_config()
    s.an = analyze(s.take, SR, cfg=cfg)
    if original_path is not None:
        s.orig = core.load_audio(original_path, SR)
        s.cover_json = _cover_setup(s, cfg)
    if not (s.dir / "take.wav").exists():
        sf.write(s.dir / "take.wav", s.take, SR)
    if s.orig is not None and not (s.dir / "original.wav").exists():
        sf.write(s.dir / "original.wav", s.orig, SR)


def _save_json(path, value):
    temp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(value), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@app.post("/api/session")
async def new_session(take: UploadFile = File(...), original: UploadFile | None = File(None)):
    sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    folder = APP_DIR / sid
    folder.mkdir(parents=True, exist_ok=True)
    s = Session(sid, folder, take.filename)
    try:
        p = folder / ("input-take" + Path(take.filename).suffix.lower())
        p.write_bytes(await take.read())
        q = None
        t0 = time.time()
        if original is not None and original.filename:
            q = folder / ("input-reference" + Path(original.filename).suffix.lower())
            q.write_bytes(await original.read())
            s.orig_name = original.filename
        _analyze_session(s, p, q)
        if DESKTOP:
            _save_json(folder / "session.json", {
                "take_name": s.take_name, "take_path": p.name, "reference_name": s.orig_name,
                "reference_path": q.name if q else None,
            })
            _save_json(LAST_SESSION, {"sid": sid, "take_name": s.take_name})
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, f"Could not open the file(s): {e}")
    SESSIONS[sid] = s
    d = _session_json(s)
    d["analysis_s"] = round(time.time() - t0, 1)
    return JSONResponse(d)


@app.get("/api/session/{sid}/audio/{name}")
def audio(sid: str, name: str):
    s = SESSIONS.get(sid)
    if not s or name not in ("take.wav", "original.wav", "render.wav"):
        raise HTTPException(404)
    f = s.dir / name
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- rendering
class Edit(BaseModel):
    id: str
    start: float
    end: float
    method: str = "auto"            # auto (to the key) | original (cover) | manual (note targets)
    strength: float = 1.0
    humanize: float = 1.0
    transition_ms: float = 60
    fix_landing: bool = True
    cover_mode: str = "notes"       # notes | curve (method=original)
    targets: dict[str, float] = {}  # manual: note index -> target cents
    engine: Literal["hifigan", "td-psola", "soulx"] = "hifigan"


class RenderReq(BaseModel):
    edits: list[Edit]


@app.get("/api/desktop/latest")
def latest_desktop_session():
    if not DESKTOP:
        raise HTTPException(404)
    return json.loads(LAST_SESSION.read_text()) if LAST_SESSION.exists() else None


@app.post("/api/desktop/resume")
def resume_desktop_session():
    latest = latest_desktop_session()
    if not latest:
        raise HTTPException(404, "There is no previous session to reopen.")
    sid = latest["sid"]
    folder = APP_DIR / sid
    s = SESSIONS.get(sid)
    if s is None:
        try:
            info = json.loads((folder / "session.json").read_text())
            s = Session(sid, folder, info["take_name"])
            s.orig_name = info["reference_name"]
            reference = folder / info["reference_path"] if info["reference_path"] else None
            _analyze_session(s, folder / info["take_path"], reference)
        except Exception as error:  # noqa: BLE001
            raise HTTPException(400, f"Could not reopen the session: {error}") from error
        SESSIONS[sid] = s
    edits_path = folder / "accepted.json"
    edits = json.loads(edits_path.read_text()) if edits_path.exists() else []
    return {**_session_json(s), "edits": edits}


@app.post("/api/desktop/session/{sid}/save")
def save_desktop_session(sid: str, req: RenderReq):
    if not DESKTOP:
        raise HTTPException(404)
    s = SESSIONS.get(sid) or _404()
    _save_json(s.dir / "accepted.json", [edit.model_dump() for edit in req.edits])
    return {"saved": True}


def _edit_f0(s, e):
    cfg = core.load_config()
    cfg["repair"].update(strength=e.strength, humanize=e.humanize, transition_ms=e.transition_ms)
    if e.method == "original":
        if s.orig is None:
            raise HTTPException(400, "Open the original vocal to match it.")
        f0, _, _ = transfer.build(s.an.track, s.tr_or, s.orig_notes, s.mapping, cfg, mode=e.cover_mode)
        return f0
    targets = {int(k): float(v) for k, v in e.targets.items()} if e.method == "manual" else None
    return targetmod.build(s.an.track, s.an.notes, [(e.start, e.end)], cfg, targets=targets,
                           fix_landing=e.fix_landing)


def _engine_sections(edits):
    """Assign each span to the last edit applied there, merging adjacent spans of the same engine."""
    boundaries = sorted({t for e in edits for t in (e.start, e.end)})
    sections = []
    for a, b in zip(boundaries, boundaries[1:]):
        engine = next((e.engine for e in reversed(edits) if e.start <= a < e.end), None)
        if engine is None:
            continue
        if sections and sections[-1][2] == engine and a <= sections[-1][1] + 0.02:
            sections[-1] = (sections[-1][0], b, engine)
        else:
            sections.append((a, b, engine))
    return sections


def _render(s, edits):
    tr = s.an.track
    f0 = tr.f0.copy()
    applied = []
    for e in sorted(edits, key=lambda e: e.start):
        start, end = max(0.0, e.start), min(e.end, len(s.take) / SR)
        if end <= start:
            continue
        e = e.model_copy(update={"start": start, "end": end})
        i0, i1 = max(0, int(e.start * 100)), min(len(f0), int(np.ceil(e.end * 100)))
        if i1 <= i0:
            continue
        fe = _edit_f0(s, e)
        # blend into the edit over 50 ms at each edge so the pitch never jumps at a region border
        w = np.ones(i1 - i0)
        r = min(5, (i1 - i0) // 3)
        if r > 0:
            w[:r], w[-r:] = np.linspace(0.2, 1, r), np.linspace(1, 0.2, r)
        c_old, c_new = core.hz_to_cents(f0[i0:i1]), core.hz_to_cents(fe[i0:i1])
        mix = np.where(np.isfinite(c_old) & np.isfinite(c_new), c_old + w * (c_new - c_old), c_new)
        f0[i0:i1] = core.cents_to_hz(mix)
        applied.append(e)
    sections = _engine_sections(applied)
    regions = [(a, b) for a, b, _ in sections]
    if not regions:
        return s.take.copy(), f0, regions
    renderers = dict(RENDERERS)
    if any(engine == "soulx" for _, _, engine in sections):
        if not soulx_engine.available():
            raise HTTPException(503, "SoulX-Singer needs its local model files. Use the Mac build that includes SoulX.")
        renderers["soulx"] = soulx_engine.prepare(s.take, tr)
    windows = [(a, b, renderers[engine]) for a, b, engine in sections]
    out, _ = splice.repair(s.take, tr, f0, windows, core.load_config())
    return out, f0, regions


@app.post("/api/session/{sid}/render")
def render(sid: str, req: RenderReq):
    s = SESSIONS.get(sid) or _404()
    t0 = time.time()
    out, f0, merged = _render(s, req.edits)
    sf.write(s.dir / "render.wav", out, SR)
    return {"url": f"/api/session/{sid}/audio/render.wav?t={time.time():.0f}", "plan": _clean(core.hz_to_cents(f0)),
            "regions": merged, "render_s": round(time.time() - t0, 2)}


class ExportReq(RenderReq):
    folder: str | None = None       # optional folder to also save into (e.g. your DAW project's Audio folder)
    name: str | None = None


@app.post("/api/session/{sid}/export")
def export(sid: str, req: ExportReq):
    s = SESSIONS.get(sid) or _404()
    out, _, merged = _render(s, req.edits)
    stem = Path(s.take_name).stem
    name = (req.name or f"{stem} (vocalfix).wav").replace("/", "-")
    if not name.lower().endswith(".wav"):
        name += ".wav"
    exports = s.dir / "exports"
    exports.mkdir(exist_ok=True)
    local = exports / name
    sf.write(local, out, SR, subtype="PCM_24")
    saved = None
    if req.folder:
        dest = Path(req.folder).expanduser()
        if not dest.is_dir():
            raise HTTPException(400, f"Folder not found: {dest}")
        target = dest / name
        k = 2
        while target.exists():                      # never overwrite anything in your project
            target = dest / f"{Path(name).stem} {k}.wav"
            k += 1
        shutil.copyfile(local, target)
        saved = str(target)
    (s.dir / "edits.json").write_text(json.dumps([e.model_dump() for e in req.edits], indent=1))
    return {"download": f"/api/session/{sid}/download/{quote(name, safe='')}", "saved_to": saved, "local": str(local),
            "regions": merged}


@app.get("/api/session/{sid}/download/{name}")
def download(sid: str, name: str):
    s = SESSIONS.get(sid) or _404()
    f = s.dir / "exports" / Path(name).name
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/wav", filename=f.name)


# ---------------------------------------------------------------- feedback
class Feedback(BaseModel):
    kind: str                     # fix_rating | flag_wrong | problem_mark | general
    rating: int | None = None     # +1 / -1
    comment: str = ""
    start: float | None = None
    end: float | None = None
    tag: str | None = None        # off_pitch | shaky | robotic | timing | missing | other
    edit: dict | None = None
    flag: dict | None = None


@app.post("/api/session/{sid}/feedback")
def feedback(sid: str, fb: Feedback):
    s = SESSIONS.get(sid) or _404()
    APP_DIR.mkdir(parents=True, exist_ok=True)
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "session": sid, "take": s.take_name, **fb.model_dump()}
    with FEEDBACK.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return {"ok": True, "saved_to": str(FEEDBACK)}


def _404():
    raise HTTPException(404, "Session not found (the app was restarted): open the file again.")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
