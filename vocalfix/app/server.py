"""VocalFix local app: FastAPI server + one-page editor (vocalfix/app/static).

Start:  .venv/bin/python -m vocalfix.app          (opens http://127.0.0.1:8770 in your browser)

Everything runs on this Mac. Your files are copied into outputs/app/<session>/; the recording you open is
never changed. An edit list (regions + how to fix each) is rendered on request; export writes a new WAV.
"""
import io
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid
import warnings
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import librosa
import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vocalfix import core
from vocalfix.analysis import analyze, lyrics
from vocalfix.analysis import notes as notesmod
from vocalfix.analysis import pitch as pitchmod
from vocalfix.analysis.notes import _dwell_centre
from vocalfix.cover import align as alignmod
from vocalfix.cover import transfer
from vocalfix.curve import target as targetmod
from vocalfix.render import hifigan_engine, soulx_engine, splice, stretch, td_psola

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
RENDER_LOCK = threading.Lock()              # one render at a time: the models are shared and not thread-safe
RENDER_NAME = re.compile(r"render-[0-9a-f]{8}\.wav")
BACKING_NAME = re.compile(r"backing\.(wav|mp3|flac|aiff?|m4a|ogg|aac)")
KEEP_RENDERS = 4                            # recent preview files kept so a slow client can still fetch them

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
        self.wanted = 0                     # newest render request number seen (older queued ones are skipped)
        self.onsets = []                    # consonant and note attacks (s), where timing anchors snap
        self.beats = None                   # {"tempo", "beats"} from the backing track, for the click and the grid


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
         "renderers": [*RENDERERS, "soulx"] if soulx_engine.available() else list(RENDERERS), "cover": None,
         "onsets": s.onsets}
    if s.orig is not None:
        d["cover"] = s.cover_json
    return d


def _analyze_session(s, take_path, original_path=None):
    s.take = core.load_audio(take_path, SR)
    cfg = core.load_config()
    s.an = analyze(s.take, SR, cfg=cfg)
    s.onsets = _onsets(s.take)
    if original_path is not None:
        s.orig = core.load_audio(original_path, SR)
        s.cover_json = _cover_setup(s, cfg)
    if not (s.dir / "take.wav").exists():
        sf.write(s.dir / "take.wav", s.take, SR)
    if s.orig is not None and not (s.dir / "original.wav").exists():
        sf.write(s.dir / "original.wav", s.orig, SR)


def _onsets(y):
    """Attack times (spectral flux peaks), so a timing anchor can land on the start of a consonant or note."""
    y22 = librosa.resample(np.asarray(y, dtype=np.float32), orig_sr=SR, target_sr=22050)
    t = librosa.onset.onset_detect(y=y22, sr=22050, hop_length=220, backtrack=True, units="time")
    return [round(float(v), 3) for v in t]


def _beats(path, duration):
    """Beat times of the backing track over the take's length (the backing starts with the take)."""
    try:
        y, sr = librosa.load(path, sr=22050, mono=True, duration=duration + 4)
        tempo, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=512)
    except Exception:  # noqa: BLE001 - a backing we cannot read just has no grid
        return None
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=512)
    beats = beats[beats <= duration + 1]          # beats near the end of what was read are unreliable
    if len(beats) < 2:
        return None
    return {"tempo": round(float(np.atleast_1d(tempo)[0]), 1), "beats": [round(float(b), 3) for b in beats]}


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
    if not s or not (name in ("take.wav", "original.wav", "render.wav") or RENDER_NAME.fullmatch(name)
                     or BACKING_NAME.fullmatch(name)):
        raise HTTPException(404)
    f = s.dir / name
    if not f.exists():
        raise HTTPException(404)
    media = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return FileResponse(f, media_type=media, headers={"Cache-Control": "no-store"})


@app.post("/api/session/{sid}/backing")
async def set_backing(sid: str, backing: UploadFile | None = File(None)):
    """Keep a copy of the backing track with the session so Reopen last session can restore it, and find its
    beats for the click track and the timing grid. Without a file, forget it. It is never exported."""
    s = SESSIONS.get(sid) or _404()
    for old in s.dir.glob("backing.*"):
        old.unlink(missing_ok=True)
    name = path = None
    if backing is not None and backing.filename:
        path = "backing" + Path(backing.filename).suffix.lower()
        if not BACKING_NAME.fullmatch(path):
            raise HTTPException(400, "Use a WAV, MP3, FLAC, AIFF, M4A, OGG or AAC backing track.")
        (s.dir / path).write_bytes(await backing.read())
        name = backing.filename
    s.beats = _beats(s.dir / path, len(s.take) / SR) if path else None
    info_path = s.dir / "session.json"
    if info_path.exists():
        info = json.loads(info_path.read_text())
        info.update(backing_name=name, backing_path=path, backing_beats=s.beats)
        _save_json(info_path, info)
    return {"saved": name is not None, "beats": s.beats}


