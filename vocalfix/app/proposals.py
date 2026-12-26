"""Changes an agent suggests for a session that is open in the editor.

A proposal is a hidden copy of the session with the agent's edits in it. The singer hears it against their own, and
only their click puts it in the session. Taking it back works until the session is changed again.
"""
import json
import os
import shutil
import time

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from vocalfix.app import server, takes

MOST = 24                                   # older ones are cleared away: each holds a copy of the recording


def _info(sid):
    return json.loads((server.APP_DIR / sid / "session.json").read_text())


def listed(sid):
    """[(id, session info)] of the proposals for a session, oldest first."""
    found = []
    for path in server.APP_DIR.glob("*/session.json"):
        try:
            info = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(info.get("stage"), dict) and info["stage"].get("of") == sid:
            found.append((path.parent.name, info))
    return sorted(found, key=lambda p: p[1]["stage"]["made"])


def _one(sid, draft):
    server._saved(sid)
    folder, info = server._saved(draft)
    if (info.get("stage") or {}).get("of") != sid:
        raise HTTPException(404, "That version is gone.")
    return folder, info


def _state(sid):
    """What a proposal can change, as saved."""
    folder = server.APP_DIR / sid
    return {name: json.loads(p.read_text()) if (p := folder / f"{name}.json").exists() else None for name in takes.STATE_FILES}


def make(sid, source, label, note=None, empty=False):
    """Copy a session, or an earlier proposal for it, to change the copy. empty leaves the accepted fixes out."""
    if source != sid:
        _one(sid, source)
    _, info = server._saved(source)
    names = {i["stage"]["label"].lower() for _, i in listed(sid)}
    wanted = " ".join(str(label).split())[:60] or "Suggestion"
    label, k = wanted, 2
    while label.lower() in names:
        label, k = f"{wanted} {k}", k + 1
    base = _state(sid) if source == sid else info["stage"]["base"]
    draft = takes.copy_session(source, {"id": None, "for": sid, "pid": os.getpid(), "take": 0, "label": label, "note": note, "original": False, "kept": False,
                                        "made": time.time(), "file": None, "base": base})
    if empty:
        server._save_json(server.APP_DIR / draft / "accepted.json", [])
    return draft


def show(draft):
    path = server.APP_DIR / draft / "session.json"
    info = json.loads(path.read_text())
    mark = info["stage"]
    mark["of"] = mark.pop("for")
    mark.pop("pid")
    server._save_json(path, info)
    for old, _ in listed(mark["of"])[:-MOST]:
        takes.drop(old)
    return mark["label"]


def _last_step(sid):
    from vocalfix import commands
    lead, *_ = commands._family(sid)
    steps = sorted((server.APP_DIR / lead / "cli-history").glob("*.json"))
    return json.loads(steps[-1].read_text())["label"] if steps else None


def summary(sid):
    """What the page shows for each proposal. Cheap: nothing is rendered."""
    used = _last_step(sid)
    out = []
    for draft, info in listed(sid):
        made = takes.known_preview(server.APP_DIR / draft, info)
        out.append({"sid": draft, "label": info["stage"]["label"], "note": info["stage"]["note"], "used": used == f"chat {draft}",
                    "sig": takes.signature(server.APP_DIR / draft, info), "numbers": made and made["numbers"]})
    return out


def use(sid, draft, force=False):
    """Put a proposal into the session. Refused if the session was changed since it was made, unless forced."""
    from vocalfix import commands
    _, info = _one(sid, draft)
    fresh, now = _state(draft), _state(sid)
    if not force and now != info["stage"]["base"]:
        raise HTTPException(409, "You changed the session after this was made. Using it replaces those changes.")
    if server._project_of(sid):                         # key, song and length belong to all tracks: only this track's own edits change
        fresh.update({name: now[name] for name in ("key", "song", "arrange")})
    with commands._undoable(sid, f"chat {draft}"):
        server._write_state(server.APP_DIR / sid, fresh)
    server.SESSIONS.pop(sid, None)
    return server.open_session(sid)


def back(sid, draft):
    """The session as it was before use()."""
    from types import SimpleNamespace

    from vocalfix import cli, commands
    _one(sid, draft)
    if _last_step(sid) != f"chat {draft}":
        raise HTTPException(400, "Something else was changed since, so it can't be taken back here.")
    try:
        commands.do_undo(SimpleNamespace(session=sid, force=False))
    except cli.Problem as error:
        raise HTTPException(400, "You changed the session since, so it can't be taken back here. Remove what you don't want under Fixes.") from error
    return server.open_session(sid)


# ---------------------------------------------------------------- routes
class UseReq(BaseModel):
    force: bool = False


@server.app.get("/api/session/{sid}/proposals/{draft}")
def proposal(sid: str, draft: str):
    _one(sid, draft)
    return takes.preview(draft)


@server.app.get("/api/session/{sid}/proposals/{draft}/audio")
def proposal_audio(sid: str, draft: str):
    folder, _ = _one(sid, draft)
    return FileResponse(folder / f"preview-{takes.preview(draft)['sig']}.wav", media_type="audio/wav", headers={"Cache-Control": "no-store"})


@server.app.post("/api/session/{sid}/proposals/{draft}/use")
def use_proposal(sid: str, draft: str, req: UseReq):
    return use(sid, draft, req.force)


@server.app.post("/api/session/{sid}/proposals/{draft}/back")
def take_back(sid: str, draft: str):
    return back(sid, draft)


@server.app.post("/api/session/{sid}/proposals/{draft}/discard")
def discard_proposal(sid: str, draft: str):
    _one(sid, draft)
    takes.drop(draft)
    return {"discarded": draft}


def clear(sid):
    for draft, _ in listed(sid):
        shutil.rmtree(server.APP_DIR / draft, ignore_errors=True)
        server.SESSIONS.pop(draft, None)
