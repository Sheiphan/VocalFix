"""The Home page: everything you have worked on, with a small picture and the sound of each, without opening it."""

import json
from functools import lru_cache

import numpy as np
import soundfile as sf
from fastapi import HTTPException
from fastapi.responses import FileResponse

from vocalfix.app import server, takes

BARS = 400


def _chain(sid):
    """How many versions the vocal chain has, and when it last changed."""
    path = server.APP_DIR / sid / "chain.json"
    try:
        return len(json.loads(path.read_text())["versions"]), path.stat().st_mtime
    except (OSError, ValueError, KeyError, TypeError):
        return 0, 0


@server.app.get("/api/home")
def home():
    work = []
    for session in server.list_sessions():
        versions, changed = _chain(session["sid"])
        work.append({**session, "kind": "session", "versions": versions, "changed": max(session["changed"], changed)})
    for stage in takes.stages():
        found = takes.members(stage["id"])
        sung = {info["stage"].get("take") for _, info in found}
        if found:
            work.append({"kind": "takes", "id": stage["id"], "title": stage["title"], "sid": found[0][0], "takes": len(sung),
                         "kept": bool(stage["kept"]), "changed": max(info["stage"]["made"] for _, info in found)})
    return sorted(work, key=lambda item: -item["changed"])


def _take(sid):
    folder, _ = server._saved(sid)
    path = folder / "take.wav"
    if not path.exists():
        raise HTTPException(404)
    return path


@lru_cache(maxsize=512)
def _wave(path, changed):
    """The loudest point of each of BARS slices, from 0 to 1."""
    with sf.SoundFile(path) as f:
        size = max(1, -(-f.frames // BARS))
        top = [float(np.abs(block).max()) if len(block) else 0.0 for block in f.blocks(size, dtype="float32")]
        seconds = f.frames / f.samplerate
    loudest = max(top, default=0) or 1
    return {"seconds": round(seconds, 2), "bars": [round(x / loudest, 3) for x in top]}


@server.app.get("/api/home/{sid}/wave")
def wave(sid: str):
    path = _take(sid)
    return _wave(str(path), path.stat().st_mtime)


@server.app.get("/api/home/{sid}/listen")
def listen(sid: str):
    return FileResponse(_take(sid), media_type="audio/wav", headers={"Cache-Control": "no-store"})