# ---------------------------------------------------------------- rendering
class LyricsReq(BaseModel):
    text: str = Field(max_length=12000)
    language: Literal["en", "hi", "auto"] = "auto"


@app.post("/api/session/{sid}/lyrics")
def align_lyrics(sid: str, req: LyricsReq):
    s = SESSIONS.get(sid)
    if s is None:
        _404()
    words = lyrics.tokenize(req.text)
    if not words:
        raise HTTPException(400, "Paste some lyrics to align.")
    if len(words) > lyrics.MAX_LYRIC_WORDS:
        raise HTTPException(400, f"Align up to {lyrics.MAX_LYRIC_WORDS} words at a time.")
    if not (core.MODELS / lyrics.CHECKPOINT).is_file():
        raise HTTPException(503, "Install the lyric model with python scripts/setup_models.py --with-lyrics. "
                                 "For the Mac beta, rebuild with --with-lyrics.")
    return lyrics.align(words, s.take, s.orig, SR, req.language)


class Spot(BaseModel):
    start: float
    end: float
    strength: float                 # this stretch of the fix uses its own strength (eased in and out)


class Edit(BaseModel):
    id: str
    start: float
    end: float
    method: str = "auto"            # auto (key) | original (cover) | manual (notes) | curve (drawn) | timing (pitch kept)
    strength: float = 0.8
    humanize: float = 1.0
    transition_ms: float = 60
    fix_landing: bool = True
    vibrato: float = 1.0            # expression, 1 = as sung: scale my vibrato (0..1.5)
    drift: float = 1.0              # keep this much slow drift in the body of each note (0..1)
    entry: float = 1.0              # keep this much of the scoop into each note (0..1)
    exit: float = 1.0               # keep this much of the fall at the end of each note (0..1)
    cover_mode: str = "notes"       # notes | curve (method=original)
    targets: dict[str, float] = {}  # manual: note index -> target cents
    curves: list[list[tuple[float, float]]] = []   # curve: drawn lines, each a list of (seconds, cents) points
    engine: Literal["hifigan", "td-psola", "soulx"] = "hifigan"
    covers: list[str] = []          # other issue ids this fix also handles (a batch merges overlapping issues)
    spots: list[Spot] = []          # short stretches with their own strength ("Lower strength here")
    anchors: list[tuple[float, float]] = []   # timing: (sung time, wanted time) pairs; start and end hold still
    timing: float = 1.0             # timing strength: how far each anchor moves toward its wanted time (0..1)


class RenderReq(BaseModel):
    edits: list[Edit]
    review: bool = False            # also measure the rendered pitch and run the advisory checks
    seq: int | None = None          # client request number: a newer request makes queued older ones moot


class SaveReq(RenderReq):
    protected: list[dict] = []      # phrases that batch passes leave alone: {start, end}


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
    protected_path = folder / "protected.json"
    protected = json.loads(protected_path.read_text()) if protected_path.exists() else []
    info = json.loads((folder / "session.json").read_text())
    backing = None
    if info.get("backing_path") and (folder / info["backing_path"]).exists():
        if s.beats is None:
            s.beats = info.get("backing_beats") or _beats(folder / info["backing_path"], len(s.take) / SR)
        backing = {"name": info["backing_name"], "url": f"/api/session/{sid}/audio/{info['backing_path']}",
                   "beats": s.beats}
    return {**_session_json(s), "edits": edits, "protected": protected, "backing": backing}


@app.post("/api/desktop/session/{sid}/save")
def save_desktop_session(sid: str, req: SaveReq):
    if not DESKTOP:
        raise HTTPException(404)
    s = SESSIONS.get(sid) or _404()
    _save_json(s.dir / "accepted.json", [edit.model_dump() for edit in req.edits])
    _save_json(s.dir / "protected.json", req.protected)
    return {"saved": True}


