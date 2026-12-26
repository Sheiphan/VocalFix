"""VocalFix local app: FastAPI server + one-page editor (vocalfix/app/static).

Start:  .venv/bin/python -m vocalfix.app          (opens http://127.0.0.1:8770 in your browser)

Everything runs on this Mac. Your files are copied into outputs/app/<session>/; the recording you open is
never changed. An edit list (regions + how to fix each) is rendered on request; export writes a new WAV.
"""
import hashlib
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
import zipfile
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

import librosa
import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator

from vocalfix import arrange, core, notetools
from vocalfix import song as songmod
from vocalfix import tracks as trackmod
from vocalfix.analysis import Analysis, analyze, lyrics
from vocalfix.analysis import flags as flagmod
from vocalfix.analysis import key as keymod
from vocalfix.analysis import notes as notesmod
from vocalfix.analysis import pitch as pitchmod
from vocalfix.analysis.notes import _dwell_centre
from vocalfix.app import handoff
from vocalfix.cover import align as alignmod
from vocalfix.cover import transfer
from vocalfix.cover import separate
from vocalfix.curve import target as targetmod
from vocalfix.render import hifigan_engine, splice, stretch, td_psola
from vocalfix.render import shift as shiftmod

warnings.filterwarnings("ignore")
SR = 44100
APP_DIR = core.DATA_DIR / "app"
STATIC = Path(__file__).parent / "static"
FEEDBACK = APP_DIR / "feedback.jsonl"
LAST_SESSION = APP_DIR / "last-session.json"
SESSIONS = {}
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
RENDERERS = {"hifigan": hifigan_engine.render_window, "td-psola": td_psola.render_window}
RENDER_LOCK = threading.Lock()              # one render at a time: the models are shared and not thread-safe
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
RENDER_NAME = re.compile(r"render-[0-9a-f]{8}\.wav")
BACKING_NAME = re.compile(r"backing\.(wav|mp3|flac|aiff?|m4a|ogg|aac)")
TRACK_NAME = re.compile(r"track-[0-9a-f]{12}\.wav")
KEEP_RENDERS = 4                            # recent preview files kept so a slow client can still fetch them
SourceMode = Literal["vocal", "percussive", "complex"]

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
    def __init__(self, sid, folder, take_name, source="vocal"):
        self.sid, self.dir, self.take_name = sid, folder, take_name
        self.source = source
        self.take = self.an = None
        self.wide = None                    # both channels of a stereo percussion or mixed recording; take is their mono mix
        self.shifted = {}                   # retuned stretches already worked out, by what was asked for
        self.hit_pitches = {}               # (start, end) of a hit -> the note it rings at
        self.orig = self.tr_or = self.orig_notes = self.mapping = self.sync = None
        self.orig_name = None
        self.cover_f0 = {}
        self.wanted = 0                     # newest render request number seen (older queued ones are skipped)
        self.onsets = []                    # consonant and note attacks (s), where timing anchors snap
        self.raw_f0 = None                  # detected pitch before octave overrides
        self.auto_notes = self.auto_key = None      # the analysis as detected, for Reset
        self.events = []                    # sibilants and breaths
        self.auto_events = []
        self.beats = None                   # {"tempo", "beats"} found in the backing track
        self.settings = {}                  # detection settings changed from the defaults
        self.song = deepcopy(songmod.DEFAULT)       # tempo, meter and chords as the singer set them
        self.steps = []                     # what lengthened, shortened or stretched the take since it was recorded
        self.raw_length = 0.0               # seconds of the recording itself

    @property
    def sound(self):
        """What edits work on: both channels when there are two."""
        return self.take if self.wide is None else self.wide


# ---------------------------------------------------------------- analysis
def _cover_setup(s, cfg):
    s.tr_or = pitchmod.track(s.orig, SR, cfg)
    s.orig_notes = notesmod.extract(s.orig, SR, s.tr_or, cfg)
    s.mapping, lag0 = alignmod.align(s.take, s.an.track, s.orig, s.tr_or, SR)
    s.sync = alignmod.syllables(s.take, s.orig, lag0, len(s.an.track.f0), SR)
    my = s.an.track.cents
    orig_w = alignmod.warp(s.tr_or.cents, s.mapping)
    shift, shifts = transfer.octave_shift(my, orig_w), transfer.octave_shifts(my, orig_w)
    # original's notes in MY time, and how far I am from each
    notes_mine, s.cover_errors = [], []
    for nt in s.orig_notes:
        if not np.isfinite(nt.centre):
            continue
        a = int(np.searchsorted(s.mapping, nt.start * 100))
        b = int(np.searchsorted(s.mapping, nt.end * 100))
        if b <= a:
            continue
        here = float(np.median(shifts[a:b])) if a < len(shifts) else shift
        notes_mine.append({"start": a / 100, "end": b / 100, "centre": nt.centre + here})
        if nt.end - nt.start < 0.12:
            continue
        fr = np.arange(a + 4, max(a + 5, b - 3))
        c = my[fr[fr < len(my)]]
        c = c[np.isfinite(c)]
        if len(c) < 5:
            continue
        d = _dwell_centre(c) - (nt.centre + here)
        d = ((d + 600) % 1200) - 600      # a pitch-tracker octave slip is not a wrong note
        s.cover_errors.append((a / 100, b / 100, float(d), nt.centre + here))
    return {"name": s.orig_name, "duration": len(s.orig) / SR, "lag_ms": int(lag0 * 10), "octave_shift_c": int(shift),
            "octave_changes": bool((shifts != shift).any()), "pitch_warped": _clean(orig_w + shifts), "mapping": [round(float(m), 1) for m in s.mapping],
            "notes": notes_mine, "flags": _cover_flags(s)}


def _cover_flags(s):
    """Notes that miss the original by more than the singer's off-pitch setting allows (30 c by default)."""
    limit = 30 * Settings(**s.settings).off_pitch / 25
    flags, usual = [], 0
    for k, (start, end, d, centre) in enumerate(s.cover_errors):
        name = f"c{1000 + k}"                   # found only with a stricter setting
        if abs(d) >= 30:                        # saved fixes know these issues by their place among the usual ones
            name, usual = f"c{usual:03d}", usual + 1
        if abs(d) >= limit and end > start:     # nothing is left of a note that was cut out
            flags.append({"id": name, "kind": "off_original", "start": start, "end": end,
                          "severity": "likely" if abs(d) >= limit * 5 / 3 else "check",
                          "reason": f"{abs(d):.0f} c {'sharp' if d > 0 else 'flat'} of the original's {_note_name(centre)}"})
    return flags


def _notes_json(s):
    level = notetools.levels(s.take, s.an.notes)
    rings = _hit_pitches(s) if s.source == "percussive" else {}
    out = []
    for k, n in enumerate(s.an.notes):
        i = notetools.uid(n, k)
        out.append({"i": i, "start": n.start, "end": n.end, "centre": n.centre if np.isfinite(n.centre) else None,
                    "target": n.target if np.isfinite(n.target) else None, "flags": n.flags,
                    "has_vibrato": bool(n.has_vibrato), "level": level.get(i), "glide": n.glide,
                    "onset": notetools.musical_onset(n, s.raw_f0, s.take), "onset_set": n.onset is not None,
                    "octave": n.octave, "edited": n.edited, "midi": n.midi_game, **({"rings": rings[i]} if rings else {})})
    return out


def _hit_pitches(s):
    """The note each hit rings at, in cents, by uid. None for hits without a clear pitch."""
    out = {}
    for i, n in notetools.by_uid(s.an.notes).items():
        at = (round(n.start, 4), round(n.end, 4))
        if at not in s.hit_pitches:
            s.hit_pitches[at] = shiftmod.hit_pitch(s.take, n.start, n.end)
        out[i] = s.hit_pitches[at]
    return out


def _session_json(s):
    an = s.an
    mn, mx = _peaks(s.take, int(SR * 0.01))
    d = {"sid": s.sid, "take_name": s.take_name, "source": s.source, "duration": len(s.take) / SR, "sr": SR,
         "channels": 1 if s.wide is None else 2,
         "peaks": {"hop_s": 0.01, "min": mn, "max": mx},
         "pitch": _clean(an.track.cents), "uncertain": [int(i) for i in np.where(an.track.uncertain)[0]],
         "key": {k: v for k, v in an.key.items() if k != "candidates"},
         "notes": _notes_json(s),
         "events": s.events, "song": _song_json(s), "auto_key": {k: v for k, v in (s.auto_key or an.key).items() if k != "candidates"},
         "flags": [f.to_dict() for f in an.flags],
         "settings": Settings(**s.settings).model_dump(), "key_options": keymod.options(s.auto_key or an.key)
         + keymod.scale_ideas(s.auto_notes or an.notes, s.auto_key or an.key, SCALES),
         "defaults": core.load_config()["repair"],
         "renderers": list(RENDERERS), "cover": None,
         "onsets": s.onsets, "arranged": s.steps[-1]["id"] if s.steps else None,
         "from_file": (handoff.read(s.dir) or {}).get("file")}
    if s.orig is not None:
        d["cover"] = s.cover_json
    return d


def _analyze_session(s, take_path, original_path=None):
    s.take = core.load_audio(take_path, SR)
    if s.source != "vocal" and (wide := core.load_stereo(take_path, SR)) is not None:
        s.wide = np.pad(wide, ((0, max(0, len(s.take) - len(wide))), (0, 0)))[:len(s.take)]
    s.raw_length = len(s.take) / SR
    if (s.dir / "settings.json").exists():
        s.settings = json.loads((s.dir / "settings.json").read_text())
    cfg = _cfg(s)
    s.onsets = _onsets(s.take)
    s.an = analyze(s.take, SR, cfg=cfg) if s.source == "vocal" else _timing_analysis(s)
    s.raw_f0 = s.an.track.f0.copy()
    s.an.notes = [replace(n, uid=i) for i, n in enumerate(s.an.notes)]
    s.auto_notes, s.auto_key = list(s.an.notes), dict(s.an.key)
    s.events = s.auto_events = _find_events(s)
    if (s.dir / "arrange.json").exists():
        s.steps = json.loads((s.dir / "arrange.json").read_text())
    if s.steps and original_path is not None:           # the reference is lined up with the recording as it was sung
        s.orig = core.load_audio(original_path, SR)
        s.cover_json = _cover_setup(s, cfg)
    for step in s.steps:
        _replay(s, step)
    if (s.dir / "song.json").exists():
        s.song = {**s.song, **json.loads((s.dir / "song.json").read_text())}
    saved = s.dir / "assignment.json"
    if saved.exists():
        info = json.loads(saved.read_text())
        s.an.key = info["key"]
        _set_notes(s, info["notes"], cfg)
        if info.get("events") is not None:
            s.events = info["events"]
        if info.get("rekeyed"):
            _retarget(s, cfg)
    if (s.dir / "key.json").exists():                   # the key this take shares with the song's other tracks
        s.an.key = json.loads((s.dir / "key.json").read_text())
        _retarget(s, cfg)
    if original_path is not None and s.orig is None:
        s.orig = core.load_audio(original_path, SR)
        s.cover_json = _cover_setup(s, cfg)
    heard = s.dir / "take.wav"
    if not heard.exists() or sf.info(heard).channels != s.sound.ndim:       # older sessions saved a mono copy
        sf.write(heard, s.sound, SR)
    if s.orig is not None and not (s.dir / "original.wav").exists():
        sf.write(s.dir / "original.wav", s.orig, SR)


def _replay(s, step):
    """Take the whole analysis through one arrangement step."""
    tr = s.an.track
    if s.wide is not None:
        s.wide = arrange.audio(step, s.wide, s.raw_f0)
    s.take = arrange.audio(step, s.take, s.raw_f0)
    s.shifted, s.hit_pitches = {}, {}
    s.raw_f0 = arrange.frames(step, s.raw_f0, 0.0)
    s.an.track = replace(tr, times=np.arange(len(s.raw_f0)) * core.FRAME_S, f0=s.raw_f0.copy(), conf=arrange.frames(step, tr.conf, 0.0),
                         f0_swift=arrange.frames(step, tr.f0_swift, 0.0), uncertain=arrange.frames(step, tr.uncertain, False))
    s.an.duration = len(s.take) / SR
    s.onsets = [round(arrange.forward(step, t), 3) for t in s.onsets if arrange.kept(step, t)]
    s.an.notes = [replace(n, start=part[0], end=part[1], onset=None) for n in s.an.notes if (part := arrange.longest(step, n.start, n.end))]
    s.auto_notes = list(s.an.notes)
    s.events = s.auto_events = _move_events(step, s.events)
    s.an.flags = [replace(f, start=part[0], end=part[1]) for f in s.an.flags if (part := arrange.longest(step, f.start, f.end))]
    if s.orig is None:
        return
    d = s.cover_json
    s.cover_errors = [(*(arrange.longest(step, a, b) or (0.0, 0.0)), off, centre) for a, b, off, centre in s.cover_errors]
    s.mapping, s.sync = arrange.steady(step, s.mapping), arrange.steady(step, s.sync)
    warped = arrange.frames(step, np.array([np.nan if c is None else c for c in d["pitch_warped"]], dtype=float), np.nan)
    d.update(mapping=[round(float(m), 1) for m in s.mapping], pitch_warped=_clean(warped), flags=_cover_flags(s),
             notes=[{**n, "start": part[0], "end": part[1]} for n in d["notes"] if (part := arrange.longest(step, n["start"], n["end"]))])


def _move_events(step, events):
    return [{**e, "start": round(part[0], 3), "end": round(part[1], 3)} for e in events if (part := arrange.span(step, e["start"], e["end"]))]


def _cfg(s):
    """The analysis settings with this session's own on top."""
    cfg, own = core.load_config(), Settings(**s.settings)
    if not s.settings:
        return cfg
    cfg["flags"].update(off_pitch_check_c=own.off_pitch, off_pitch_likely_c=1.6 * own.off_pitch, shaky_sd_c=own.shaky,
                        wobble_extent_c=own.shaky / 0.6, drift_c=own.drift, late_landing_s=own.late / 1000)
    return cfg


def _find_events(s):
    if s.source != "vocal":
        return []
    own = Settings(**s.settings)
    return notetools.unvoiced_events(s.take, s.raw_f0, own.sibilants, own.breaths)


def _set_notes(s, spec, cfg):
    s.an.track = replace(s.an.track, f0=notetools.retrack(s.raw_f0, spec))
    offset = s.an.key["offset"] if cfg["key"].get("respect_tuning_offset") else 0.0
    s.an.notes = notetools.rebuild(spec, s.auto_notes, s.an.track, s.an.key, cfg, offset)