def _edit_f0(s, e, ramp_frames=5):
    """Target pitch for one edit, with any eased spots blended in at their own strength."""
    f0 = _edit_f0_at(s, e)
    if not e.spots:
        return f0
    cents = core.hz_to_cents(f0)
    n = len(cents)
    for spot in e.spots:
        i0, i1 = max(0, int(spot.start * 100)), min(n, int(np.ceil(spot.end * 100)))
        if i1 - i0 < 2:
            continue
        alt = core.hz_to_cents(_edit_f0_at(s, e.model_copy(update={"strength": spot.strength, "spots": []})))
        w = np.ones(i1 - i0)
        r = min(ramp_frames, (i1 - i0) // 2)
        if r > 0:
            edge = 0.5 - 0.5 * np.cos(np.pi * np.arange(1, r + 1) / (r + 1))
            w[:r], w[-r:] = edge, edge[::-1]
        seg, other = cents[i0:i1], alt[i0:i1]
        cents[i0:i1] = np.where(np.isfinite(seg) & np.isfinite(other), seg + w * (other - seg), seg)
    return core.cents_to_hz(cents)


def _edit_f0_at(s, e):
    cfg = core.load_config()
    cfg["repair"].update(strength=e.strength, humanize=e.humanize, transition_ms=e.transition_ms, vibrato=e.vibrato)
    if e.method == "original":
        if s.orig is None:
            raise HTTPException(400, "Open the original vocal to match it.")
        f0, _, _ = transfer.build(s.an.track, s.tr_or, s.orig_notes, s.mapping, cfg, mode=e.cover_mode)
        return f0
    if e.method == "curve":
        if not any(len(c) >= 2 for c in e.curves):
            raise HTTPException(400, "Draw a pitch line in this range first.")
        return targetmod.from_curves(s.an.track, e.curves, cfg, notes=s.an.notes)
    targets = {int(k): float(v) for k, v in e.targets.items()} if e.method == "manual" else None
    return targetmod.build(s.an.track, s.an.notes, [(e.start, e.end)], cfg, targets=targets,
                           fix_landing=e.fix_landing,
                           expression={"drift": e.drift, "vibrato": e.vibrato, "entry": e.entry, "exit": e.exit})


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


def _timing_spans(edits, duration):
    """Knot lists for the timing edits, in source time. Overlapping ones: the later edit (by start) wins, and the
    earlier one is cut where the later one begins (that point holds still for both)."""
    spans = []
    for e in sorted((e for e in edits if e.anchors), key=lambda e: e.start):
        start, end = max(0.0, e.start), min(e.end, duration)
        if spans and start < spans[-1][1]:
            prev = spans[-1]
            spans[-1] = (prev[0], start, [a for a in prev[2] if a[0] < start - 0.02], prev[3])
        spans.append((start, end, list(e.anchors), e.timing))
    out = []
    for start, end, anchors, amount in spans:
        if end - start < 0.05:
            continue
        try:
            pts = stretch.knots(start, end, anchors, amount)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if len(pts) > 2 and any(abs(d - t) > 1e-4 for t, d in pts):
            out.append(pts)
    return out


def _render(s, edits):
    r = _render_full(s, edits)
    return r["out"], r["f0"], r["regions"]


def _render_full(s, edits):
    """Pitch targets are built on the sung timeline. Timing edits then re-time the take, and the targets move with
    it, so a pitch fix stays on its syllable wherever that syllable lands. The pitch render runs last, on the
    re-timed take. Everything returned is on the output timeline."""
    tr = s.an.track
    f0 = tr.f0.copy()
    duration = len(s.take) / SR
    applied = []
    for e in sorted(edits, key=lambda e: e.start):
        start, end = max(0.0, e.start), min(e.end, duration)
        if end <= start:
            continue
        e = e.model_copy(update={"start": start, "end": end})
        if e.method == "timing":
            continue                             # timing only: the sung pitch moves with the audio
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
    base, track, timed = s.take, tr, []
    spans = _timing_spans(edits, duration)
    if spans:
        bp = stretch.time_map(spans, s.take, tr.f0, duration)
        base = stretch.warp_audio(s.take, bp, spans, f0=tr.f0)
        track = replace(tr, f0=stretch.warp_frames(tr.f0, bp), conf=np.zeros_like(tr.conf),
                        f0_swift=np.zeros_like(tr.f0_swift), uncertain=np.zeros_like(tr.uncertain))
        f0 = stretch.warp_frames(f0, bp)
        fw = lambda t: round(float(stretch.forward(bp, t)), 3)   # noqa: E731
        sections = [(fw(a), fw(b), engine) for a, b, engine in sections]
        timed = [(pts[0][0], pts[-1][0]) for pts in spans]
    regions = [(a, b) for a, b, _ in sections]
    result = {"base": base, "track": track, "f0": f0, "rendered": regions, "timed": timed,
              "regions": _merge_spans(regions + timed) if timed else regions}
    if not regions:
        result["out"] = base.copy()
        return result
    renderers = dict(RENDERERS)
    if any(engine == "soulx" for _, _, engine in sections):
        if not soulx_engine.available():
            raise HTTPException(503, "SoulX-Singer needs its local model files. Use the Mac build that includes SoulX.")
        renderers["soulx"] = soulx_engine.prepare(base, track)
    windows = [(a, b, renderers[engine]) for a, b, engine in sections]
    result["out"], _ = splice.repair(base, track, f0, windows, core.load_config())
    return result


# ---------------------------------------------------------------- review after a render
# Advisory only: a deliberate scoop, a quick run or a punchy entrance can look sharp and sound right.
def _owner(edits, t):
    """The edit whose pitch is heard at time t. _render applies edits by start time, so the last one wins.
    A timing-only edit changes no pitch, so a check is never its to fix."""
    owner = None
    for e in sorted(edits, key=lambda e: e.start):
        if e.start <= t < e.end and e.method != "timing":
            owner = e.id
    return owner


def _runs(mask, max_gap=0):
    """(first, last) index pairs of True runs in mask, bridging gaps of up to max_gap frames."""
    idx = np.flatnonzero(mask)
    if not len(idx):
        return []
    runs, a, b = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - b <= max_gap + 1:
            b = i
        else:
            runs.append((int(a), int(b)))
            a = b = i
    runs.append((int(a), int(b)))
    return runs


def _merge_spans(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _measure(out, regions, cfg, n, pad_s=0.1):
    """Pitch tracked from the rendered audio inside the rendered regions: cents on the analysis grid (n frames
    of 10 ms, the same length as the take's pitch track), nan elsewhere."""
    measured = np.full(n, np.nan)
    dur = len(out) / SR
    for a, b in _merge_spans([(max(0.0, a - pad_s), min(dur, b + pad_s)) for a, b in regions]):
        i0 = int(a / core.FRAME_S)
        seg = out[int(i0 * core.FRAME_S * SR):int(b * SR)]
        if len(seg) < SR // 20:
            continue
        y16 = librosa.resample(np.asarray(seg, dtype=np.float32), orig_sr=SR, target_sr=16000)
        f0, _, times = core.rmvpe().track(y16, threshold=cfg["pitch"]["rmvpe_threshold"])
        idx = i0 + np.round(times / core.FRAME_S).astype(int)
        ok = idx < n
        measured[idx[ok]] = core.hz_to_cents(f0[ok])
    return measured


def _review(s, edits, out, f0, regions, measured=None, track=None, take=None):
    """Spots worth a listen in the rendered regions: abrupt target moves the take did not have, rendered pitch
    that strays from the target, and peaks that clip or jump. Returns (checks, levels). After a timing edit, track
    and take are the re-timed ones, so each comparison stays on one timeline."""
    rv = core.load_config()["review"]
    fs = 1 / core.FRAME_S
    track = track if track is not None else s.an.track
    take = take if take is not None else s.take
    plan, sung = core.hz_to_cents(f0), track.cents
    n = min(len(plan), len(sung))
    plan, sung = plan[:n], sung[:n]
    inside = np.zeros(n, bool)
    for a, b in regions:
        inside[max(0, int(a * fs)):min(n, int(np.ceil(b * fs)))] = True
    checks = []

    def add(kind, severity, i0, i1, reason):
        start, end = max(0, i0) / fs, min(n, i1) / fs
        checks.append({"kind": kind, "severity": severity, "start": round(start, 2), "end": round(end, 2),
                       "edit_id": _owner(edits, (start + end) / 2), "reason": reason})

    w = max(1, round(rv["abrupt_window_ms"] / 1000 * fs))
    if n > w:
        with np.errstate(invalid="ignore"):
            jump_plan, jump_sung = np.abs(plan[w:] - plan[:-w]), np.abs(sung[w:] - sung[:-w])
            hit = (inside[w:] & inside[:-w] & np.isfinite(jump_plan) & np.isfinite(jump_sung)
                   & (jump_plan >= rv["abrupt_jump_c"]) & (jump_plan - jump_sung >= rv["abrupt_excess_c"]))
        for a, b in _runs(hit, max_gap=w):
            k = a + int(np.argmax(np.where(hit[a:b + 1], jump_plan[a:b + 1], -1)))
            add("abrupt", "check", a, b + w, f"the target moves {jump_plan[k]:.0f} c in {w * 10} ms here, "
                                            f"where your take moved {jump_sung[k]:.0f} c")

    if measured is not None:
        m = np.full(n, np.nan)
        m[:min(n, len(measured))] = measured[:n]
        with np.errstate(invalid="ignore"):
            diff = m - plan
            stray = inside & np.isfinite(diff) & (np.abs(diff) > rv["stray_c"])
        for a, b in _runs(stray, max_gap=2):
            if (b - a + 1) / fs * 1000 < rv["stray_min_ms"]:
                continue
            off = float(np.nanmedian(np.where(stray[a:b + 1], diff[a:b + 1], np.nan)))
            reason = ("the rendered audio jumps an octave away from the target here" if abs(abs(off) - 1200) < 100
                      else f"the rendered audio sits {abs(off):.0f} c {'sharp' if off > 0 else 'flat'} of the target here")
            add("stray", "check", a, b + 1, reason)

    levels = []
    for a, b in regions:
        i0, i1 = max(0, int(a * SR)), min(len(out), int(b * SR))
        if i1 <= i0:
            continue
        rendered, sung_audio = np.abs(out[i0:i1]), np.abs(take[i0:i1])
        peak_db = 20 * np.log10(max(float(rendered.max()), 1e-9))
        take_db = 20 * np.log10(max(float(sung_audio.max()), 1e-9))
        levels.append({"start": round(a, 2), "end": round(b, 2), "peak_db": round(peak_db, 1),
                       "take_peak_db": round(take_db, 1)})
        at = int((i0 + int(np.argmax(rendered))) / SR * fs)
        if peak_db > rv["clip_dbfs"]:
            add("clip", "likely", at - 5, at + 5, f"peaks at {peak_db:+.1f} dBFS, which clips in the exported WAV")
        elif peak_db - take_db >= rv["peak_rise_db"]:
            add("peak", "check", at - 5, at + 5, f"peaks {peak_db - take_db:.1f} dB above your take in this phrase")
    checks.sort(key=lambda c: c["start"])
    return checks, levels


def _prune_renders(folder, keep):
    old = sorted((f for f in folder.glob("render-*.wav") if f.name != keep), key=lambda f: f.stat().st_mtime)
    for f in old[:max(0, len(old) - (KEEP_RENDERS - 1))]:
        f.unlink(missing_ok=True)


@app.post("/api/session/{sid}/render")
def render(sid: str, req: RenderReq):
    s = SESSIONS.get(sid) or _404()
    if req.seq is not None:
        s.wanted = max(s.wanted, req.seq)
    with RENDER_LOCK:
        if req.seq is not None and req.seq < s.wanted:
            return {"superseded": True}       # the slider moved on while this request waited
        t0 = time.time()
        r = _render_full(s, req.edits)
        out, f0, merged = r["out"], r["f0"], r["regions"]
        name = f"render-{uuid.uuid4().hex[:8]}.wav"
        sf.write(s.dir / name, out, SR)
        _prune_renders(s.dir, name)
        result = {"url": f"/api/session/{sid}/audio/{name}", "plan": _clean(core.hz_to_cents(f0)),
                  "regions": merged, "timed": r["timed"], "checks": [], "levels": [], "measured": None,
                  # the take's pitch on the output timeline, so the editor can draw what moved
                  "sung": _clean(r["track"].cents) if r["timed"] else None}
        if req.review and merged:
            cfg = core.load_config()
            measured = _measure(out, merged, cfg, len(s.an.track.f0))
            result["checks"], result["levels"] = _review(s, req.edits, out, f0, merged, measured,
                                                         track=r["track"], take=r["base"])
            result["measured"] = _clean(measured)
        result["render_s"] = round(time.time() - t0, 2)
    return result


class ExportReq(RenderReq):
    folder: str | None = None       # optional folder to also save into (e.g. your DAW project's Audio folder)
    name: str | None = None


@app.post("/api/session/{sid}/export")
def export(sid: str, req: ExportReq):
    s = SESSIONS.get(sid) or _404()
    with RENDER_LOCK:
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
    kind: str                     # fix_rating | flag_wrong | problem_mark | check_dismissed | general
    rating: int | None = None     # +1 / -1
    comment: str = ""
    start: float | None = None
    end: float | None = None
    tag: str | None = None        # off_pitch | shaky | robotic | timing | missing | other
    edit: dict | None = None
    flag: dict | None = None
    check: dict | None = None       # check_dismissed: the review check the singer said sounds right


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