def _retarget(s, cfg):
    """Judge the notes against the session's current key. Issues that are still there keep their ids, so the
    fixes already made for them still count."""
    old = s.an.flags
    s.an.notes = [replace(n, flags=[]) for n in s.an.notes]
    fresh = flagmod.flag_take(s.an.notes, s.an.track, s.an.key, cfg)
    used, next_id = set(), 1 + max((int(f.id[1:]) for f in old if f.id[1:].isdigit()), default=-1)
    for f in fresh:
        was = next((o for o in old if o.kind == f.kind and o.id not in used and o.start < f.end and o.end > f.start), None)
        f.id = was.id if was else f"f{next_id:03d}"
        next_id += was is None
        used.add(f.id)
    s.an.flags = sorted(fresh, key=lambda f: f.start)


def _onsets(y):
    """Attack times (spectral flux peaks), so a timing anchor can land on the start of a consonant or note."""
    y22 = librosa.resample(np.asarray(y, dtype=np.float32), orig_sr=SR, target_sr=22050)
    t = librosa.onset.onset_detect(y=y22, sr=22050, hop_length=220, backtrack=True, units="time")
    return [round(float(v), 3) for v in t]


def _timing_analysis(s):
    """Analyze rhythmic events without assigning a fundamental frequency to the recording."""
    duration = len(s.take) / SR
    n = max(1, int(np.ceil(duration / core.FRAME_S)))
    silent = np.zeros(n)
    track = pitchmod.PitchTrack(np.arange(n) * core.FRAME_S, silent, silent, silent, np.zeros(n, dtype=bool))
    notes = []
    if s.source == "percussive":
        hop = int(SR * core.FRAME_S)
        frames = np.pad(s.take, (0, n * hop - len(s.take))).reshape(n, hop)
        rms = np.sqrt(np.mean(frames ** 2, axis=1))
        active = np.flatnonzero(rms > max(float(rms.max()) * .015, 1e-5))
        if len(active):
            starts = []
            for at in sorted({int(active[0]), *(round(t / core.FRAME_S) for t in s.onsets)}):
                if not starts or (at - starts[-1]) * core.FRAME_S >= notetools.MIN_NOTE_S:
                    starts.append(at)
            for a, b in zip(starts, [*starts[1:], n]):
                audible = np.flatnonzero(rms[a:b] > max(float(rms[a:b].max(initial=0)) * .025, 1e-5))
                if len(audible):
                    start = a * core.FRAME_S
                    end = min(duration, (a + audible[-1] + 1) * core.FRAME_S)
                    end = min(b * core.FRAME_S, duration, max(end, start + notetools.MIN_NOTE_S))
                    if end > start:
                        notes.append(notesmod.Note(start, end, 0))
    return Analysis(SR, duration, track, notes, keymod.detect([], "chromatic"), [])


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
    if len(beats) >= 8:                          # the tracker only knows rough tempos: the beats it found are more exact
        gaps = np.diff(beats)
        steady = gaps[np.abs(gaps - np.median(gaps)) < 0.15 * np.median(gaps)]
        tempo = 60 / steady.mean()
    return {"tempo": round(float(np.atleast_1d(tempo)[0]), 1), "beats": [round(float(b), 3) for b in beats]}


def _save_json(path, value):
    temp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(value), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@app.post("/api/session")
async def new_session(take: UploadFile = File(...), original: UploadFile | None = File(None),
                      separate_reference: bool = Form(False), source: Annotated[SourceMode, Form()] = "vocal"):
    if source != "vocal" and (original is not None or separate_reference):
        raise HTTPException(400, "Reference vocals require Vocal analysis.")
    sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    folder = APP_DIR / sid
    folder.mkdir(parents=True, exist_ok=True)
    s = Session(sid, folder, take.filename, source)
    try:
        p = folder / ("input-take" + Path(take.filename).suffix.lower())
        p.write_bytes(await take.read())
        q = None
        t0 = time.time()
        if original is not None and original.filename:
            q = folder / ("input-reference" + Path(original.filename).suffix.lower())
            q.write_bytes(await original.read())
            s.orig_name = original.filename
            if separate_reference:
                separated = folder / "reference-vocals.wav"
                separate.extract_vocals(q, separated)
                q = separated
        elif separate_reference:
            raise ValueError("Choose a reference song to separate.")
        _analyze_session(s, p, q)
        _save_json(folder / "session.json", {
            "take_name": s.take_name, "take_path": p.name, "reference_name": s.orig_name, "source": source,
            "reference_path": q.name if q else None, "duration": round(len(s.take) / SR, 2) if s.take is not None else None,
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
    if not s or not (name in ("take.wav", "original.wav", "render.wav") or RENDER_NAME.fullmatch(name) or TRACK_NAME.fullmatch(name)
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
        for folder, other in _others(sid):
            _share_backing(s.dir, info, folder, other)
    return {"saved": name is not None, "song": _song_json(s)}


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


ToneDb = Annotated[float, Field(ge=-24, le=24)]


class NoteShape(BaseModel):
    """One note's own settings. The defaults leave it as sung."""
    pitch: float = Field(0, ge=-2400, le=2400)          # cents on top of any other pitch fix
    vibrato: float = Field(1, ge=-1, le=3)              # fast modulation; negative inverts it
    drift: float = Field(1, ge=-1, le=3)
    entry: float = Field(1, ge=0, le=2)
    exit: float = Field(1, ge=0, le=2)
    gain_db: float = Field(0, ge=-36, le=18)
    mute: bool = False
    fade_in: float = Field(0, ge=0, le=5)               # seconds
    fade_out: float = Field(0, ge=0, le=5)
    fade_curve: float = Field(0, ge=-1, le=1)           # -1 fast start, 0 straight, 1 slow start
    sibilant_db: float = Field(0, ge=-36, le=12)
    breath_db: float = Field(0, ge=-60, le=12)
    formant: float = Field(0, ge=-1200, le=1200)        # cents
    dt_start: float = Field(0, ge=-5, le=5)             # seconds the start and end move
    dt_end: float = Field(0, ge=-5, le=5)
    attack: float = Field(1, ge=0.5, le=2)              # above 1 reaches the body of the note sooner
    eq_1: ToneDb = 0                                    # dB around 80 Hz, then an octave higher each up to 10 kHz
    eq_2: ToneDb = 0
    eq_3: ToneDb = 0
    eq_4: ToneDb = 0
    eq_5: ToneDb = 0
    eq_6: ToneDb = 0
    eq_7: ToneDb = 0
    eq_8: ToneDb = 0
    over_1: ToneDb = 0                                  # dB for the fundamental, then each overtone
    over_2: ToneDb = 0
    over_3: ToneDb = 0
    over_4: ToneDb = 0
    over_5: ToneDb = 0
    over_6: ToneDb = 0
    over_7: ToneDb = 0
    over_8: ToneDb = 0
    over_9: ToneDb = 0                                  # everything above the eighth


class Clip(BaseModel):
    """A copied stretch of the edited take, placed somewhere else over what was there."""
    id: str
    start: float = Field(ge=0)                          # source time, so it follows later fixes to the original
    end: float = Field(ge=0)
    at: float = Field(ge=0)                             # where it starts, as heard
    pitch: float = Field(0, ge=-2400, le=2400)          # cents


class Centering(BaseModel):
    notes: list[int]                # eligible source note indices, saved with the preview
    selection: list[int] | None = None  # original note selection, including any notes skipped by the pass
    grid: Literal["chromatic", "key", "chord"] = "chromatic"
    tuning: Literal["a440", "take"] = "a440"
    include_edited: bool = False    # also centre notes that already have a pitch fix, on top of that fix
    prioritize: bool = False        # at low amounts, correct larger errors more than small ones


class Edit(BaseModel):
    id: str
    start: float
    end: float
    method: str = "auto"            # auto | original | manual | curve | center | timing | notes | paste
    strength: float = 0.8
    humanize: float = 1.0
    transition_ms: float = 90
    fix_landing: bool = False
    vibrato: float = 1.0            # expression, 1 = as sung: scale my vibrato (0..1.5)
    drift: float = 1.0              # keep this much slow drift in the body of each note (0..1)
    entry: float = 1.0              # keep this much of the scoop into each note (0..1)
    exit: float = 1.0               # keep this much of the fall at the end of each note (0..1)
    cover_mode: str = "notes"       # notes | curve (method=original)
    targets: dict[str, float] = {}  # manual: note index -> target cents
    note_scope: list[int] | None = None  # manual group: apply only to these notes
    centering: Centering | None = None
    clips: list[Clip] = []               # paste: later clips cover earlier ones
    shapes: dict[str, NoteShape] = {}    # notes: note id -> its own settings
    curves: list[list[tuple[float, float]]] = []   # curve: drawn lines, each a list of (seconds, cents) points
    curve_bounds: list[tuple[float, float] | None] | None = None  # optional source note bounds per curve
    engine: Literal["hifigan", "td-psola"] = "hifigan"
    covers: list[str] = []          # other issue ids this fix also handles (a batch merges overlapping issues)
    spots: list[Spot] = []          # short stretches with their own strength ("Lower strength here")
    anchors: list[tuple[float, float]] = []   # timing: (sung time, wanted time) pairs; start and end hold still
    transpose: float = Field(0, ge=-2400, le=2400)      # transpose: cents to move everything in the range (percussion and mixes)
    timing: float = 1.0             # timing strength: how far each anchor moves toward its wanted time (0..1)

    @field_validator("engine", mode="before")
    @classmethod
    def _retired_engine(cls, value):
        return "hifigan" if value == "soulx" else value     # fixes saved while SoulX was offered still open


class RenderReq(BaseModel):
    edits: list[Edit]
    review: bool = False            # also measure the rendered pitch and run the advisory checks
    seq: int | None = None          # client request number: a newer request makes queued older ones moot


class SaveReq(RenderReq):
    protected: list[dict] = []      # phrases that batch passes leave alone: {start, end}


@app.get("/api/desktop/latest")
def latest_desktop_session():
    return json.loads(LAST_SESSION.read_text()) if LAST_SESSION.exists() else None


@app.post("/api/desktop/resume")
def resume_desktop_session():
    latest = latest_desktop_session()
    if not latest:
        raise HTTPException(404, "There is no previous session to reopen.")
    return open_session(latest["sid"])


class FileReq(BaseModel):
    path: str


@app.post("/api/desktop/open-file")
async def open_file(req: FileReq):
    """Open a clip another program handed over. A clip opened before, or one sent back earlier, comes back with its fixes."""
    path = Path(req.path).expanduser()
    if not path.is_file():
        raise HTTPException(404, f"There is no file at {path}")
    try:
        known = await run_in_threadpool(handoff.session_of, APP_DIR, path)
        if known:
            return await run_in_threadpool(open_session, known)
        with path.open("rb") as f:
            made = json.loads((await new_session(take=UploadFile(f, filename=path.name), original=None, separate_reference=False, source="vocal")).body)
        handoff.remember(APP_DIR / made["sid"], path)
    except OSError as error:
        raise HTTPException(400, f"Could not read {path}: {error.strerror or error}") from error
    return {**made, "from_file": handoff.read(APP_DIR / made["sid"])["file"]}


class SendReq(RenderReq):
    loose: bool = False             # a take without a known place may go to the VocalFix folder in Music


@app.post("/api/session/{sid}/send-back")
def send_back(sid: str, req: SendReq):
    """Save the fixed take as a file to put in a DAW, beside the file it was opened from."""
    s = SESSIONS.get(sid) or _404()
    take = s.dir / _saved(sid)[1]["take_path"]
    with RENDER_LOCK:
        out = _render_full(s, req.edits)["out"]
    try:
        return handoff.send(s.dir, out, SR, take, s.take_name, req.loose)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


def _saved(sid):
    """Folder and details of a saved session. The id must be one of ours, so it can't point anywhere else."""
    folder = APP_DIR / sid
    if not SESSION_ID.fullmatch(sid) or not (folder / "session.json").is_file():
        raise HTTPException(404, "That session is no longer on this device.")
    return folder, json.loads((folder / "session.json").read_text())


@app.get("/api/sessions")
def list_sessions():
    """Saved sessions, most recently changed first."""
    out, projects = [], {}
    for info_path in APP_DIR.glob("*/session.json"):
        folder = info_path.parent
        if not SESSION_ID.fullmatch(folder.name):
            continue
        try:
            info = json.loads(info_path.read_text())
            if takes.hidden(info):
                continue                                # a version on the takes stage that nobody has kept
            accepted = folder / "accepted.json"
            fixes = len(json.loads(accepted.read_text())) if accepted.exists() else 0
            project = info.get("project") and projects.setdefault(info["project"], _project_of(folder.name))
            if project and project["tracks"][0]["sid"] != folder.name:
                continue                                # a song with several tracks is listed once, by its lead
            saved = [f.stat().st_mtime for f in (info_path, accepted, folder / "assignment.json") if f.exists()]
            out.append({"sid": folder.name, "title": info.get("title") or info["take_name"], "take_name": info["take_name"],
                        "reference_name": info.get("reference_name"), "backing_name": info.get("backing_name"),
                        "duration": info.get("duration"), "fixes": fixes, "tracks": len(project["tracks"]) if project else 1, "changed": max(saved)})
        except (OSError, ValueError, KeyError):
            continue                                    # a half-written session must not hide the others
    return sorted(out, key=lambda item: -item["changed"])


class TitleReq(BaseModel):
    title: str = Field(max_length=120)


@app.post("/api/sessions/{sid}/title")
def rename_session(sid: str, req: TitleReq):
    folder, info = _saved(sid)
    info["title"] = req.title.strip() or None
    _save_json(folder / "session.json", info)
    return {"title": info["title"] or info["take_name"]}


def _load(sid):
    """The session ready to work on. Analysis takes the render lock, because the models are shared."""
    folder, info = _saved(sid)
    with RENDER_LOCK:
        s = SESSIONS.get(sid)
        if s is None:
            try:
                s = Session(sid, folder, info["take_name"], info.get("source", "vocal"))
                s.orig_name = info["reference_name"]
                reference = folder / info["reference_path"] if info["reference_path"] else None
                _analyze_session(s, folder / info["take_path"], reference)
            except Exception as error:  # noqa: BLE001
                raise HTTPException(400, f"Could not reopen the session: {error}") from error
            SESSIONS[sid] = s
    return s


@app.post("/api/sessions/{sid}/open")
def open_session(sid: str):
    folder, saved = _saved(sid)
    s = _load(sid)
    s.wanted = 0            # a reloaded page numbers its requests from the start again
    edits_path = folder / "accepted.json"
    edits = [Edit(**e).model_dump() for e in json.loads(edits_path.read_text())] if edits_path.exists() else []
    protected_path = folder / "protected.json"
    protected = json.loads(protected_path.read_text()) if protected_path.exists() else []
    info = json.loads((folder / "session.json").read_text())
    backing = None
    if info.get("backing_path") and (folder / info["backing_path"]).exists():
        if s.beats is None:
            s.beats = info.get("backing_beats") or _beats(folder / info["backing_path"], len(s.take) / SR)
        backing = {"name": info["backing_name"], "url": f"/api/session/{sid}/audio/{info['backing_path']}"}
    if not takes.hidden(saved):
        _save_json(LAST_SESSION, {"sid": sid, "take_name": saved["take_name"]})
    return {**_session_json(s), "edits": edits, "protected": protected, "backing": backing,
            "project": _project_of(sid)}


PACKAGED = re.compile(r"(session|key|assignment|song|settings|accepted|protected|arrange|chain)\.json|(input-take|input-reference)\.\w{1,5}"
                      r"|reference-vocals\.wav|backing\.\w{1,5}")
MAX_PACKAGE = 4 << 30


@app.get("/api/sessions/{sid}/package")
def package_session(sid: str):
    """The whole session as one file, to keep or to open on another computer. A song brings all its tracks."""
    folder, info = _saved(sid)
    exports = folder / "exports"
    exports.mkdir(exist_ok=True)
    project = _project_of(sid)
    title = info.get("title") or Path(info["take_name"]).stem
    name = re.sub(r'[/:\\]', "-", title)[:100] + f" ({'song' if project else 'session'}).zip"
    with zipfile.ZipFile(exports / name, "w", zipfile.ZIP_STORED) as z:
        def put(source, inside=""):
            for f in sorted(source.iterdir()):
                if f.is_file() and PACKAGED.fullmatch(f.name):
                    z.write(f, inside + f.name)
        if not project:
            put(folder)
        else:
            z.writestr("song/tracks.json", json.dumps({"open": [t["sid"] for t in project["tracks"]].index(sid),
                                                       "tracks": [{k: v for k, v in t.items() if k != "sid"} for t in project["tracks"]]}))
            for k, t in enumerate(project["tracks"]):
                put(APP_DIR / t["sid"], f"track{k}/")
    return FileResponse(exports / name, media_type="application/zip", filename=name)


def _unpack(z, inside, folder):
    """One session out of a session file. Only the files a session is made of are taken out."""
    folder.mkdir(parents=True)
    for item in z.infolist():
        name = item.filename[len(inside):]
        if item.filename.startswith(inside) and PACKAGED.fullmatch(name):
            with z.open(item) as src, (folder / name).open("wb") as dst:
                shutil.copyfileobj(src, dst)
    info = json.loads((folder / "session.json").read_text())
    for field in ("take_path", "reference_path", "backing_path"):
        path = info.get(field)
        if path is None and field != "take_path":
            continue
        if not PACKAGED.fullmatch(str(path)) or not (folder / path).is_file():
            raise ValueError("some of its audio is missing")
    info["take_name"] = Path(str(info["take_name"])).name
    info.pop("project", None)                           # songs get a new id with their new sessions
    info.pop("stage", None)
    info.setdefault("reference_name", None)
    info.setdefault("reference_path", None)
    _save_json(folder / "session.json", info)
    for name in ("accepted.json", "protected.json", "arrange.json"):
        if (folder / name).exists() and not isinstance(json.loads((folder / name).read_text()), list):
            raise ValueError("its fixes are damaged")


@app.post("/api/sessions/import")
def import_session(file: UploadFile = File(...)):
    """Unpack a saved session file as a new session, or a saved song as one session for each of its tracks."""
    stamp = time.strftime("%Y%m%d-%H%M%S-")
    made, pid = [], None
    try:
        with zipfile.ZipFile(file.file) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_PACKAGE:
                raise ValueError("it is too large")
            song = json.loads(z.read("song/tracks.json")) if "song/tracks.json" in z.namelist() else None
            if song and not 1 <= len(song["tracks"]) <= 32:
                raise ValueError("its tracks are damaged")
            for k in range(len(song["tracks"]) if song else 1):
                made.append(stamp + uuid.uuid4().hex[:4])
                _unpack(z, f"track{k}/" if song else "", APP_DIR / made[-1])
        if song and len(made) > 1:
            pid = uuid.uuid4().hex[:12]
            _save_project({"id": pid, "tracks": [Track(**{**t, "sid": sid}).model_dump() for t, sid in zip(song["tracks"], made)]})
            for sid in made:
                info = json.loads((APP_DIR / sid / "session.json").read_text())
                _save_json(APP_DIR / sid / "session.json", {**info, "project": pid})
        for sid in made:                                # a track that can't be opened should say so now, not later
            _load(sid)
        return open_session(made[min(max(int(song["open"]), 0), len(made) - 1)] if song else made[0])
    except Exception as error:  # noqa: BLE001 - anything wrong in the file is reported the same way
        for sid in made:
            shutil.rmtree(APP_DIR / sid, ignore_errors=True)
            SESSIONS.pop(sid, None)
        if pid:
            _project_path(pid).unlink(missing_ok=True)
        reason = (error.detail if isinstance(error, HTTPException) else
                  str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) else "it is not a VocalFix session")
        raise HTTPException(400, f"Could not open that session file: {str(reason).rstrip('.')}.") from error


@app.post("/api/session/{sid}/replace-take")
async def replace_take(sid: str, take: UploadFile = File(...)):
    """Swap the take for another version of the same recording, such as a cleaned one, and keep every fix."""
    s = SESSIONS.get(sid) or _404()
    folder, info = _saved(sid)
    fresh = folder / ("fresh-take" + Path(take.filename).suffix.lower())
    fresh.write_bytes(await take.read())
    try:
        try:
            length = len(core.load_audio(fresh, SR)) / SR
        except Exception as error:  # noqa: BLE001
            raise HTTPException(400, "That file is not audio VocalFix can read.") from error
        if abs(length - s.raw_length) > 0.1:
            raise HTTPException(400, f"That file is {length:.2f} s long and this take was recorded at {s.raw_length:.2f} s. "
                                     "Use a version of the same recording with the same length.")
        name = "input-take" + fresh.suffix
        if not PACKAGED.fullmatch(name):
            raise HTTPException(400, "Use a WAV, MP3, FLAC, AIFF or M4A file.")
        with RENDER_LOCK:
            _save_assignment(s)                         # the notes stay as they are, so fixes keep pointing at them
            backup = folder / ("previous-" + info["take_path"])
            (folder / info["take_path"]).replace(backup)
            fresh.replace(folder / name)
            (folder / "take.wav").unlink(missing_ok=True)
            was = dict(info)
            info.update(take_path=name, take_name=Path(take.filename).name)
            _save_json(folder / "session.json", info)
            SESSIONS.pop(sid)
        try:
            return open_session(sid)
        except HTTPException:
            (folder / name).unlink(missing_ok=True)
            backup.replace(folder / was["take_path"])
            (folder / "take.wav").unlink(missing_ok=True)
            _save_json(folder / "session.json", was)
            SESSIONS[sid] = s
            raise
    finally:
        fresh.unlink(missing_ok=True)


@app.post("/api/desktop/session/{sid}/save")
def save_desktop_session(sid: str, req: SaveReq):
    s = SESSIONS.get(sid) or _404()
    for name, value in (("accepted.json", [edit.model_dump() for edit in req.edits]), ("protected.json", req.protected)):
        path = s.dir / name
        if not path.exists() or path.read_text(encoding="utf-8") != json.dumps(value):      # looking at a song must not make it the newest
            _save_json(path, value)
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
        f0, _, _ = transfer.build(s.an.track, s.tr_or, s.orig_notes, s.sync if e.cover_mode == "curve" else s.mapping, cfg, mode=e.cover_mode)
        return f0
    if e.method == "curve":
        if not any(len(c) >= 2 for c in e.curves):
            raise HTTPException(400, "Draw a pitch line in this range first.")
        return targetmod.from_curves(s.an.track, e.curves, cfg, notes=s.an.notes, bounds=e.curve_bounds)
    if e.method == "manual" and e.note_scope is not None:
        notes, ranges, targets = _manual_scope(s, e)
    else:
        notes, ranges = s.an.notes, [(e.start, e.end)]
        where = notetools.position_of(notes)
        targets = {where[int(k)]: float(v) for k, v in e.targets.items() if int(k) in where} if e.method == "manual" else None
    return targetmod.build(s.an.track, notes, ranges, cfg, targets=targets,
                           fix_landing=e.fix_landing,
                           expression={"drift": e.drift, "vibrato": e.vibrato, "entry": e.entry, "exit": e.exit})


def _manual_scope(s, edit):
    known, scope = notetools.by_uid(s.an.notes), set(edit.note_scope)
    pairs = [(i, n) for i, n in known.items() if i in scope and str(i) in edit.targets]
    pairs = [(i, n) for i, n in pairs if np.isfinite(n.centre) and n.start < edit.end and n.end > edit.start]
    ranges = _merge_spans((max(n.start, edit.start), min(n.end, edit.end)) for _, n in pairs)
    return [n for _, n in pairs], ranges, {k: edit.targets[str(i)] for k, (i, _) in enumerate(pairs)}


def _curve_ranges(edit):
    ranges = []
    for index, points in enumerate(edit.curves):
        if len(points) < 2:
            continue
        start, end = min(p[0] for p in points), max(p[0] for p in points)
        bound = edit.curve_bounds[index] if index < len(edit.curve_bounds) else None
        a, b = (start - 0.03, end + 0.03) if bound is None else (max(start, bound[0]), min(end, bound[1]))
        a, b = max(edit.start, a), min(edit.end, b)
        if b > a:
            ranges.append((a, b))
    return _merge_spans(ranges)


def _engine_sections(edits, gap=0.02):
    """Assign each span to the last edit applied there, merging adjacent spans of the same engine."""
    boundaries = sorted({t for e in edits for t in (e.start, e.end)})
    sections = []
    for a, b in zip(boundaries, boundaries[1:]):
        engine = next((e.engine for e in reversed(edits) if e.start <= a < e.end), None)
        if engine is None:
            continue
        if sections and sections[-1][2] == engine and a <= sections[-1][1] + gap:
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


def _center_amount(spec, strength, error):
    """With prioritize, the exponent falls as the error grows: 50% moves a 10 c error 61% and a 60 c one 82%."""
    return strength ** (1 / (1 + abs(error) / 25)) if spec.prioritize and strength > 0 else strength


def _center_edited(s, edit, correction, owner, heard=None):
    """Centre notes that already have a fix: shift that fix's result as a whole, so its shape survives."""
    spec, strength = edit.centering, float(np.clip(edit.strength, 0, 1))
    if spec is None or not spec.include_edited or not strength:
        return np.zeros(len(correction)), []
    voiced = np.isfinite(core.hz_to_cents(s.an.track.f0))
    extra, groups, ranges, chosen = np.zeros(len(correction)), np.full(len(correction), -1), [], set(spec.notes)
    for i, note in notetools.by_uid(s.an.notes).items():
        if i not in chosen or not np.isfinite(note.centre):
            continue
        a, b = round(note.start / core.FRAME_S), min(len(correction), round(note.end / core.FRAME_S))
        mine = (owner[a:b] >= 0) & voiced[a:b]
        if mine.sum() < max(3, 0.5 * (b - a)):
            continue
        now = note.centre + float(np.median(correction[a:b][mine]))
        grid = _center_grid(s, spec, note, heard)
        error = keymod.nearest_scale_cents(now, *grid) - now
        extra[a:b] = np.where(mine, _center_amount(spec, strength, error) * error, 0)
        groups[a:b] = i
        ranges.append(edit.model_copy(update={"start": note.start, "end": note.end}))
    extra = targetmod.glide_joins(extra, voiced, groups, edit.transition_ms, keep_unedited=True,
                                  joins=notetools.joins(s.an.notes))
    return extra, ranges


def _center_grid(s, spec, note, heard=None):
    """Pitch classes, tuning offset and temperament for one note. Where there is no chord, the chord grid uses the scale."""
    middle = (note.start + note.end) / 2
    now = keymod.at(s.an.key, middle)
    pcs = range(12) if spec.grid == "chromatic" else now["scale_pcs"]
    if spec.grid == "chord":
        chord = songmod.chord_at(s.song["chords"], heard(middle) if heard else middle)
        pcs = chord["pcs"] if chord else pcs
    tuned = spec.grid != "chromatic"
    return (pcs, s.an.key["offset"] if spec.tuning == "take" else 0.0,
            now.get("bend") if tuned else None, now.get("stretch") if tuned else None)


def _center_pitch(s, edit, heard=None):
    spec = edit.centering
    if spec is None:
        raise HTTPException(400, "Choose which notes to center first.")
    strength, drift = np.clip([edit.strength, edit.drift], 0, 1)
    if strength == 0 and drift == 1:
        return s.an.track.f0, []
    chosen = set(spec.notes)
    notes = [n for i, n in notetools.by_uid(s.an.notes).items() if i in chosen]
    notes = [n for n in notes if np.isfinite(n.centre) and "uncertain" not in n.flags
             and n.start < edit.end and n.end > edit.start]
    ranges = _merge_spans((max(n.start, edit.start), min(n.end, edit.end)) for n in notes)
    if not ranges:
        return s.an.track.f0, []
    targets = {}
    for i, note in enumerate(notes):
        grid = _center_grid(s, spec, note, heard)
        nearest = keymod.nearest_scale_cents(note.centre, *grid)
        targets[i] = note.centre + _center_amount(spec, strength, nearest - note.centre) * (nearest - note.centre)
    cfg = core.load_config()
    # Put the center amount into the targets so it cannot also scale the independent drift control.
    cfg["repair"].update(strength=1.0, humanize=1.0, transition_ms=edit.transition_ms)
    f0 = targetmod.build(s.an.track, notes, ranges, cfg, targets=targets, expression={"drift": drift})
    return f0, ranges


def _pitch_layer(s, edits, sung, duration, blocked=None, heard=None):
    correction = np.zeros(len(sung))
    owner = np.full(len(sung), -1, dtype=int)
    glide = np.zeros(len(sung))
    fs = 1 / core.FRAME_S
    applied = []
    for e in sorted(edits, key=lambda e: (e.note_scope is not None, e.start)):
        start, end = max(0.0, e.start), min(e.end, duration)
        if end <= start:
            continue
        e = e.model_copy(update={"start": start, "end": end})
        if e.method == "center":
            f0, ranges = _center_pitch(s, e, heard)
        else:
            if e.method == "manual" and e.note_scope is not None:
                ranges = _manual_scope(s, e)[1]
            elif e.method == "curve" and e.curve_bounds:
                ranges = _curve_ranges(e)
            else:
                ranges = [(start, end)]
            if not ranges:
                continue
            f0 = _edit_f0(s, e)
        for a, b in ranges:
            i0, i1 = int(a * fs), min(len(sung), int(np.ceil(b * fs)))
            if i1 <= i0:
                continue
            c_new = core.hz_to_cents(f0[i0:i1])
            valid = np.isfinite(sung[i0:i1]) & np.isfinite(c_new)
            correction[i0:i1] = np.where(valid, c_new - sung[i0:i1], 0.0)
            owner[i0:i1] = len(applied)
            glide[i0:i1] = e.transition_ms
            applied.append(e if (a, b) == (start, end) else e.model_copy(update={"start": a, "end": b}))
    if blocked is not None:
        correction[blocked] = 0
        owner[blocked] = -1
        glide[blocked] = 0
    # Unedited frames stay as sung. Touching edits blend into each other
    # so both sides of the join don't briefly return to the untreated pitch.
    correction = targetmod.glide_joins(correction, np.isfinite(sung), owner, glide, keep_unedited=True,
                                        joins=notetools.joins(s.an.notes))
    return correction, owner, applied


def _note_timing(s, edits, duration):
    """Moved and resized notes as ordinary timing edits, so they share the pins' warp and its limits."""
    out = []
    for e in edits:
        try:
            spans = notetools.timing_edits(s.an.notes, e.shapes, duration, float(np.clip(e.strength, 0, 1)))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        out += [e.model_copy(update={"start": a, "end": b, "anchors": pts, "timing": 1.0}) for a, b, pts in spans]
    return out


def _finish(s, shaped, result, bp, duration):
    """Formants, tone, then levels and fades: applied to the rendered audio, on its own timeline."""
    back = (lambda t: stretch.inverse(bp, t)) if bp is not None else (lambda t: t)
    out, spans = result["out"], []
    for e in shaped:
        amount = float(np.clip(e.strength, 0, 1))
        curve = notetools.formant_curve(s.an.notes, e.shapes, duration, amount, e.transition_ms)
        if curve is not None:
            frames = np.arange(len(curve)) * core.FRAME_S
            f0 = result["f0"]
            out = notetools.shift_formants(out, lambda t: np.interp(back(t), frames, curve),
                                           lambda t: f0[np.clip((t / core.FRAME_S).astype(int), 0, len(f0) - 1)])
        tone = notetools.tone_curves(s.an.notes, e.shapes, duration, amount, e.transition_ms)
        if tone is not None:
            eq, over = tone
            pick = lambda rows: lambda t: rows[:, np.clip(np.round(back(t) / core.FRAME_S).astype(int), 0, rows.shape[1] - 1)]     # noqa: E731
            pitch_at = lambda f0: lambda t: f0[np.clip(np.round(t / core.FRAME_S).astype(int), 0, len(f0) - 1)]     # noqa: E731
            out = notetools.shape_tone(out, pick(eq), pick(over), pitch_at(result["f0"]))
            # the review compares with the take in the tone that was asked for
            result["base"] = notetools.shape_tone(result["base"], pick(eq), pick(over), pitch_at(result["track"].f0))
        env = notetools.gain_envelope(s.an.notes, e.shapes, s.events, duration, amount, e.transition_ms)
        if env is not None:
            out = notetools.apply_gain(out, env, back if bp is not None else None)
            # the review compares peaks with the take at the level that was asked for
            result["base"] = notetools.apply_gain(result["base"], env, back if bp is not None else None)
        if curve is not None or tone is not None or env is not None:
            known = notetools.by_uid(s.an.notes)
            spans += [(known[int(i)].start, known[int(i)].end) for i in e.shapes if int(i) in known]
    if bp is not None:
        spans = [tuple(round(float(stretch.forward(bp, t)), 3) for t in span) for span in spans]
    result["out"] = out
    result["regions"] = _merge_spans([*result["regions"], *spans]) if spans else result["regions"]
    return result


def _corrections(s, edits):
    """(cents to add per source frame, pitch edits in the order they apply, note-shaping edits)."""
    tr = s.an.track
    sung = core.hz_to_cents(tr.f0)
    duration = len(s.take) / SR
    local = [e for e in edits if e.method not in ("center", "timing", "notes", "paste", "transpose")]
    shaped = [e for e in edits if e.method == "notes" and e.shapes]
    centers = [e for e in edits if e.method == "center"]
    correction, owner, applied = _pitch_layer(s, local, sung, duration)
    local_ranges = applied
    if centers:
        # A macro supplies the base pitch correction. Local fixes own their usual ranges and keep their own glides.
        heard = None
        if any(e.centering and e.centering.grid == "chord" for e in centers):       # chords follow the song, not the take
            spans = _timing_spans([*edits, *_note_timing(s, shaped, duration)], duration)
            bp = stretch.time_map(spans, s.take, tr.f0, duration) if spans else None
            heard = (lambda t: float(stretch.forward(bp, t))) if bp is not None else None
        centered, _, center_ranges = _pitch_layer(s, centers, sung, duration, blocked=owner >= 0, heard=heard)
        for e in centers:
            extra, ranges = _center_edited(s, e, correction, owner, heard)
            centered = centered + extra
            center_ranges = center_ranges + ranges
        correction += centered
        applied = center_ranges + applied
    drawn = {k for k, e in enumerate(local_ranges) if e.method == "curve" or (e.method == "original" and e.cover_mode == "curve")}
    pitch_only = np.isin(owner, list(drawn)) if drawn and shaped else None
    for e in shaped:
        # A drawn line supplies the note's movement, but the whole line can still shift with the note.
        extra, ranges = notetools.shape_correction(tr, s.an.notes, e.shapes, core.load_config(),
                                                   float(np.clip(e.strength, 0, 1)), e.transition_ms, pitch_only=pitch_only)
        correction += extra
        applied = applied + [e.model_copy(update={"start": a, "end": b}) for a, b in ranges]
    return correction, applied, shaped


def _plan(s, edits):
    """Pitch change and time map without rendering any audio."""
    correction, _, shaped = _corrections(s, edits)
    duration = len(s.take) / SR
    spans = _timing_spans([*edits, *_note_timing(s, shaped, duration)], duration)
    bp = stretch.time_map(spans, s.take, s.an.track.f0, duration) if spans else None
    return np.where(np.isfinite(core.hz_to_cents(s.an.track.f0)), correction, np.nan), bp


def _retune(s, edits):
    """The take with its transposed stretches and retuned hits, before any timing moves, and the spans that changed.
    For percussion and mixed recordings, which have no voice for the renderers to follow."""
    audio, spans = s.take, []
    if s.source == "vocal":
        return audio, spans
    audio = s.sound
    duration, used = len(s.take) / SR, {}

    def moved(source, key, *args, **kw):
        used[key] = s.shifted[key] if key in s.shifted else shiftmod.shift_part(source, *args, **kw)
        return used[key]

    layers = [(max(0.0, e.start), min(duration, e.end), e.transpose) for e in edits if e.method == "transpose"]
    layers = [x for x in layers if x[1] - x[0] > 0.02]
    done = ()
    for k, (a, b, _) in enumerate(layers):             # the newest one wins where two overlap
        parts = [(a, b)]
        for c, d, _ in layers[k + 1:]:
            parts = [p for x, y in parts for p in ((x, min(y, c)), (max(x, d), y)) if p[1] - p[0] > 0.02]
        for x, y in parts:
            if abs(layers[k][2]) >= 0.5:
                done += ((x, y, layers[k][2]),)
                audio = moved(audio, done, x, y, layers[k][2], [shiftmod.attack(s.take, t, duration) for t in s.onsets])
                spans.append((x, y))
    under = lambda t: next((c for a, b, c in reversed(layers) if a <= t < b), 0.0)       # noqa: E731
    notes, own = s.an.notes, False
    for e in edits:
        for k, n in enumerate(notes) if e.method == "notes" else ():
            shape = e.shapes.get(str(notetools.uid(n, k)))
            by = float(np.clip(e.strength, 0, 1)) * shape.pitch if shape else 0.0
            if abs(by) < 0.5:
                continue
            end = min(notes[k + 1].start if k + 1 < len(notes) else duration, n.end + 0.05)
            begin = shiftmod.attack(s.take, n.start, end)
            total = under(begin) + by                   # from the recording itself, so nothing is shifted twice
            key = ("hit", begin, end, total)
            if key not in s.shifted:
                i, j = max(0, int(begin * SR) - SR // 10), min(len(s.take), int(end * SR) + SR // 10)
                s.shifted[key] = (i, shiftmod.shift_part(s.sound[i:j], begin - i / SR, end - i / SR, total,
                                                         [begin - i / SR], sharp=True, n_fft=2048))
            used[key] = i, part = s.shifted[key]
            a, b = max(0, int(round(begin * SR)) - int(0.002 * SR)), min(len(audio), int(round(end * SR)) + int(0.01 * SR))
            fade_in, fade_out = min(int(0.002 * SR), b - a), min(int(0.01 * SR), b - a)
            ramp = np.ones(b - a)
            ramp[:fade_in] = np.linspace(0, 1, fade_in)
            ramp[-fade_out:] = np.minimum(ramp[-fade_out:], np.linspace(1, 0, fade_out))
            ramp = core.across(ramp, audio)
            if not own:                                 # never write into the take or a kept result
                audio, own = np.array(audio, copy=True), True
            audio[a:b] = audio[a:b] * (1 - ramp) + part[a - i:b - i] * ramp
            spans.append((begin, end))
    s.shifted = used                                    # only what these edits need
    return audio, spans


def _render_full(s, edits):
    """Build pitch targets in source time, then warp both the take and those targets before rendering."""
    tr = s.an.track
    sung = core.hz_to_cents(tr.f0)
    duration = len(s.take) / SR
    correction, applied, shaped = _corrections(s, edits)
    f0 = np.where(correction != 0, core.cents_to_hz(sung + correction), tr.f0)
    exact_ranges = any(e.method in ("center", "notes") or e.note_scope is not None or e.curve_bounds for e in edits)
    sections = _engine_sections(applied, gap=0.0 if exact_ranges else 0.02)
    base, retuned = _retune(s, edits)
    track, timed = tr, []
    bp = None
    spans = _timing_spans([*edits, *_note_timing(s, shaped, duration)], duration)
    if spans:
        bp = stretch.time_map(spans, s.take, tr.f0, duration)
        base = stretch.warp_audio(base, bp, spans, f0=tr.f0)
        track = replace(tr, f0=stretch.warp_frames(tr.f0, bp), conf=np.zeros_like(tr.conf),
                        f0_swift=np.zeros_like(tr.f0_swift), uncertain=np.zeros_like(tr.uncertain))
        f0 = stretch.warp_frames(f0, bp)
        fw = lambda t: round(float(stretch.forward(bp, t)), 3)   # noqa: E731
        sections = [(fw(a), fw(b), engine) for a, b, engine in sections]
        applied = [e.model_copy(update={"start": fw(e.start), "end": fw(e.end)}) for e in applied]
        timed = [(pts[0][0], pts[-1][0]) for pts in spans]
    regions = [(a, b) for a, b, _ in sections]
    result = {"base": base, "track": track, "f0": f0, "rendered": regions, "timed": timed, "pitch_edits": applied, "bp": bp,
              "regions": _merge_spans(regions + timed) if timed else regions}
    if retuned:
        heard = (lambda t: float(stretch.forward(bp, t))) if bp is not None else float
        result["regions"] = _merge_spans([*result["regions"], *((round(heard(a), 3), round(heard(b), 3)) for a, b in retuned)])
    if not regions:
        result["out"] = base.copy()
        return _paste(_finish(s, shaped, result, bp, duration), edits, bp, s.source)
    windows = [(a, b, RENDERERS[engine]) for a, b, engine in sections]
    result["out"], _ = splice.repair(base, track, f0, windows, core.load_config())
    return _paste(_finish(s, shaped, result, bp, duration), edits, bp, s.source)


def _clip_spans(edits, bp, duration):
    """(clip, heard source start, heard source end, placed start, placed end) for every pasted clip."""
    heard = (lambda t: float(stretch.forward(bp, t))) if bp is not None else float
    for e in edits:
        for clip in e.clips if e.method == "paste" else ():
            a, b = heard(min(clip.start, duration)), heard(min(clip.end, duration))
            length = min(b - a, duration - clip.at)
            if length >= 0.03:
                yield clip, a, a + length, clip.at, clip.at + length


def _paste(result, edits, bp, kind="vocal", fade_s=0.012):
    """Lay copied notes over the finished take. Every clip is cut from the take before any pasting."""
    source = result["out"]
    spans = list(_clip_spans(edits, bp, len(source) / SR))
    if not spans:
        return result
    out, base, f0, track = source.copy(), result["base"].copy(), result["f0"].copy(), result["track"]
    from_f0, times = result["f0"], np.arange(len(f0)) * core.FRAME_S
    for clip, a, b, at, _ in spans:
        i0, j0 = int(round(a * SR)), int(round(at * SR))
        n = min(int(round((b - a) * SR)), len(out) - j0, len(source) - i0)
        ratio = 2 ** (clip.pitch / 1200)
        if clip.pitch and kind != "vocal":
            piece = shiftmod.shift(source[i0:i0 + n], clip.pitch, [0.0], 2048)
        elif clip.pitch:
            pad = min(i0, int(0.1 * SR)), min(len(source) - i0 - n, int(0.1 * SR))
            x0 = i0 - pad[0]
            piece = td_psola.render_window(source, times, from_f0 * ratio, x0, i0 + n + pad[1])[pad[0]:pad[0] + n]
        else:
            piece = source[i0:i0 + n]
        k = min(int(fade_s * SR), n // 2)
        w = np.ones(n)
        w[:k] = np.linspace(0, 1, k)
        w[n - k:] = np.minimum(w[n - k:], np.linspace(1, 0, k))
        w = core.across(w, out)
        out[j0:j0 + n] = out[j0:j0 + n] * (1 - w) + piece * w
        base[j0:j0 + n] = out[j0:j0 + n]
        p, q, m = round(a / core.FRAME_S), round(at / core.FRAME_S), round(n / SR / core.FRAME_S)
        m = min(m, len(f0) - q, len(from_f0) - p)
        f0[q:q + m] = from_f0[p:p + m] * ratio
    # the pasted pitch is what should be heard there, so the review measures against it
    pasted = np.where(f0 != from_f0, f0, track.f0)
    result.update(out=out, base=base, f0=f0, track=replace(track, f0=pasted),
                  regions=_merge_spans([*result["regions"], *((at, end) for *_, at, end in spans)]))
    return result


# ---------------------------------------------------------------- review after a render
# Advisory only: a deliberate scoop, a quick run or a punchy entrance can look sharp and sound right.
def _owner(edits, t):
    """The edit whose pitch is heard at time t. _render applies edits by start time, so the last one wins.
    A timing-only edit changes no pitch, so a check is never its to fix."""
    owner = None
    for e in sorted(edits, key=lambda e: (e.method != "center", e.note_scope is not None, e.start)):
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
        at = int((i0 + int(np.argmax(rendered)) // rendered[0].size) / SR * fs)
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
            measured = _measure(out, merged, core.load_config(), len(s.an.track.f0)) if s.source == "vocal" else None
            result["checks"], result["levels"] = _review(s, r["pitch_edits"], out, f0, merged, measured,
                                                         track=r["track"], take=r["base"])
            result["measured"] = _clean(measured) if measured is not None else None
        result["render_s"] = round(time.time() - t0, 2)
    return result


# ---------------------------------------------------------------- notes, key and macros
class NotesReq(RenderReq):
    op: Literal["split", "trill", "merge", "start", "end", "octave", "glide", "onset", "restore", "reset"]
    ids: list[int] = []
    at: float | None = None
    value: float | None = None
    preview: list[Edit] = []            # unaccepted edits, carried across like the accepted ones
    notes: list[dict] | None = None     # restore: the notes as the session JSON lists them


def _save_assignment(s):
    _save_json(s.dir / "assignment.json", {"notes": notetools.assignment(s.an.notes), "key": s.an.key,
                                           "rekeyed": s.an.key != s.auto_key,
                                           "events": s.events if s.events != s.auto_events else None})


def _musical_json(s):
    d = _session_json(s)
    return {**{k: d[k] for k in ("notes", "key", "flags", "pitch", "events", "settings")},
            "cover_flags": d["cover"]["flags"] if d["cover"] else None}


@app.post("/api/session/{sid}/notes")
def change_notes(sid: str, req: NotesReq):
    """Correct how the take was split into notes. Returns the new notes and the edits that follow them."""
    s = SESSIONS.get(sid) or _404()
    cfg = _cfg(s)
    with RENDER_LOCK:
        before = s.an.notes
        spec = notetools.assignment(before)
        if req.op == "reset":
            spec = notetools.assignment(s.auto_notes)
        elif req.op == "restore":
            spec = [{"uid": int(n["i"]), "start": float(n["start"]), "end": float(n["end"]), "midi": float(n["midi"]),
                     "octave": int(n["octave"]), "glide": n["glide"], "onset": n["onset"] if n.get("onset_set") else None,
                     "edited": bool(n["edited"])} for n in req.notes or []]
        else:
            if req.op in ("start", "end") and req.at is None or req.op == "octave" and req.value is None:
                raise HTTPException(400, "Say where the note should change.")
            try:
                spec = notetools.reassign(spec, req.op, req.ids, s.an.track, before, req.at, req.value)
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        _set_notes(s, spec, cfg)
        _save_assignment(s)
        groups = [[e.model_dump() for e in edits] for edits in (req.edits, req.preview)]
        if req.op != "restore":
            groups = [notetools.remap_edits(edits, before, s.an.notes) for edits in groups]
    return {**_musical_json(s), "edits": groups[0], "preview": groups[1]}


SCALES = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10], "harmonic minor": [0, 2, 3, 5, 7, 8, 11],
          "dorian": [0, 2, 3, 5, 7, 9, 10], "mixolydian": [0, 2, 4, 5, 7, 9, 10],
          "major pentatonic": [0, 2, 4, 7, 9], "minor pentatonic": [0, 3, 5, 7, 10], "blues": [0, 3, 5, 6, 7, 10],
          "chromatic": list(range(12))}


def _tuning(temperament, tonic, cents, octaves=None):
    """The tuning part of a key. A custom tuning keeps its cents, so it can be shown and restored."""
    tuning = {"temperament": temperament}
    if temperament == "custom":
        if not cents or len(cents) != 12 or not all(abs(float(c)) <= 100 for c in cents):
            raise HTTPException(400, "A custom tuning needs 12 numbers from -100 to 100, one for each step above the tonic.")
        cents = [float(c) for c in cents]
        tuning["cents"] = cents
    tuning["bend"] = keymod.bend(temperament, tonic, cents)
    if octaves is not None:
        if len(octaves) != len(keymod.A_OCTAVES) or octaves[4] != 0 or not all(abs(c) <= 100 for c in octaves):
            raise HTTPException(400, "Stretch tuning needs nine offsets from -100 to 100 cents with zero at A4.")
        if any(octaves):
            tuning["stretch"] = list(octaves)
    return tuning


class KeyReq(BaseModel):
    reset: bool = False
    restore: dict | None = None                         # undo: the key as the session JSON listed it
    tonic: int = Field(0, ge=0, le=11)
    scale: str = "major"
    steps: list[int] | None = None                      # custom scale: semitones above the tonic
    temperament: Literal["equal", "just", "pythagorean", "custom"] = "equal"
    cents: list[float] | None = Field(None, min_length=12, max_length=12)       # custom: each step above the tonic, from equal
    stretch: list[float] | None = Field(None, min_length=9, max_length=9)       # octave offsets from A0 to A8, relative to A4
    at: float | None = Field(None, ge=0)                # change key from here on instead of for the whole song
    drop: float | None = None                           # remove the key change that starts here
    reference_hz: float | None = Field(None, ge=400, le=480)    # concert A; None keeps the current tuning


@app.post("/api/session/{sid}/key")
def set_key(sid: str, req: KeyReq):
    s = SESSIONS.get(sid) or _404()
    with RENDER_LOCK:
        if req.reset:
            s.an.key = dict(s.auto_key)
        elif req.restore is not None:
            k = req.restore
            tidy = lambda k: {"name": str(k["name"]), "tonic": k["tonic"], "scale_pcs": [int(x) % 12 for x in k["scale_pcs"]],   # noqa: E731
                              **_tuning(k.get("temperament", "equal"), k["tonic"], k.get("cents"), k.get("stretch"))}
            s.an.key = {**tidy(k), "offset": float(k["offset"]), "candidates": [],
                        "changes": [{**tidy(c), "start": float(c["start"])} for c in k.get("changes") or []]}
        elif req.drop is not None:
            s.an.key = {**s.an.key, "changes": [c for c in s.an.key.get("changes") or [] if abs(c["start"] - req.drop) > 1e-3]}
        else:
            steps = SCALES.get(req.scale) if req.steps is None else sorted({x % 12 for x in req.steps})
            if not steps:
                raise HTTPException(400, "Choose at least one note for the scale.")
            offset = s.an.key["offset"]
            if req.reference_hz:
                offset = float((1200 * np.log2(req.reference_hz / 440) + 50) % 100 - 50)
            name = "chromatic" if len(steps) == 12 else f"{NAMES[req.tonic]} {req.scale if req.steps is None else 'custom'}"
            fresh = {"name": name, "tonic": req.tonic, "scale_pcs": sorted((req.tonic + x) % 12 for x in steps),
                     **_tuning(req.temperament, req.tonic, req.cents, req.stretch)}
            changes = s.an.key.get("changes") or []
            if req.at is None or req.at < 0.01:
                s.an.key = {**fresh, "offset": offset, "candidates": [], "changes": changes}
            else:                                       # the tuning of concert A belongs to the whole song
                start = round(min(req.at, len(s.take) / SR), 3)
                changes = [c for c in changes if abs(c["start"] - start) > 0.01] + [{**fresh, "start": start}]
                s.an.key = {**s.an.key, "offset": offset, "changes": sorted(changes, key=lambda c: c["start"])}
        _retarget(s, _cfg(s))
        _save_assignment(s)
        others = _others(sid)
        if others or (s.dir / "key.json").exists():
            _save_json(s.dir / "key.json", s.an.key)
        for folder, other in others:
            _share_key(s, folder, other)
    return _musical_json(s)


class Settings(BaseModel):
    off_pitch: float = Field(25, ge=10, le=60)          # cents from the scale before a note is an issue
    shaky: float = Field(18, ge=8, le=40)
    drift: float = Field(25, ge=10, le=80)
    late: float = Field(180, ge=80, le=400)             # ms to settle on the note
    sibilants: float = Field(0.5, ge=0, le=1)           # detection sensitivity
    breaths: float = Field(0.5, ge=0, le=1)


@app.post("/api/session/{sid}/settings")
def set_settings(sid: str, req: Settings):
    """Judge the take again with other thresholds. New sibilant or breath settings replace sounds marked by hand."""
    s = SESSIONS.get(sid) or _404()
    with RENDER_LOCK:
        was, s.settings = Settings(**s.settings), req.model_dump()
        _save_json(s.dir / "settings.json", s.settings)
        if (was.sibilants, was.breaths) != (req.sibilants, req.breaths):
            s.events = s.auto_events = _find_events(s)
        _retarget(s, _cfg(s))
        if s.orig is not None:
            s.cover_json["flags"] = _cover_flags(s)
        _save_assignment(s)
    return _musical_json(s)


class EventsReq(BaseModel):
    kind: Literal["sibilant", "breath", "none", "auto"] = "auto"        # auto: as detected
    start: float = 0
    end: float = 0
    restore: list[dict] | None = None                   # undo: the events as the session JSON listed them


@app.post("/api/session/{sid}/events")
def mark_events(sid: str, req: EventsReq):
    """Correct what counts as a sibilant or a breath in one stretch of the take."""
    s = SESSIONS.get(sid) or _404()
    with RENDER_LOCK:
        if req.restore is not None:
            s.events = [{"kind": str(e["kind"]), "start": float(e["start"]), "end": float(e["end"])} for e in req.restore]
        else:
            start, end = max(0.0, round(req.start, 3)), min(len(s.take) / SR, round(req.end, 3))
            if end - start < 0.01:
                raise HTTPException(400, "Select the sound to mark first.")
            s.events = notetools.mark_events(s.events, s.auto_events, req.kind, start, end)
        _save_assignment(s)
    return _musical_json(s)


# ---------------------------------------------------------------- tempo, meter and chords
class ChordSpan(BaseModel):
    start: float = Field(ge=0)
    end: float
    name: str = Field(max_length=16)


class TempoChange(BaseModel):
    bar: float = Field(ge=1, le=10000)                  # bar 3 beat 2 of 4 is 3.25
    tempo: float = Field(ge=20, le=400)
    ramp: bool = False                                  # reached gradually from the change before


class SongReq(BaseModel):
    source: Literal["backing", "tempo", "off"] = "backing"      # where the beats come from
    tempo: float = Field(120, ge=20, le=400)
    changes: list[TempoChange] = Field([], max_length=5000)     # tempo: faster or slower from these bars on
    first: float = Field(0, ge=0, le=3600)                      # tempo: where bar 1 starts (s)
    meter: int = Field(4, ge=1, le=12)                          # beats per bar
    downbeat: int = Field(0, ge=0, le=11)                       # backing: which of its first beats starts a bar
    chords: list[ChordSpan] = Field([], max_length=4000)


def _grid(s):
    return songmod.grid(s.song, s.beats, len(s.take) / SR)


def _song_json(s):
    return {**s.song, "grid": _grid(s), "found_tempo": (s.beats or {}).get("tempo"),
            "key_hint": songmod.key_hint(s.song["chords"])}


@app.post("/api/tempo-map")
async def tempo_map(file: UploadFile = File(...)):
    """Read the tempo and meter of a MIDI file, such as one exported from a DAW."""
    try:
        return notetools.read_tempo_map(await file.read(20_000_000))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post("/api/session/{sid}/song")
def set_song(sid: str, req: SongReq):
    s = SESSIONS.get(sid) or _404()
    try:
        chords = songmod.tidy([c.model_dump() for c in req.chords], _song_length(s))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    with RENDER_LOCK:
        s.song = {**req.model_dump(exclude={"chords"}), "chords": chords}
        _save_json(s.dir / "song.json", s.song)
        for folder, other in _others(sid):
            _save_json(folder / "song.json", s.song)
            if other:
                other.song = deepcopy(s.song)
    return _song_json(s)


ARRANGED = ("assignment", "accepted", "protected", "key", "song", "arrange")       # what a step changes, by file


class ArrangeReq(RenderReq):
    kind: Literal["insert", "remove", "room", "fit"]
    at: float = Field(0, ge=0)
    end: float = Field(0, ge=0)                         # remove: at..end
    beats: float | None = Field(None, gt=0, le=4000)    # insert, room: how much, by the song's tempo
    seconds: float | None = Field(None, gt=0, le=1800)
    song: SongReq | None = None                         # fit: the tempo the vocals should follow from now on
    track_only: bool = False                            # leave the song's other tracks and chords where they are
    protected: list[dict] = []


def _content_state(folder):
    return [json.loads(p.read_text()) if (p := folder / f"{name}.json").exists() else None for name in ("accepted", "assignment", "protected")]


def _write_state(folder, files):
    for name, value in files.items():
        if value is None:
            (folder / f"{name}.json").unlink(missing_ok=True)
        else:
            _save_json(folder / f"{name}.json", value)


def _heard_starts(s, edits):
    """(start, end, heard start) of every note, for deciding which side of a cut it belongs to."""
    shift = {}
    for e in edits:
        if e.method == "notes":
            shift = {i: float(np.clip(e.strength, 0, 1)) * shape.dt_start for i, shape in e.shapes.items()}
    return [(n.start, n.end, n.start + shift.get(str(i), 0)) for i, n in notetools.by_uid(s.an.notes).items()]


def _carry(step, files, notes, move_key):
    """A track's saved fixes, notes and protected phrases after a step."""
    starts = {i: n.start for i, n in notetools.by_uid(notes).items() if arrange.longest(step, n.start, n.end)}
    out = {**files}
    shift_key = lambda k: {**k, "changes": [{**c, "start": round(arrange.place(step, c["start"]), 3)} for c in k.get("changes") or ()]}     # noqa: E731
    if files["accepted"] is not None:
        out["accepted"] = [kept for e in files["accepted"] if (kept := arrange.edit(step, e, starts))]
    if files["protected"] is not None:
        out["protected"] = [{**p, "start": round(part[0], 3), "end": round(part[1], 3)} for p in files["protected"]
                            if (part := arrange.span(step, p["start"], p["end"]))]
    if files["assignment"] is not None:
        old = files["assignment"]
        moved = []
        for n in old["notes"]:
            part = arrange.longest(step, n["start"], n["end"])
            if part:
                onset = n.get("onset")
                onset = arrange.forward(step, onset) if onset is not None else None
                moved.append({**n, "start": part[0], "end": part[1], "onset": onset if onset is not None and part[0] <= onset < part[1] else None})
        out["assignment"] = {**old, "notes": moved, "key": shift_key(old["key"]) if move_key else old["key"],
                             "events": _move_events(step, old["events"]) if old.get("events") is not None else None}
    if files["key"] is not None and move_key:
        out["key"] = shift_key(files["key"])
    return out


@app.post("/api/session/{sid}/arrange")
def arrange_take(sid: str, req: ArrangeReq):
    """Make the take longer, shorter or fit another tempo. Notes, fixes, chords and the song's other tracks move with
    it. The recording itself stays as it is: the steps are kept beside it."""
    s = SESSIONS.get(sid) or _404()
    project = _project_of(sid)
    together = not (req.track_only and project) or req.kind == "fit"
    members = [_load(t["sid"]) for t in project["tracks"]] if project and together else [s]
    edits_of = {m.sid: req.edits if m is s else _accepted(m.dir) for m in members}
    duration, song = len(s.take) / SR, deepcopy(s.song)
    grid = _grid(s)
    beats, at_beat = 0.0, songmod.position(grid, req.at) if grid else 0.0
    if req.kind in ("insert", "room"):
        if req.beats and not grid:
            raise HTTPException(400, "Set the song's tempo first, or give the length in seconds.")
        start = req.at if req.kind == "insert" else duration
        rate = songmod.position(grid, start + 0.01) - songmod.position(grid, start) if grid else 0      # beats in 10 ms
        gap = req.beats * 0.01 / rate if req.beats else req.seconds
        if not gap:
            raise HTTPException(400, "Say how much time to add.")
        beats = gap * rate / 0.01
        build = (lambda m: arrange.insert(len(m.take) / SR, req.at, gap, _heard_starts(m, edits_of[m.sid]))) if req.kind == "insert" else \
                (lambda m: arrange.room(len(m.take) / SR, gap))
    elif req.kind == "remove":
        if not 0.02 <= min(req.end, duration) - req.at:
            raise HTTPException(400, "Select the part to take out first.")
        beats = -(songmod.position(grid, req.end) - at_beat) if grid else 0.0
        build = lambda m: arrange.remove(len(m.take) / SR, req.at, req.end, _heard_starts(m, edits_of[m.sid]))       # noqa: E731
    else:
        if req.song is None or req.song.source != "tempo" or not grid:
            raise HTTPException(400, "Set the song's tempo first, then the one to stretch to.")
        longest = max(len(m.take) for m in members) / SR
        old = songmod.grid(song, s.beats, longest)
        fresh = req.song.model_dump(exclude={"chords"})
        # Bar 1 keeps its place in the music: whatever comes before it stretches too.
        down = old["beats"][old["bar"]]
        was = 60 / (old["beats"][old["bar"] + 1] - down)
        fresh["first"] = round(down * was / songmod.tempo_at(fresh, -1), 6)
        count = len(old["beats"]) - old["bar"]
        new = [fresh["first"]]
        for k in range(count - 1):
            new.append(new[-1] + 60 / songmod.tempo_at(fresh, k))
        old = old["beats"][old["bar"]:]
        lead = ([0.0], [0.0]) if old[0] > 1e-6 else ([], [])
        before, after = lead[0] + old, lead[1] + new

        def build(m):
            onsets = [notetools.musical_onset(n, m.raw_f0, m.take) for n in m.an.notes]
            return arrange.fit(len(m.take) / SR, before, after, onsets, stretch.frame_kinds(m.take, m.raw_f0))
    try:
        steps = [build(m) for m in members]
        if together:
            of = max(steps, key=lambda step: step["was"])
            far = max(of["was"], req.at + 1, req.end + 1)
            if req.kind == "fit":
                song = {**fresh, "chords": song["chords"]}
            if req.kind != "room":
                whole = arrange.insert(far, req.at, gap) if req.kind == "insert" else \
                    arrange.remove(far, req.at, req.end) if req.kind == "remove" else of
                song = arrange.song({**whole, "grid": whole.get("grid") or whole["pieces"]}, song, beats, at_beat)
            song["chords"] = songmod.tidy(song["chords"], max(max(step["length"] for step in steps), 0))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    name = uuid.uuid4().hex[:10]
    with RENDER_LOCK:
        plans = []
        for m, step in zip(members, steps):
            files = {f: json.loads(p.read_text()) if (p := m.dir / f"{f}.json").exists() else None for f in ARRANGED}
            if m is s:
                files["accepted"] = [e.model_dump() for e in req.edits]
                files["protected"] = req.protected
            after_step = _carry(step, files, m.an.notes, together)
            after_step["arrange"] = [*(files["arrange"] or []), {**step, "id": name}]
            if together:
                after_step["song"] = song
            plans.append((m, step, files, after_step))
        for m, step, files, after_step in plans:
            for old in m.dir.glob("before-*.json"):     # undo reaches back through this many steps
                if old.name[7:-5] not in {x["id"] for x in (files["arrange"] or [])[-20:]}:
                    old.unlink()
            _write_state(m.dir, after_step)
            _save_json(m.dir / f"before-{name}.json", {"files": files, "after": _content_state(m.dir)})
            _reset_take(m, step["length"])
    return open_session(sid)


def _reset_take(m, length):
    """Forget what was worked out for the take at its old length."""
    (m.dir / "take.wav").unlink(missing_ok=True)
    info = json.loads((m.dir / "session.json").read_text())
    grew = length > (info.get("duration") or 0)
    _save_json(m.dir / "session.json", {**info, "duration": round(length, 2), **({"backing_beats": None} if grew else {})})
    SESSIONS.pop(m.sid, None)


@app.post("/api/session/{sid}/arrange/undo")
def undo_arrange(sid: str):
    """Take back the newest step, on every track it changed. Fixes made on another track since then are kept."""
    s = SESSIONS.get(sid) or _404()
    if not s.steps or not (s.dir / f"before-{s.steps[-1]['id']}.json").exists():
        raise HTTPException(400, "There is no change to take back.")
    name = s.steps[-1]["id"]
    project = _project_of(sid)
    members = [s]
    for t in project["tracks"] if project else ():
        if t["sid"] != sid:
            m = _load(t["sid"])
            if m.steps and m.steps[-1]["id"] == name:
                members.append(m)
            elif any(step["id"] == name for step in m.steps):
                raise HTTPException(400, f"{t['name']} was lengthened or shortened on its own after this. Undo that on {t['name']} first.")
    with RENDER_LOCK:
        for m in members:
            backup = m.dir / f"before-{name}.json"
            saved, step = json.loads(backup.read_text()) if backup.exists() else None, m.steps[-1]
            now = {f: json.loads(p.read_text()) if (p := m.dir / f"{f}.json").exists() else None for f in ARRANGED}
            if saved is None or (m is not s and _content_state(m.dir) != saved["after"]):
                files = _carry(arrange.undone(step), now, m.an.notes, False)
                files["arrange"] = now["arrange"][:-1] or None
                if saved:
                    files.update(key=saved["files"]["key"], song=saved["files"]["song"])
            else:
                files = saved["files"]
            _write_state(m.dir, files)
            backup.unlink(missing_ok=True)
            _reset_take(m, step["was"])
    return open_session(sid)


@app.post("/api/session/{sid}/chords/detect")
def detect_chords(sid: str):
    """Suggest chords from the backing track. Nothing is saved until the editor sends them back."""
    s = SESSIONS.get(sid) or _404()
    path = _backing_file(s)
    if path is None:
        raise HTTPException(400, "Add a backing track to find its chords.")
    duration, song = len(s.take) / SR, _grid(s)
    try:
        y, sr = librosa.load(path, sr=22050, mono=True, duration=duration + 1)
    except Exception as error:  # noqa: BLE001
        raise HTTPException(400, f"Could not read the backing track: {error}") from error
    return {"chords": songmod.detect(y, sr, song and song["beats"], duration)}


def _backing_file(s):
    return next((f for f in s.dir.glob("backing.*") if BACKING_NAME.fullmatch(f.name)), None)


class MacroReq(BaseModel):
    kind: Literal["level", "quantize", "vary", "harmony", "tune"]
    note: int | None = Field(None, ge=0, le=11)         # tune: the note every hit goes to, or None for its nearest semitone
    ids: list[int]
    quiet: float = Field(0.5, ge=0, le=1)
    loud: float = Field(0.5, ge=0, le=1)
    strength: float = Field(1, ge=0, le=1)
    grid: Literal["beats", "tempo", "reference", "track"] = "beats"
    track: str | None = None                            # grid=track and harmony: the track to follow
    steps: int = Field(2, ge=-7, le=7)                  # harmony: scale steps above or below it
    edits: list[Edit] = []                              # harmony, vary: the fixes already on these notes
    division: int = Field(2, ge=1, le=8)                # grid lines per beat
    tempo: float = Field(120, ge=30, le=300)
    first_beat: float = 0.0
    cents: float = Field(8, ge=0, le=50)
    ms: float = Field(12, ge=0, le=60)


@app.post("/api/session/{sid}/macro")
def macro(sid: str, req: MacroReq):
    """Settings for each chosen note. The editor merges them into its note edit, where they can be adjusted."""
    s = SESSIONS.get(sid) or _404()
    ids, notes = set(req.ids), s.an.notes
    if req.kind == "level":
        out = {i: {"gain_db": v} for i, v in notetools.leveling(s.take, notes, ids, req.quiet, req.loud).items()}
    elif req.kind == "quantize":
        duration = len(s.take) / SR
        if req.grid == "reference":
            if s.orig is None:
                raise HTTPException(400, "Add a reference vocal to follow its timing.")
            grid = None                                 # each note follows its own syllable, not the nearest note
        elif req.grid == "track":
            grid = [ev["onset"] for ev in _heard_notes(*_follow(sid, req.track))]
        else:
            if req.grid == "beats":
                song = _grid(s)
                if not song:
                    raise HTTPException(400, "Set the song's tempo, or add a backing track to find its beats.")
                beats = np.asarray(song["beats"])
            else:
                beat = 60 / req.tempo
                beats = np.arange(req.first_beat % beat, duration + beat, beat)
            at = np.arange((len(beats) - 1) * req.division + 1) / req.division
            grid = np.interp(at, np.arange(len(beats)), beats)
        onsets = {i: notetools.musical_onset(n, s.raw_f0, s.take) for i, n in notetools.by_uid(notes).items() if i in ids}
        if grid is None:
            wanted = {i: _reference_time(s, alignmod.counterpart(s.sync, t)) for i, t in onsets.items()}
            out = notetools.follow(notes, onsets, wanted, req.strength)
        else:
            out = notetools.quantize(notes, ids, grid, req.strength, onsets=onsets)
    elif req.kind == "tune":
        rings, out = _hit_pitches(s), {}
        for i in ids:
            if rings.get(i) is not None:
                near = round(rings[i] / 100) if req.note is None else req.note + 12 * round((rings[i] / 100 - req.note) / 12)
                out[i] = {"pitch": round(100 * near - rings[i], 1)}
    elif req.kind == "harmony":
        out = _harmony(s, ids, _heard_notes(*_follow(sid, req.track)), req)
    else:
        rng = np.random.default_rng()
        out = {i: {"pitch": round(float(rng.uniform(-req.cents, req.cents)), 1)} for i in ids}
        if req.ms:
            known, previous = notetools.position_of(notes), None
            for i in sorted(ids & known.keys(), key=known.get):
                k = known[i]
                d = round(float(rng.uniform(-req.ms, req.ms)) / 1000, 4)
                out[i].update(dt_start=d, dt_end=0.0 if k + 1 < len(notes) and notes[k + 1].start - notes[k].end < 0.03 else d)
                if previous is not None and known[previous] == k - 1 and notes[k].start - notes[k - 1].end < 0.03:
                    out[previous]["dt_end"] = d
                previous = i
        # On top of what the notes already have: a harmony stays a harmony.
        had = next((e.shapes for e in req.edits if e.method == "notes"), {})
        for i, change in out.items():
            if (old := had.get(str(i))) is not None:
                change.update({k: round(v + getattr(old, k), 4) for k, v in change.items()})
    return {"shapes": {str(i): v for i, v in out.items()}}


def _reference_time(s, t):
    """When the reference is t seconds in, by the take's clock: the constant offset only, so its feel survives."""
    lag = s.cover_json["lag_ms"] / 1000
    at = t + lag
    for step in s.steps:
        if not arrange.kept(step, at):
            return None
        at = arrange.forward(step, at)
    return at if 0 <= at <= len(s.take) / SR else None


class MidiReq(RenderReq):
    tempo: float | None = Field(None, ge=20, le=400)
    tempo_only: bool = False                            # just the tempo map, for lining up a DAW project


@app.post("/api/session/{sid}/midi")
def export_midi(sid: str, req: MidiReq):
    s = SESSIONS.get(sid) or _404()
    exports = s.dir / "exports"
    exports.mkdir(exist_ok=True)
    if req.tempo_only and not _grid(s):
        raise HTTPException(400, "Set the song's tempo first.")
    name = f"{Path(s.take_name).stem} ({'tempo map' if req.tempo_only else 'vocalfix'}).mid"
    data = notetools.midi_file([], grid=_grid(s), meter=s.song["meter"]) if req.tempo_only else _midi(s, req)
    (exports / name).write_bytes(data)
    return {"download": f"/api/session/{sid}/download/{quote(name, safe='')}"}


def _note_pitch(s, plan, n):
    """What a note is heard at after these changes, in cents: the middle of it, clear of the slides at its ends.
    A note's centre is where it settles, which on a sliding note can be a semitone from what the ear takes it for."""
    a, b = round(n.start / core.FRAME_S), round(n.end / core.FRAME_S)
    k = (b - a) // 4
    here = (s.an.track.cents[:len(plan)] + np.nan_to_num(plan))[a + k:b - k]
    here = here[np.isfinite(here)]
    if len(here) >= 3:
        return float(np.median(here))
    part = plan[a:b][np.isfinite(plan[a:b])]
    return float(n.centre + (np.median(part) if len(part) else 0))


def _heard_notes(s, edits):
    """The notes as they sound after these edits: [{"start", "end", "onset", "cents", "level"}] in order of time."""
    plan, bp = _plan(s, edits)
    muted = {i for e in edits if e.method == "notes" for i, shape in e.shapes.items() if shape.mute}
    level = notetools.levels(s.take, s.an.notes)
    heard = (lambda t: float(stretch.forward(bp, t))) if bp is not None else float
    events = []
    for i, n in notetools.by_uid(s.an.notes).items():
        if not np.isfinite(n.centre) or str(i) in muted:
            continue
        events.append({"i": i, "start": heard(n.start), "end": heard(n.end), "onset": heard(notetools.musical_onset(n, s.raw_f0, s.take)),
                       "cents": _note_pitch(s, plan, n), "level": level.get(i)})
    copied, original = [], list(events)
    inside = lambda ev, x, y: x <= (ev["start"] + ev["end"]) / 2 < y       # noqa: E731
    for clip, a, b, at, end in _clip_spans(edits, bp, len(s.take) / SR):
        fresh = [{**ev, "i": None, "start": max(at, ev["start"] - a + at), "end": min(end, ev["end"] - a + at),
                  "onset": max(at, ev["onset"] - a + at), "cents": ev["cents"] + clip.pitch} for ev in original if inside(ev, a, b)]
        copied = [ev for ev in copied if not inside(ev, at, end)] + fresh
        events = [ev for ev in events if not inside(ev, at, end)]
    return sorted(events + copied, key=lambda ev: ev["start"])


def _midi(s, req):
    """The edited notes as MIDI: pitch and timing as they sound after every accepted fix."""
    notes = _heard_notes(s, req.edits)
    loudest = max((n["level"] for n in notes if n["level"] is not None), default=0)
    events = [(n["start"], n["end"], int(np.clip(round((n["cents"] - s.an.key["offset"]) / 100), 0, 127)),
               int(np.clip(round(110 + 2.2 * ((n["level"] if n["level"] is not None else loudest) - loudest)), 20, 127))) for n in notes]
    if req.tempo:
        return notetools.midi_file(events, req.tempo)
    grid = _grid(s)
    return notetools.midi_file(events, grid=grid, meter=s.song["meter"] if grid else 4)


class ExportReq(RenderReq):
    start: float | None = None      # export only this stretch, on the exported take's timeline
    end: float | None = None
    folder: str | None = None       # optional folder to also save into (e.g. your DAW project's Audio folder)
    name: str | None = None
    parts: Literal["take", "mix", "stems"] = "take"     # mix: with the backing; stems: voice and breaths apart
    backing_gain: float = Field(0.6, ge=0, le=2)


def _noise_mask(s, r, edits):
    """1 where a sibilant or breath sounds in the rendered take, 0 elsewhere, with short equal-sum fades."""
    n, bp = len(r["out"]), r["bp"]
    mask = np.zeros(n)
    for e in s.events:
        a, b = ((float(stretch.forward(bp, t)) if bp is not None else t) for t in (e["start"], e["end"]))
        mask[int(a * SR):int(b * SR)] = 1
    source = mask.copy()
    for _, a, b, at, _ in _clip_spans(edits, bp, n / SR):
        i0, j0 = int(a * SR), int(at * SR)
        m = min(int((b - a) * SR), n - j0, n - i0)
        mask[j0:j0 + m] = source[i0:i0 + m]
    width = int(0.008 * SR)
    total = np.cumsum(np.r_[np.zeros(width // 2 + 1), mask, np.zeros(width - width // 2)])
    return np.clip((total[width:] - total[:-width])[:n] / width, 0, 1)


def _mix(s, vocal, gain):
    """The take over its backing track, in stereo, turned down only if the sum would clip."""
    path = _backing_file(s)
    if path is None:
        raise HTTPException(400, "Add a backing track to export a mix.")
    try:
        y, _ = librosa.load(path, sr=SR, mono=False)
    except Exception as error:  # noqa: BLE001
        raise HTTPException(400, f"Could not read the backing track: {error}") from error
    y = np.atleast_2d(y)[:2]
    y = np.repeat(y, 2, 0) if len(y) == 1 else y
    out = np.zeros((max(len(vocal), y.shape[1]), 2))
    out[:y.shape[1]] += gain * y.T
    out[:len(vocal)] += vocal if vocal.ndim == 2 else vocal[:, None]
    peak = float(np.abs(out).max(initial=0))
    return out * min(1.0, 0.98 / peak) if peak > 0 else out


@app.post("/api/session/{sid}/export")
def export(sid: str, req: ExportReq):
    s = SESSIONS.get(sid) or _404()
    with RENDER_LOCK:
        r = _render_full(s, req.edits)
        out, merged = r["out"], r["regions"]
        if req.parts == "stems":
            mask = _noise_mask(s, r, req.edits)
    if req.parts == "mix":
        out = _mix(s, out, req.backing_gain)
    elif req.parts == "stems":
        if s.source != "vocal":
            raise HTTPException(400, "Separate voice and breath files need Vocal analysis.")
        out = np.stack([out * (1 - mask), out * mask], 1)
    if req.start is not None and req.end is not None:
        out = out[max(0, int(req.start * SR)):max(0, int(req.end * SR))]
        if len(out) < SR // 100:
            raise HTTPException(400, "Select a longer range to export.")
    stem = Path(s.take_name).stem
    name = (req.name or f"{stem} (vocalfix{' mix' if req.parts == 'mix' else ''}).wav").replace("/", "-")
    if not name.lower().endswith(".wav"):
        name += ".wav"
    exports = s.dir / "exports"
    exports.mkdir(exist_ok=True)
    base = Path(name).stem
    tracks = {name: out} if req.parts != "stems" else {f"{base} voice.wav": out[:, 0], f"{base} sibilants and breaths.wav": out[:, 1]}
    for track, data in tracks.items():
        sf.write(exports / track, data, SR, subtype="PCM_24")
    if req.parts == "stems":
        name = f"{base} stems.zip"
        with zipfile.ZipFile(exports / name, "w") as z:
            for track in tracks:
                z.write(exports / track, track)
    local = exports / name
    saved = None
    if req.folder:
        dest = Path(req.folder).expanduser()
        if not dest.is_dir():
            raise HTTPException(400, f"Folder not found: {dest}")
        for track in tracks:
            target = dest / track
            k = 2
            while target.exists():                      # never overwrite anything in your project
                target = dest / f"{Path(track).stem} {k}.wav"
                k += 1
            shutil.copyfile(exports / track, target)
        saved = str(target if len(tracks) == 1 else dest)
    (s.dir / "edits.json").write_text(json.dumps([e.model_dump() for e in req.edits], indent=1))
    return {"download": f"/api/session/{sid}/download/{quote(name, safe='')}", "saved_to": saved, "local": str(local),
            "regions": merged}


@app.get("/api/session/{sid}/download/{name}")
def download(sid: str, name: str):
    s = SESSIONS.get(sid) or _404()
    f = s.dir / "exports" / Path(name).name
    if not f.exists():
        raise HTTPException(404)
    media = {".mid": "audio/midi", ".zip": "application/zip"}.get(f.suffix, "audio/wav")
    return FileResponse(f, media_type=media, filename=f.name)


# ---------------------------------------------------------------- several tracks of one song
# Each track is a session of its own. A project file lists them, lead first, with their place in the mix. The song
# (tempo, chords), the key and the backing are copied to every track whenever one of them changes.
class Track(BaseModel):
    sid: str
    name: str = Field(max_length=60)
    gain_db: float = Field(0, ge=-40, le=12)
    pan: float = Field(0, ge=-1, le=1)
    mute: bool = False
    solo: bool = False


class MixReq(BaseModel):
    tracks: list[Track] = Field(min_length=1, max_length=32)


def _project_path(pid):
    if not re.fullmatch(r"[0-9a-f]{12}", str(pid)):
        raise HTTPException(404, "That song is no longer on this device.")
    return APP_DIR / "projects" / f"{pid}.json"


def _project_of(sid):
    """{"id", "tracks"} of the song this session belongs to, or None. Tracks whose folder is gone are left out."""
    try:
        pid = json.loads((APP_DIR / sid / "session.json").read_text()).get("project")
        if not pid:
            return None
        tracks = [Track(**t).model_dump() for t in json.loads(_project_path(pid).read_text())["tracks"]]
    except (OSError, ValueError, KeyError, HTTPException):
        return None
    tracks = [t for t in tracks if SESSION_ID.fullmatch(t["sid"]) and (APP_DIR / t["sid"] / "session.json").is_file()]
    return {"id": pid, "tracks": tracks} if any(t["sid"] == sid for t in tracks) else None


def _save_project(project):
    path = _project_path(project["id"])
    path.parent.mkdir(exist_ok=True)
    _save_json(path, project)


def _others(sid):
    """(folder, open session or None) of every other track in the song."""
    project = _project_of(sid)
    return [(APP_DIR / t["sid"], SESSIONS.get(t["sid"])) for t in project["tracks"] if t["sid"] != sid] if project else []


def _song_length(s):
    """Chords reach to the end of the longest track, so saving them from a short one doesn't cut them."""
    lengths = [json.loads((folder / "session.json").read_text()).get("duration") or 0 for folder, _ in _others(s.sid)]
    return max([len(s.take) / SR, *lengths])


def _share_key(s, folder, other):
    _save_json(folder / "key.json", s.an.key)
    if other:
        other.an.key = deepcopy(s.an.key)
        _retarget(other, _cfg(other))
        _save_assignment(other)


def _share_backing(source, info, folder, other):
    for old in folder.glob("backing.*"):
        old.unlink(missing_ok=True)
    if info.get("backing_path"):
        shutil.copyfile(source / info["backing_path"], folder / info["backing_path"])
    own = json.loads((folder / "session.json").read_text())
    own.update(backing_name=info.get("backing_name"), backing_path=info.get("backing_path"), backing_beats=None)
    _save_json(folder / "session.json", own)
    if other:
        other.beats = None                              # found again for this take's length when it opens


def _accepted(folder):
    path = folder / "accepted.json"
    return [Edit(**e) for e in json.loads(path.read_text())] if path.exists() else []


def _follow(sid, track):
    """The (session, edits) of another track in the same song."""
    project = _project_of(sid)
    if not project or track == sid or not any(t["sid"] == track for t in project["tracks"]):
        raise HTTPException(400, "Choose another track of this song to follow.")
    return _load(track), _accepted(APP_DIR / track)


def _harmony(s, ids, lead, req):
    """Pitch settings that put each note a scale interval from the lead note sounding with it."""
    plain = [e.model_copy(update={"shapes": {i: shape.model_copy(update={"pitch": 0}) for i, shape in e.shapes.items()}})
             if e.method == "notes" else e for e in req.edits]
    plan, bp = _plan(s, plain)
    heard = (lambda t: float(stretch.forward(bp, t))) if bp is not None else float
    out, wanted = {}, {}
    for i, n in notetools.by_uid(s.an.notes).items():
        if i not in ids or not np.isfinite(n.centre):
            continue
        start, end = heard(n.start), heard(n.end)
        overlap = lambda ev: min(end, ev["end"]) - max(start, ev["start"])       # noqa: E731
        with_lead = max(lead, key=overlap, default=None)
        if with_lead is None or overlap(with_lead) <= 0:
            continue
        key = keymod.at(s.an.key, (n.start + n.end) / 2)
        target = trackmod.interval(with_lead["cents"], req.steps, key["scale_pcs"], s.an.key["offset"], key.get("bend"), key.get("stretch"))
        now = _note_pitch(s, plan, n)
        if abs(target - now) <= 2400:
            out[i], wanted[i] = {"pitch": round(target - now, 1)}, target
    # A short note between others is all glide and falls short of its target, so make up for what is missing.
    known = notetools.by_uid(s.an.notes)
    amount = next((e.strength for e in plain if e.method == "notes"), 1.0)
    for _ in range(2 if amount else 0):
        plan, _ = _plan(s, _shape_notes(s, plain, {str(i): v for i, v in out.items()}))
        for i, target in wanted.items():
            missing = target - _note_pitch(s, plan, known[i])
            out[i]["pitch"] = round(float(np.clip(out[i]["pitch"] + np.clip(missing, -100, 100), -2400, 2400)), 1)
    return out


def _track_audio(s):
    """The track with its accepted fixes, rendered once and kept until something about it changes."""
    while True:
        path = _track_file(s)
        if path.exists():
            return path
        with RENDER_LOCK:                               # while this waited, the track may have changed or been rendered
            current = SESSIONS.get(s.sid) is s and _track_file(s) == path
            if current and not path.exists():
                out = _render_full(s, _accepted(s.dir))["out"]
                part = path.with_suffix(".part")
                sf.write(part, out, SR, format="WAV", subtype="FLOAT")
                part.replace(path)
                # An editor may still be fetching the one before this, so only older ones go.
                for old in sorted(s.dir.glob("track-*.wav"), key=lambda f: f.stat().st_mtime)[:-2]:
                    old.unlink(missing_ok=True)
        if not current:
            s = _load(s.sid)


def _track_file(s):
    take = s.dir / "take.wav"                          # gone while its length is being changed
    state = hashlib.sha1(str(take.stat().st_mtime_ns if take.exists() else 0).encode())
    for name in ("accepted", "assignment", "key", "song"):
        path = s.dir / f"{name}.json"
        state.update(name.encode() + (path.read_bytes() if path.exists() else b""))
    return s.dir / f"track-{state.hexdigest()[:12]}.wav"


@app.post("/api/session/{sid}/tracks")
async def add_track(sid: str, take: UploadFile | None = File(None), name: str = Form("Track", max_length=60), line_up: bool = Form(False)):
    """Add a take of the same song. Without a file, copy this track with its fixes, as the start of a harmony."""
    s = SESSIONS.get(sid) or _404()
    folder, info = _saved(sid)
    fresh = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    target = APP_DIR / fresh
    target.mkdir(parents=True)
    note = None
    try:
        own = {"reference_name": None, "reference_path": None}
        if take is not None and take.filename:
            path = "input-take" + Path(take.filename).suffix.lower()
            if not PACKAGED.fullmatch(path):
                raise HTTPException(400, "Use a WAV, MP3, FLAC, AIFF or M4A file.")
            (target / path).write_bytes(await take.read())
            try:
                audio = core.load_audio(target / path, SR)
            except Exception as error:  # noqa: BLE001
                raise HTTPException(400, "That file is not audio VocalFix can read.") from error
            if line_up:
                project = _project_of(sid)
                lead = _load(project["tracks"][0]["sid"]) if project else s
                lag = trackmod.find_lag(audio, lead.take, SR)
                if lag is None:
                    note = "It could not be lined up with the lead automatically, so it starts where the file starts."
                elif abs(lag) >= 0.15:                  # closer than that is the singer's timing, not the file's
                    audio = trackmod.shift_start(audio, SR, lag)
                    (target / path).unlink()
                    path = "input-take.wav"
                    sf.write(target / path, audio, SR, subtype="PCM_24")
                    note = f"Moved {abs(lag):.2f} s {'earlier' if lag > 0 else 'later'} to line up with the lead."
            own.update(take_name=Path(take.filename).name, take_path=path, duration=round(len(audio) / SR, 2))
        else:
            _save_assignment(s)
            for f in folder.iterdir():
                if re.fullmatch(r"(assignment|accepted|protected|settings|arrange)\.json", f.name) or f.name == info["take_path"]:
                    shutil.copyfile(f, target / f.name)
            own.update(take_name=info["take_name"], take_path=info["take_path"], duration=round(len(s.take) / SR, 2))
            if info.get("reference_path") and any(e.method == "original" for e in _accepted(folder)):
                shutil.copyfile(folder / info["reference_path"], target / info["reference_path"])      # these fixes follow it
                own.update(reference_name=info["reference_name"], reference_path=info["reference_path"])
        _save_json(target / "session.json", own)
        _share_backing(folder, info, target, None)
        _save_json(target / "song.json", s.song)
        _save_json(target / "key.json", s.an.key)
        _load(fresh)
    except Exception as error:
        shutil.rmtree(target, ignore_errors=True)
        SESSIONS.pop(fresh, None)
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(400, f"Could not add the track: {error}") from error
    project = _project_of(sid) or {"id": uuid.uuid4().hex[:12], "tracks": [Track(sid=sid, name="Lead").model_dump()]}
    project["tracks"].append(Track(sid=fresh, name=name.strip() or "Track").model_dump())
    _save_project(project)
    for member in (folder, target):
        own = json.loads((member / "session.json").read_text())
        _save_json(member / "session.json", {**own, "project": project["id"]})
    return {"project": project, "sid": fresh, "note": note}


@app.post("/api/session/{sid}/mix")
def set_mix(sid: str, req: MixReq):
    """Names, order and mixer settings. A track left out leaves the song but stays as a session of its own."""
    project = _project_of(sid)
    if not project:
        raise HTTPException(404, "This session has no other tracks.")
    known = {t["sid"] for t in project["tracks"]}
    wanted = [t.model_dump() for t in req.tracks]
    if len({t["sid"] for t in wanted}) != len(wanted) or not {t["sid"] for t in wanted} <= known:
        raise HTTPException(400, "That track is not part of this song.")
    leaving = known - {t["sid"] for t in wanted}
    if len(wanted) == 1:
        leaving = known
    for member in leaving:
        path = APP_DIR / member / "session.json"
        own = json.loads(path.read_text())
        own.pop("project", None)
        _save_json(path, own)
    project["tracks"] = wanted
    if len(wanted) == 1:
        _project_path(project["id"]).unlink(missing_ok=True)
    else:
        _save_project(project)
    return _project_of(sid)


@app.get("/api/session/{sid}/tracks/{track}")
def track_info(sid: str, track: str):
    """What the editor shows and plays of another track: its notes as they sound, and its audio with its fixes."""
    s, edits = _follow(sid, track)
    name = _track_audio(s).name
    shapes = next((e.shapes for e in edits if e.method == "notes"), {})
    return {"sid": track, "version": name, "url": f"/api/session/{track}/audio/{name}",
            "notes": [{**{k: round(n[k], 3) for k in ("start", "end", "onset", "cents")}, "i": n["i"], "level": n["level"],      # i: None for a pasted copy
                       "shape": shapes[str(n["i"])].model_dump() if str(n["i"]) in shapes else None} for n in _heard_notes(s, edits)]}


class ToneReq(BaseModel):
    tracks: dict[str, list[int]] = Field(min_length=1, max_length=32)     # session -> its chosen notes


@app.post("/api/session/{sid}/tone")
def tone_profiles(sid: str, req: ToneReq):
    """The average sound of the chosen notes as sung, and of the other notes on the same tracks to compare with."""
    s = SESSIONS.get(sid) or _404()
    chosen, rest, audio, f0, at = [], [], [], [], 0.0
    for track, ids in req.tracks.items():
        t = s if track == sid else _follow(sid, track)[0]
        shift = at
        for i, n in notetools.by_uid(t.an.notes).items():
            (chosen if i in ids else rest).append(replace(n, start=n.start + shift, end=n.end + shift))
        frames = int(np.ceil(len(t.take) / SR / core.FRAME_S))
        pitch = np.nan_to_num(np.asarray(t.an.track.f0, dtype=float))[:frames]
        audio.append(np.pad(t.take, (0, max(0, round(frames * core.FRAME_S * SR) - len(t.take)))))
        f0.append(np.pad(pitch, (0, frames - len(pitch))))
        at += frames * core.FRAME_S
    audio, f0 = np.concatenate(audio), np.concatenate(f0)
    return {"chosen": notetools.tone_profile(audio, chosen, f0), "rest": notetools.tone_profile(audio, rest, f0)}


class TogetherReq(BaseModel):
    """One change to chosen notes of the song's other tracks. Exactly one of by, set, macro and center says what."""
    tracks: dict[str, list[int]] = Field(min_length=1, max_length=32)
    by: dict[str, dict[str, dict[Literal["pitch", "dt_start", "dt_end"], float]]] | None = None      # track -> note -> added to what it has
    set: NoteShape | None = None                        # only the fields that were sent
    macro: MacroReq | None = None
    center: Edit | None = None                          # Correct Pitch settings; its notes are chosen per track


def _shape_notes(s, edits, changes):
    """The track's fixes with note settings merged in, as the editor does for the open track."""
    old = next((e for e in edits if e.method == "notes"), None)
    shapes = dict(old.shapes) if old else {}
    known = {str(i): n for i, n in notetools.by_uid(s.an.notes).items()}
    for i, change in changes.items():
        if str(i) in known:
            shape = NoteShape(**{**shapes.get(str(i), NoteShape()).model_dump(), **change})
            shapes.pop(str(i), None)
            if shape != NoteShape():
                shapes[str(i)] = shape
    rest = [e for e in edits if e is not old]
    shaped = [known[i] for i in shapes if i in known]
    if not shaped:
        return rest
    base = old or Edit(id="note-shape", start=0, end=0, method="notes", strength=1, transition_ms=60)
    return [*rest, base.model_copy(update={"shapes": shapes, "start": max(0.0, min(n.start for n in shaped) - 0.05),
                                           "end": min(len(s.take) / SR, max(n.end for n in shaped) + 0.05)})]


def _center_notes(s, edits, ids, wanted):
    """The track's fixes with Correct Pitch on these notes, leaving out what the editor would leave out."""
    path = s.dir / "protected.json"
    kept = [(p["start"], p["end"]) for p in json.loads(path.read_text())] if path.exists() else []
    spec, scoped = wanted.centering, set()
    if not spec.include_edited:
        for e in edits:
            if e.method in ("center", "timing", "notes", "paste"):
                continue
            if e.note_scope is not None:
                scoped |= set(e.note_scope)
            else:
                kept.append((e.start, e.end))
    notes = {i: n for i, n in notetools.by_uid(s.an.notes).items() if i in ids and np.isfinite(n.centre) and i not in scoped
             and "uncertain" not in n.flags and not any(n.start < b and n.end > a for a, b in kept)}
    if not notes:
        return edits
    out = []
    for e in edits:                                     # each note follows one pass: the newest
        if e.method == "center" and e.centering:
            left = [i for i in e.centering.notes if i not in notes]
            if not left:
                continue
            chosen = e.centering.selection
            e = e.model_copy(update={"centering": e.centering.model_copy(update={
                "notes": left, "selection": [i for i in chosen if i not in notes] if chosen is not None else left})})
        out.append(e)
    return [*out, wanted.model_copy(update={
        "id": "pitch-center-" + uuid.uuid4().hex[:8], "method": "center", "start": min(n.start for n in notes.values()),
        "end": max(n.end for n in notes.values()), "centering": spec.model_copy(update={"notes": sorted(notes), "selection": sorted(notes)})})]


@app.post("/api/session/{sid}/together")
def edit_together(sid: str, req: TogetherReq):
    """Change notes on other tracks of the song and save it there. Nothing is saved unless every track can take it.
    Returns each track's fixes before and after, for undo."""
    SESSIONS.get(sid) or _404()
    if sum(x is not None for x in (req.by, req.set, req.macro, req.center)) != 1 or req.center and not req.center.centering:
        raise HTTPException(400, "Say what to change.")
    names = {t["sid"]: t["name"] for t in (_project_of(sid) or {"tracks": []})["tracks"]}
    plans = {}
    for track, ids in req.tracks.items():
        s, edits = _follow(sid, track)
        try:
            if req.center:
                fresh = _center_notes(s, edits, set(ids), req.center)
            else:
                if req.by is not None:
                    shaping = next((e for e in edits if e.method == "notes"), None)
                    amount = float(np.clip(shaping.strength, 0, 1)) if shaping else 1.0
                    if not amount:
                        raise HTTPException(400, "Raise the note shape strength above zero first.")
                    now = lambda i, k: getattr(shaping.shapes[i], k) if shaping and i in shaping.shapes else 0       # noqa: E731
                    changes = {i: {k: round(now(i, k) + v / amount, 4) for k, v in by.items()}
                               for i, by in req.by.get(track, {}).items() if i in {str(x) for x in ids}}
                elif req.set is not None:
                    changes = {i: req.set.model_dump(exclude_unset=True) for i in ids}
                elif req.macro.track == track and (req.macro.kind == "harmony" or req.macro.grid == "track"):      # it can't follow itself
                    changes = {}
                else:
                    changes = macro(track, req.macro.model_copy(update={"ids": ids, "edits": edits}))["shapes"]
                fresh = _shape_notes(s, edits, changes) if changes else edits
            _plan(s, fresh)                             # the timing has to work out
        except ValidationError as error:
            raise HTTPException(400, f"{names[track]}: that moves a note too far.") from error
        except HTTPException as error:
            raise HTTPException(400, f"{names[track]}: {error.detail}") from error
        if fresh is not edits:
            plans[track] = ([e.model_dump() for e in edits], [e.model_dump() for e in fresh])
    for track, (_, after) in plans.items():
        _save_json(APP_DIR / track / "accepted.json", after)
    return {"tracks": {track: {"before": before, "after": after} for track, (before, after) in plans.items()}}


class RestoreReq(BaseModel):
    tracks: dict[str, dict[Literal["before", "after"], list[Edit]]] = Field(max_length=32)


@app.post("/api/session/{sid}/together/undo")
def undo_together(sid: str, req: RestoreReq):
    """Put back the fixes other tracks had before a change made across them, unless they were changed again since."""
    SESSIONS.get(sid) or _404()
    names = {t["sid"]: t["name"] for t in (_project_of(sid) or {"tracks": []})["tracks"]}
    plain = lambda edits: json.dumps([e.model_dump() for e in edits], sort_keys=True)       # noqa: E731
    left = {track: state for track, state in req.tracks.items() if track in names}          # a removed track keeps its fixes
    for track, state in left.items():
        if plain(_accepted(APP_DIR / track)) != plain(state["after"]):
            raise HTTPException(400, f"{names[track]} has newer fixes. Open it and undo those first.")
    for track, state in left.items():
        _save_json(APP_DIR / track / "accepted.json", [e.model_dump() for e in state["before"]])
    return {"tracks": list(left)}


class TracksExportReq(BaseModel):
    parts: Literal["mix", "tracks"] = "mix"
    backing: bool = False
    backing_gain: float = Field(0.6, ge=0, le=2)


@app.post("/api/session/{sid}/tracks/export")
def export_tracks(sid: str, req: TracksExportReq):
    """The vocal mix as you set it, or every track as its own file, all starting together. Accepted fixes only."""
    project = _project_of(sid)
    if not project:
        raise HTTPException(400, "Add another track first.")
    chosen = trackmod.audible(project["tracks"]) if req.parts == "mix" else project["tracks"]
    if not chosen:
        raise HTTPException(400, "Every track is muted.")
    exports = APP_DIR / sid / "exports"
    exports.mkdir(exist_ok=True)
    title = Path(json.loads((APP_DIR / project["tracks"][0]["sid"] / "session.json").read_text())["take_name"]).stem
    audio = [(t, sf.read(_track_audio(_load(t["sid"])), dtype="float64")[0]) for t in chosen]
    if req.parts == "mix":
        parts = [trackmod.place(y, t["gain_db"], t["pan"]) for t, y in audio]
        if req.backing:
            path = _backing_file(_load(sid))
            if path is None:
                raise HTTPException(400, "Add a backing track first.")
            y = np.atleast_2d(librosa.load(path, sr=SR, mono=False)[0])[:2]
            parts.append(req.backing_gain * (np.repeat(y, 2, 0) if len(y) == 1 else y).T)
        name = f"{title} ({'full' if req.backing else 'vocal'} mix).wav"
        sf.write(exports / name, trackmod.add(parts), SR, subtype="PCM_24")
    else:
        name = f"{title} (tracks).zip"
        longest = max(len(y) for _, y in audio)
        with zipfile.ZipFile(exports / name, "w") as z:
            for k, (t, y) in enumerate(audio, 1):
                label = re.sub(r'[/:\\]', "-", t["name"])
                body = io.BytesIO()
                sf.write(body, np.r_[y, np.zeros((longest - len(y), *y.shape[1:]))], SR, format="WAV", subtype="PCM_24")
                z.writestr(f"{k} {label}.wav", body.getvalue())
    return {"download": f"/api/session/{sid}/download/{quote(name, safe='')}"}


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


from vocalfix.app import chains, chat, home, proposals, takes  # noqa: E402, F401 - they use this module, and add their routes to app


class Pages(StaticFiles):
    """Browsers must ask whether the page changed, or an update can go on showing the old one."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", Pages(directory=STATIC, html=True), name="static")
