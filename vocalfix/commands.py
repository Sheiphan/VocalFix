"""What each command does. The work is the app's own (server.py): this module only chooses, saves and reports."""
import asyncio
import copy
import hashlib
import io
import json
import re
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from vocalfix import audit, core, measure, melody, mixdown, notetools
from vocalfix.app import server
from vocalfix.cli import MAC_DATA, STYLES, TONES, Problem
from vocalfix.cover import align, separate, transfer

SR = server.SR
STATE = ("accepted", "protected", "assignment", "key", "song", "settings", "arrange")   # what undo puts back, by file
HISTORY = 50
PITCHED = ("auto", "original", "manual", "curve")


def run(args):
    try:
        with _audio_problems():
            return globals()["do_" + args.command.replace("-", "_")](args)
    except HTTPException as error:
        raise Problem(error.detail) from error
    except ValidationError as error:
        first = error.errors()[0]
        raise Problem(f"{'.'.join(map(str, first['loc'])) or 'That value'}: {first['msg']}") from error
    except ValueError as error:
        raise Problem(str(error)) from error


@contextmanager
def _audio_problems():
    try:
        yield
    except sf.LibsndfileError as error:
        raise Problem(f"That file is not audio VocalFix can read. {error}") from error
    except FileNotFoundError as error:
        if "models" in str(error).lower():
            raise Problem("The models are not installed. Run: uv run --locked python scripts/setup_models.py") from error
        raise


# ---------------------------------------------------------------- sessions
def _upload(path):
    return UploadFile(io.BytesIO(path.read_bytes()), filename=path.name) if path else None


def _create(take, reference=None, separate=False, source="vocal", backing=None):
    d = json.loads(asyncio.run(server.new_session(take=_upload(take), original=_upload(reference), separate_reference=separate, source=source)).body)
    server.handoff.remember(server.APP_DIR / d["sid"], take)
    if backing:
        asyncio.run(server.set_backing(d["sid"], _upload(backing)))
    return d["sid"]


def _discard(sid, last=None):
    """Drop a session this command made, and point last back at the one before."""
    server.SESSIONS.pop(sid, None)
    shutil.rmtree(server.APP_DIR / sid, ignore_errors=True)
    if last:
        server.LAST_SESSION.write_text(last)
    elif server.LAST_SESSION.exists() and json.loads(server.LAST_SESSION.read_text())["sid"] == sid:
        server.LAST_SESSION.unlink()


def _find(name):
    """A session id from an id, a title, or last."""
    if server.SESSION_ID.fullmatch(name) and (server.APP_DIR / name / "session.json").is_file():
        return name
    if name == "last":
        if server.LAST_SESSION.exists():
            return _find(json.loads(server.LAST_SESSION.read_text())["sid"])
        raise Problem("There is no session yet. Start with: vocalfix open take.wav")
    found = [i for i in server.list_sessions() if (i["title"] or "").lower() == name.lower()]
    if len(found) == 1:
        return found[0]["sid"]
    raise Problem(f"{len(found)} sessions are called {name}. Use the id from: vocalfix sessions" if found
                  else f"There is no session called {name}. List them with: vocalfix sessions")


def _track_named(sid, name):
    project = server._project_of(sid)
    found = [t["sid"] for t in project["tracks"] if name in (t["sid"], t["name"]) or t["name"].lower() == name.lower()] if project else []
    if len(found) != 1:
        raise Problem(f"{'More than one track is' if found else 'No track is'} called {name}." + (
            " Tracks: " + ", ".join(t["name"] for t in project["tracks"]) if project else " This session has one track."))
    return found[0]


class Work:
    """One track of a session, open for a command."""
    def __init__(self, sid):
        server.open_session(sid)                        # loads it, finds the backing's beats, remembers it as the last one
        self.sid, self.s = sid, server.SESSIONS[sid]
        self.edits = server._accepted(self.s.dir)
        path = self.s.dir / "protected.json"
        self.protected = json.loads(path.read_text()) if path.exists() else []

    @property
    def duration(self):
        return len(self.s.take) / SR

    @property
    def notes(self):
        return notetools.by_uid(self.s.an.notes)

    @property
    def shapes(self):
        return next((e.shapes for e in self.edits if e.method == "notes"), {})

    def choose(self, args):
        """Note ids from --notes and --range. All of them when neither is given."""
        ids = set(self.notes)
        if getattr(args, "notes", None):
            wanted = _ids(args.notes)
            if missing := sorted(wanted - ids):
                raise Problem(f"There is no note {missing[0]}. List them with: vocalfix notes")
            ids = wanted
        if getattr(args, "range", None):
            a, b = args.range
            ids = {i for i in ids if self.notes[i].start < b and self.notes[i].end > a}
        if not ids:
            raise Problem("There are no notes there.")
        return ids

    def needs_voice(self):
        if self.s.source != "vocal":
            raise Problem("That works on vocals. For drums and mixes use transpose, tune-hits, shape and quantize.")

    def clip(self, a, b):
        a, b = max(0.0, a), min(self.duration, b)
        if b - a < 0.02:
            raise Problem(f"That range is outside the take, which is {self.duration:.2f} s long.")
        return a, b


def _ids(text):
    out = set()
    try:
        for part in text.split(","):
            a, _, b = part.strip().partition("-")
            out |= set(range(int(a), int(b or a) + 1))
    except ValueError:
        raise Problem(f"{text} should be note numbers, such as 3,5-8.") from None
    return out


def _open(args):
    sid = _find(args.session)
    track = getattr(args, "track", None)
    return Work(sid if track in (None, "all") else _track_named(sid, track))


def _opened(args):
    """The tracks a note command works on: one, or every one with --track all."""
    if getattr(args, "track", None) != "all":
        return [_open(args)]
    if getattr(args, "notes", None):
        raise Problem("Note numbers belong to one track. With --track all, choose by --range.")
    project = server._project_of(_find(args.session))
    if not project:
        raise Problem("This session has one track.")
    return [Work(t["sid"]) for t in project["tracks"]]


# ---------------------------------------------------------------- saving and undo
def _family(sid):
    project = server._project_of(sid)
    return (project["tracks"][0]["sid"], [t["sid"] for t in project["tracks"]], project) if project else (sid, [sid], None)


def _read_state(sids):
    out = {}
    for sid in sids:
        folder = server.APP_DIR / sid
        out[sid] = {name: json.loads(p.read_text()) if (p := folder / f"{name}.json").exists() else None for name in STATE}
        out[sid]["duration"] = json.loads((folder / "session.json").read_text()).get("duration")
    return out


@contextmanager
def _undoable(sid, label):
    """Remember the song as it was, so undo can take back whatever happens inside."""
    lead, sids, project = _family(sid)
    before = _read_state(sids)
    yield
    after, now = _read_state(sids), server._project_of(sid)
    if after == before and now == project:
        return
    folder = server.APP_DIR / lead / "cli-history"
    folder.mkdir(exist_ok=True)
    steps = sorted(folder.glob("*.json"))
    server._save_json(folder / f"{int(steps[-1].stem) + 1 if steps else 1:06d}.json",
                      {"label": label, "before": before, "after": after, "project": [project, now]})
    for old in steps[:max(0, len(steps) + 1 - HISTORY)]:
        old.unlink()


def do_undo(args):
    lead, sids, project = _family(_find(args.session))
    steps = sorted((server.APP_DIR / lead / "cli-history").glob("*.json"))
    if not steps:
        raise Problem("There is nothing to undo.")
    step = json.loads(steps[-1].read_text())
    now = _read_state([s for s in step["after"] if (server.APP_DIR / s / "session.json").exists()])
    if not args.force and any(now.get(sid) != state for sid, state in step["after"].items()):
        raise Problem(f"The session was changed in the app after “{step['label']}”. Undo there first, or use --force to go back anyway "
                      "and lose those changes.")
    for sid, state in step["before"].items():
        folder = server.APP_DIR / sid
        if sid not in now:
            continue
        server._write_state(folder, {name: state[name] for name in STATE})
        if state["arrange"] != now[sid]["arrange"]:                 # the audio itself was longer or shorter
            info = json.loads((folder / "session.json").read_text())
            server._save_json(folder / "session.json", {**info, "duration": state["duration"], "backing_beats": None})
            (folder / "take.wav").unlink(missing_ok=True)
        server.SESSIONS.pop(sid, None)
    if step["project"][0] and step["project"][0] != step["project"][1]:
        server._save_project(step["project"][0])
    steps[-1].unlink()
    return {"undone": step["label"], "more_to_undo": len(steps) - 1}


def _keep(args, label, plans):
    """Save new fixes for one or more tracks, or with --try only write what they would sound like."""
    changed = [(w, edits) for w, edits in plans if edits != w.edits]
    if not changed:
        raise Problem("That changes nothing.")
    for w, edits in changed:
        server._plan(w.s, edits)                        # the timing has to work out before anything is saved
    attempt = getattr(args, "attempt", None)
    if attempt:
        if len(changed) > 1:
            raise Problem("--try works on one track at a time.")
        w, edits = changed[0]
        r = server._render_full(w.s, edits)
        _write(attempt, r["out"])
        return {"tried": label, "wrote": str(attempt), "saved": False, **_worth(w, r)}
    with _undoable(changed[0][0].sid, label):
        for w, edits in changed:
            server.save_desktop_session(w.sid, server.SaveReq(edits=edits, protected=w.protected))
    w, edits = changed[0]
    known = {e.id: e for e in w.edits}
    out = {"done": label, "session": w.sid, "fixes": [e.id for e in edits if known.get(e.id) != e]}
    if gone := [i for i in known if i not in {e.id for e in edits}]:
        out["replaced"] = gone
    if len(changed) > 1:
        out["tracks_changed"] = len(changed)
    return out


def _write(path, audio):
    path = Path(path).expanduser()
    if not path.parent.is_dir():
        raise Problem(f"There is no folder at {path.parent}")
    if path.suffix.lower() != ".wav":
        raise Problem("Name the file with .wav at the end.")
    sf.write(path, audio, SR, subtype="PCM_24")


def _worth(w, r):
    """The app's Worth a listen checks for a render."""
    if not r["regions"]:
        return {"worth_a_listen": []}
    measured = server._measure(r["out"], r["regions"], core.load_config(), len(w.s.an.track.f0)) if w.s.source == "vocal" else None
    checks, _ = server._review(w.s, r["pitch_edits"], r["out"], r["f0"], r["regions"], measured, track=r["track"], take=r["base"])
    wanted = {e.id for e in w.edits if e.method == "original" and e.cover_mode == "curve" or e.method in PITCHED and e.transition_ms < 30}
    slides = [c for c in checks if c["kind"] == "abrupt" and c["edit_id"] in wanted]      # quick like the reference, or on purpose
    checks = [c for c in checks if c not in slides]
    return {**({"quick_moves_that_were_asked_for": len(slides)} if slides else {}), "worth_a_listen": [{"at": c["start"], "to": c["end"], "what": c["kind"], "why": c["reason"], "fix": c["edit_id"]} for c in checks]}


# ---------------------------------------------------------------- reading a session
def _pitch_text(cents):
    if cents is None or not np.isfinite(cents):
        return None
    off = round(cents - 100 * round(cents / 100))
    return server._note_name(cents) + (f"{off:+d}" if off else "")


def do_sessions(args):
    return [{"session": i["sid"], "title": i["title"], "seconds": i["duration"], "fixes": i["fixes"], "tracks": i["tracks"],
             "reference": i["reference_name"], "backing": i["backing_name"]} for i in server.list_sessions()]


def _status(w):
    s, info = w.s, json.loads((w.s.dir / "session.json").read_text())
    flags = _issues(w)
    out = {"session": w.sid, "title": info.get("title") or s.take_name, "take": s.take_name, "kind": s.source, "seconds": round(w.duration, 2),
           "reference": s.orig_name, "backing": info.get("backing_name"), "notes": len(s.an.notes)}
    if s.source == "vocal":
        out |= {"key": s.an.key["name"], "tuning_cents": round(s.an.key["offset"]),
                "issues": {"open": sum(f["state"] == "open" for f in flags), "all": len(flags)}}
    grid = server._grid(s)
    if grid:
        out |= {"tempo": grid["tempo"], "bar_1_at": round(grid["beats"][grid["bar"]], 2)}
    if s.song["chords"]:
        out["chords"] = " | ".join(c["name"] for c in s.song["chords"])
    if s.orig is not None:
        out["reference_starts"] = f"{-s.cover_json['lag_ms'] / 1000:+.2f} s from the take"
    out["fixes"] = [_fix_row(w, e) for e in w.edits]
    if w.protected:
        out["protected"] = [{"from": p["start"], "to": p["end"]} for p in w.protected]
    if project := server._project_of(w.sid):
        out["tracks"] = [{k: t[k] for k in ("name", "gain_db", "pan", "mute", "solo")} for t in project["tracks"]]
    return out


def do_status(args):
    return _status(_open(args))


def do_open(args):
    kind = {"vocal": "vocal", "percussion": "percussive", "mix": "complex"}[args.source]
    sid = _create(args.take, args.reference, args.separate_reference, kind, args.backing)
    if args.title:
        server.rename_session(sid, server.TitleReq(title=args.title))
    return _status(Work(sid))


# ---------------------------------------------------------------- takes to choose from
LISTEN = "These are drafts. The singer listens on the Takes page of the app and keeps one there. Don't call one the best: ask."


def _stage(name):
    """A stage id from an id, a title, or last."""
    if server.takes.STAGE_ID.fullmatch(name) and (server.takes.folder_of(name) / "stage.json").is_file():
        return name
    known = server.takes.stages()
    if name == "last":
        if known:
            return known[0]["id"]
        raise Problem("There is no stage yet. Start with: vocalfix stage take1.wav take2.wav")
    found = [s["id"] for s in known if s["title"].lower() == name.lower()]
    if len(found) == 1:
        return found[0]
    raise Problem(f"{len(found)} stages are called {name}. Use the id from: vocalfix takes --list" if found
                  else f"There is no stage called {name}. List them with: vocalfix takes --list")


def do_stage(args):
    if args.to and (args.reference or args.backing or args.title):
        raise Problem("--reference, --backing and --title belong to a new stage. With --to, the takes use the stage's own.")
    if args.separate_reference and not args.reference:
        raise Problem("--separate-reference needs --reference.")
    stage = _stage(args.to) if args.to else server.takes.create(args.title)
    data = lambda path: (path.name, path.read_bytes()) if path else None        # noqa: E731
    try:
        with server.takes.working(stage, "Opening the takes…") as say:
            server.takes.set_song(stage, data(args.reference), data(args.backing), args.separate_reference)
            for k, path in enumerate(args.files, 1):
                say(f"Opening take {k} of {len(args.files)}…")
                sid = server.takes.add_take(stage, *data(path.expanduser()), origin=path)
                server.takes.preview(sid)
    except BaseException:
        if not args.to:                                 # nothing half-made is left
            for sid, _ in server.takes.members(stage):
                server.takes.drop(sid)
            shutil.rmtree(server.takes.folder_of(stage), ignore_errors=True)
        raise
    return _on_stage(stage)


def _unsure(key):
    """What is known about the key, for whoever has to choose it."""
    names = "; ".join(" / ".join(pair) for pair in key["fit"])
    if key["chosen"]:
        return f"{key['chosen']}, chosen for this stage" + (f". It fits the singing worse than {names}: check it with the singer" if key["poor"] else "")
    return (f"{key['use']} is a guess from the notes sung" + ("" if key["sure"] else f". These fit equally well: {names}") +
            ". Ask the singer for the song's key and set it with: vocalfix takes last --key \"F minor\"")


def _on_stage(stage):
    s = server.takes.state(stage)
    rows = []
    for take in s["takes"]:
        for v in take["versions"]:
            n = v["numbers"] or {}
            rows.append({"take": take["take"], "file": take["name"], "version": v["sid"], "label": v["label"], "cents_off": n.get("pitch_cents"),
                         "ms_off": n.get("timing_ms"), "against": n.get("key") if n.get("against") == "key" else n.get("against"), "kept": v["kept"]})
    return {"stage": stage, "title": s["title"], "reference": s["reference_name"], "backing": s["backing_name"], **({"key": _unsure(s["key"])} if s["key"] else {}), "versions": rows,
            "lined_up": [f"Take {t['take']}: {t['note']}" for t in s["takes"] if t["note"]], "working": s["working"],
            "singer_kept": s["kept"] or "nothing yet"}


def do_takes(args):
    if args.list:
        return [{"stage": s["id"], "title": s["title"], "kept": s["kept"]} for s in server.takes.stages()]
    stage = _stage(args.stage)
    if args.key:
        server.takes.choose_key(stage, None if args.key == "auto" else args.key)
    if args.discard:
        return {"discarded": server.takes.discard(stage, args.discard)}
    for _, versions in ((t, t["versions"]) for t in server.takes.state(stage)["takes"]):
        for v in versions:
            if v["numbers"] is None:                    # changed since it was last measured
                server.takes.preview(v["sid"])
    out = _on_stage(stage)
    if args.show:
        out["window"] = _show(stage)
    return out


def _show(stage):
    import webbrowser

    from vocalfix.app import __main__ as window
    if server.APP_DIR.parent == MAC_DATA:
        return "In the Mac app, click Takes and choose the stage."
    if not window._already_running():
        return "VocalFix is not running. Start it with: uv run --locked python -m vocalfix.app"
    webbrowser.open(f"{window.URL}?stage={stage}")
    return f"{window.URL}?stage={stage}"


def do_draft(args):
    sid = _find(args.session)
    mark = server.takes.draft_info(server._saved(sid)[1])
    if not mark:
        raise Problem("That session is not on a stage. To try a change without saving it, use --try.")
    key = server.takes.keys(mark["id"]) if mark["original"] else None
    fresh = server.takes.new_version(mark["id"], sid, args.label, args.note)
    try:
        if key:                                         # a take as sung still has the key it was detected in by itself
            Work(fresh)
            tonic, scale = _key(key["use"])
            server.set_key(fresh, server.KeyReq(tonic=tonic, scale=scale, reference_hz=440 * 2 ** (key["offset"] / 1200)))
        label = server.takes.show(fresh)
    except BaseException:
        server.takes.drop(fresh)
        raise
    return {"stage": mark["id"], "take": mark["take"], "version": fresh, "label": label, "next": "Change it like any session, then ask the singer to listen."}


def _chain_rows(d):
    """The versions of a chain page in one line each."""
    from vocalfix import chain
    short = lambda c: ", ".join(k for k in chain.STEPS if c["steps"][k]["on"]) + (f"; {sum(m['on'] for m in c['moments'])} moments" if c["moments"] else "")       # noqa: E731
    return [{"version": v["id"], "label": v["label"], "vibe": v["chain"]["vibe"], "amount": f"{v['chain']['amount']:.0%}", "by": v["by"], "steps_on": short(v["chain"])} for v in d["versions"] if v["chain"]]


def _chain_shown(sid, vid):
    v = next((v for v in server.chains.state(sid)["versions"] if v["id"] == vid and v["chain"]), None)
    if v is None:
        raise Problem(f"There is no version {vid}. List them with: vocalfix chain {sid}")
    steps = [{"step": k, "on": s["on"], "settings": ", ".join(f"{a}={b}" for a, b in s.items() if a not in ("on", "why")), "why": s["why"]} for k, s in v["chain"]["steps"].items()]
    return {"version": vid, "label": v["label"], "vibe": v["chain"]["vibe"], "amount": f"{v['chain']['amount']:.0%}", "steps": steps, "moments": v["chain"]["moments"]}


def do_chain(args):
    from vocalfix import chain
    chains, sid = server.chains, _find(args.session)
    making = args.vibe or args.source or args.settings or args.moment or args.ideas or args.amount is not None
    if args.discard:
        chains.discard(sid, args.discard)
        return {"discarded": args.discard}
    if args.export:
        if not args.version or making:
            raise Problem("Say which version to export with --version.")
        args.export.expanduser().mkdir(parents=True, exist_ok=True)
        return {"wrote": chains.export(sid, args.version, [*chains.PARTS, "tuned", "card"], args.export)["saved_to"], "next": "Put the prepared file under your own effects in the DAW, or the finished one as it is. All files start together."}
    if args.version and not making:
        return _chain_shown(sid, args.version)
    if not making:
        d = chains.state(sid)
        ends = [*[p[0] for p in d["phrases"][1:]], d["seconds"]]
        return {"session": sid, "tempo": d["tempo"], "backing": d["backing"], "found": [f"{x['what']} ({x['measured']}). Matters: {x['matters']}." for x in d["found"]], "fine": d["fine"],
                "versions": _chain_rows(d) or "None yet. Make one with --vibe.",
                "lines": [{"line": k, "from": round(a, 2), "to": round(b, 2), "gap_after": round(e - b, 2)} for k, ((a, b), e) in enumerate(zip(d["phrases"], ends), 1)]}
    if args.source and (args.vibe or args.amount is not None):
        raise Problem("Use either --from, to go on from a version, or --vibe and --amount, to start again.")
    own = {}
    for name, value in args.settings or []:
        try:
            own[name] = {"yes": True, "true": True, "on": True, "no": False, "false": False, "off": False}[value.lower()]
        except KeyError:
            try:
                own[name] = float(value)
            except ValueError:
                own[name] = value
    _, _, h = chains.heard(sid)
    base = chains._one(chains.read(sid), args.source)["chain"]["moments"] if args.source else []
    moments = list(base)
    for kind, where in args.moment or []:
        if where.isdigit():
            if not 1 <= int(where) <= len(h.phrases):
                raise Problem(f"There is no line {where}. The vocal has {len(h.phrases)}.")
            a, b = h.phrases[int(where) - 1]
        else:
            a, _, b = where.partition("-")
            try:
                a, b = float(a), float(b)
            except ValueError:
                raise Problem(f"{where} is not a line number or a range in seconds.") from None
        if kind not in chain.MOMENTS:
            raise Problem(f"A moment can be: {', '.join(chain.MOMENTS)}.")
        moments.append(chain.moment(kind, a, b))
    v = chains.add(sid, args.vibe or "clean", chain.USUAL if args.amount is None else args.amount, args.label, args.note, args.source, own, moments, by="agent")
    if args.ideas:
        chains.ideas(sid, v["id"])
    made = chains.preview(sid, v["id"])
    return {**_chain_shown(sid, v["id"]), "measured": {k: made["check"].get(k) for k in ("before", "after", "space_db") if k in made["check"]}, "warnings": made["check"]["warnings"],
            "next": "The singer hears it on the Vocal chain page, next to the tuned vocal, at the same loudness."}


def do_rename(args):
    return server.rename_session(_find(args.session), server.TitleReq(title=args.title))


def do_pack(args):
    made = Path(server.package_session(_open(args).sid).path)
    out = args.out / made.name if args.out.is_dir() else args.out
    shutil.copyfile(made, out)
    return {"wrote": str(out)}


def do_unpack(args):
    with args.file.open("rb") as f:
        d = server.import_session(UploadFile(f, filename=args.file.name))
    return _status(Work(d["sid"]))


def do_replace_take(args):
    w = _open(args)
    asyncio.run(server.replace_take(w.sid, _upload(args.take)))
    return _status(Work(w.sid))


def do_backing(args):
    w = _open(args)
    if bool(args.file) == args.remove:
        raise Problem("Give a backing file, or --remove.")
    d = asyncio.run(server.set_backing(w.sid, None if args.remove else _upload(args.file)))
    return {"backing": args.file.name if args.file else None, "tempo_found": d["song"]["found_tempo"]}


def _reference_line(s):
    """The reference's pitch on the take's clock and in the singer's octave, syllable by syllable."""
    if getattr(s, "their_line", (None,))[0] is not s.sync:
        there = align.warp(s.tr_or.cents, s.sync)
        s.their_line = s.sync, there + transfer.octave_shifts(s.an.track.cents, there)
    return s.their_line[1]


def _reference_pitch(s, n):
    """What the reference sings on this note's own syllable, in cents and in the singer's octave. None if nothing clear."""
    i, j = round(n.start * 100), round(n.end * 100)
    k = max(1, (j - i) // 5)
    there = _reference_line(s)[i + k:j - k]
    return float(np.nanmedian(there)) if np.isfinite(there).sum() > 3 else None


def _parts(w):
    """Where the reference can be followed. (alone, apart, far): stretches where it doesn't sing, as (start, end); notes
    where it can't be trusted, because it is far from the take and either shaky or faint there, as what song separation
    leaves behind is; and notes where it clearly sings something else, which are followed but worth a listen."""
    s, alone, apart, far, run = w.s, [], [], [], []
    loud = 20 * np.log10(server.librosa.feature.rms(y=s.orig, frame_length=2048, hop_length=441)[0] + 1e-6)
    sung = loud[:len(s.tr_or.cents)][np.isfinite(s.tr_or.cents[:len(loud)])]
    usual = float(np.median(sung)) if len(sung) else 0.0
    still, _ = server._plan(s, [])

    def close():
        if run and run[-1].end - run[0].start >= 1.5:
            alone.append((run[0].start, run[-1].end))
        run.clear()
    for i, n in w.notes.items():
        there = _reference_pitch(s, n)
        if there is None:                               # a lone consonant or breath is too short a run to count
            run.append(n)
            continue
        close()
        off = abs(server._note_pitch(s, still, n) - there) if np.isfinite(n.centre) else 0
        if off > 300 and abs(off - 1200) > 250:
            i0, i1 = round(n.start * 100), round(n.end * 100)
            here = _reference_line(s)[i0:i1]
            at = np.clip(np.round(s.sync[i0:i1]).astype(int), 0, len(loud) - 1)
            shaky = np.subtract(*np.nanpercentile(here, [80, 20])) > 200 or np.isfinite(here).mean() < 0.5
            (apart if shaky or np.median(loud[at]) < usual - 15 else far).append(i)
    close()
    return alone, apart, far


def _times(w, ids, most=12):
    return ", ".join(f"{w.notes[i].start:.1f}" for i in ids[:most]) + (" and more" if len(ids) > most else "")


def _sections(w):
    """The song as the two singers share it: who sings where, and in which octave."""
    s, out = w.s, []
    alone, apart, far = _parts(w)
    there = align.warp(s.tr_or.cents, s.sync)
    octave = transfer.octave_shifts(s.an.track.cents, there) / 1200
    for i, n in w.notes.items():
        lone = any(a <= n.start < b for a, b in alone)
        what = ("alone", None) if lone else ("with the reference", int(octave[min(len(octave) - 1, round(n.start * 100))]))
        if not out or out[-1]["what"] != what:
            out.append({"what": what, "notes": []})
        out[-1]["notes"].append((i, n))
    rows = []
    for part in out:
        notes, (what, up) = [n for _, n in part["notes"]], part["what"]
        found = server.keymod.detect(notes)
        clear = [n for n in notes if np.isfinite(n.centre)]
        inside = sum(n.end - n.start for n in clear if abs(n.centre - n.target) <= 50 and round((n.centre - s.an.key["offset"]) / 100) % 12 in s.an.key["scale_pcs"])
        rows.append({"from": round(notes[0].start, 1), "to": round(notes[-1].end, 1), "singing": what, "octaves_above_reference": up, "notes": len(notes),
                     "fits_the_key": f"{inside / max(1e-6, sum(n.end - n.start for n in clear)):.0%}", "key_by_itself": found["name"],
                     "sings_something_else_on": sum(i in apart or i in far for i, _ in part["notes"])})
    return rows


def _semitone(cents):
    """The nearest semitone, unless the pitch lies too far between two to say which."""
    near = 100.0 * round(cents / 100)
    return near if abs(cents - near) <= 35 else cents


def do_notes(args):
    w = _open(args)
    chosen, out, s = w.choose(args), [], w.s
    vocal = s.source == "vocal"
    heard, sung = ({n["i"]: n for n in server._heard_notes(s, edits)} if vocal else {} for edits in (w.edits, []))
    covered = vocal and s.orig is not None
    shared = covered and measure.shared_offset(s.cover_json["lag_ms"] / 1000) == 0 and not s.steps
    for n in server._notes_json(s):
        if n["i"] not in chosen:
            continue
        row = {"note": n["i"], "from": round(n["start"], 2), "to": round(n["end"], 2)}
        if vocal:
            now, was = heard.get(n["i"]), sung.get(n["i"])
            row |= {"sung": _pitch_text(was["cents"]) if was else None, "now": _pitch_text(now["cents"]) if now else None, "key_note": _pitch_text(n["target"])}
            if covered:
                there = _reference_pitch(s, w.notes[n["i"]])
                row["reference"] = _pitch_text(there)
                if there is not None and was and abs(abs(was["cents"] - there) - 1200) < 150:
                    n["flags"] = [*n["flags"], "octave_misread?"]
                close = _reference_line(s)[max(0, round(n["onset"] * 100) - 10):round(n["onset"] * 100) + 15]
                at = align.counterpart(s.sync, n["onset"]) if np.isfinite(close).any() else None
                at = at if shared or at is None else server._reference_time(s, at)
                row["late_ms"] = round(1000 * ((now["onset"] if now else n["onset"]) - at)) if at is not None else None
        elif "rings" in n:
            row["rings_at"] = _pitch_text(n["rings"])
        row["level_db"] = n["level"]
        if n["flags"]:
            row["flags"] = list(n["flags"])
        if str(n["i"]) in w.shapes:
            row["shaped"] = ", ".join(f"{k}={v:g}" for k, v in w.shapes[str(n["i"])].model_dump(exclude_defaults=True).items())
        out.append(row)
    return out


def _issues(w):
    s = w.s
    cover = s.cover_json["flags"] if s.orig is not None else []
    used = {i for e in w.edits for i in (e.id, *e.covers)}
    tuned = [(e.start, e.end) for e in w.edits if e.method in PITCHED and e.note_scope is None]
    under = lambda f: any(a <= f["start"] + 0.05 and b >= f["end"] - 0.05 for a, b in tuned)       # noqa: E731
    shielded = lambda f: any(f["start"] < p["end"] and f["end"] > p["start"] for p in w.protected)       # noqa: E731
    # In a cover, being off the key repeats being off the reference (app.js allFlags).
    rows = [{**f, "src": "cover"} for f in cover] + [{**f.to_dict(), "src": "take"} for f in s.an.flags if s.orig is None or f.kind != "off_pitch"]
    return [{"issue": f["id"], "from": round(f["start"], 2), "to": round(f["end"], 2), "what": f["kind"], "how_sure": f["severity"],
             "why": f["reason"], "src": f["src"], "state": "fixed" if "f" + f["id"] in used or under(f) else "protected" if shielded(f) else
             "unclear" if f["kind"] == "uncertain" else "open"} for f in sorted(rows, key=lambda f: f["start"])]


def do_issues(args):
    w = _open(args)
    rows = [{k: v for k, v in f.items() if k != "src"} for f in _issues(w)]
    return [f for f in rows if not args.range or f["from"] < args.range[1] and f["to"] > args.range[0]]


def do_review(args):
    w = _open(args)
    r = server._render_full(w.s, w.edits)
    if args.out:
        _write(args.out, r["out"])
    out = {"fixes": len(w.edits), **_worth(w, r)}
    if w.s.source == "vocal":
        before, after = measure.Heard(w.s.take), measure.Heard(r["out"])
        out["compared_with_the_take"] = _comparison(measure.compare(before, after, _reference(w)))
    return out


def do_picture(args):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    w = _open(args)
    w.needs_voice()
    s = w.s
    a, b = w.clip(*(args.range or (0, w.duration)))
    if args.out.suffix.lower() != ".png":
        raise Problem("Name the picture with .png at the end.")
    heard = measure.Heard(server._render_full(s, w.edits)["out"]) if w.edits else None
    lines = [("take", s.an.track.cents, "#4a90d9", 1.2)]
    if s.orig is not None and not s.steps:
        up = transfer.octave_shifts(s.an.track.cents, align.warp(s.tr_or.cents, s.sync))         # as sung, only its octave moved
        n = min(len(up), len(s.tr_or.cents))
        lines.append(("reference", s.tr_or.cents[:n] + up[:n], "#e0457b", 1.6))
    if heard:
        lines.append(("result", heard.track.cents, "#2a9d3a", 1.6))
    rows = max(1, int(np.ceil((b - a) / 12)))
    if rows > 12:
        raise Problem("That is too long for one picture. Use --range with up to 144 seconds.")
    fig, axes = plt.subplots(rows, 1, figsize=(18, 3.4 * rows), squeeze=False)
    each = (b - a) / rows
    for k, ax in enumerate(axes[:, 0]):
        x, y = a + k * each, a + (k + 1) * each
        seen = []
        for name, cents, colour, width in lines:
            part = cents[int(x * 100):int(y * 100)] / 100
            ax.plot(np.arange(len(part)) / 100 + x, part, color=colour, lw=width, label=name)
            seen.append(part[np.isfinite(part)])
        seen = np.concatenate(seen)
        if len(seen):
            low, high = np.floor(np.percentile(seen, 1)) - 1, np.ceil(np.percentile(seen, 99)) + 1
            ax.set_ylim(low, high)
            ax.set_yticks(np.arange(low, high + 1), [server._note_name(100 * t) for t in np.arange(low, high + 1)], fontsize=7)
        ax.set_xlim(x, y)
        ax.grid(alpha=0.3)
    axes[0, 0].legend(loc="upper right")
    axes[-1, 0].set_xlabel("seconds")
    fig.tight_layout()
    out = _free(args.out.expanduser())
    if not out.parent.is_dir():
        raise Problem(f"There is no folder at {out.parent}")
    fig.savefig(out, dpi=70)
    plt.close(fig)
    return {"wrote": str(out), "lines": [name for name, *_ in lines]}


def _reference(w):
    if w.s.orig is None or w.s.steps:                   # after a change of length the reference file no longer lines up
        return None
    heard = measure.Heard.__new__(measure.Heard)
    heard.cfg, heard.audio, heard.track, heard._notes = core.load_config(), w.s.orig, w.s.tr_or, w.s.orig_notes
    return heard


def _comparison(r):
    """before -> after, in words an agent or a person can read."""
    out = {}
    both = lambda pair, unit: " -> ".join("?" if v is None else f"{v:g}{unit}" for v in pair)       # noqa: E731
    if "timing" in r:
        out["timing_from_reference"] = both([t["mean_ms"] for t in r["timing"]], " ms")
        out["notes_from_reference"] = both([p["mean_cents"] for p in r["pitch"]], " cents")
        out["notes_over_30_cents_off"] = " -> ".join(f"{p['off']} of {p['notes']}" for p in r["pitch"])
        out["still_off"] = r["pitch"][1].get("worst", [])
    return out | {"clearness": both(r["clearness_db"], " dB"), "loudness": both(r["loudness_lufs"], " LUFS"),
                  "true_peak": both(r["true_peak_db"], " dB"), "new_clicks_at": r["new_clicks"] or "none", "silent_gaps_at": r["holes"] or "none",
                  "same_length": r["same_length"], "warnings": r["warnings"]}


def do_lyrics(args):
    w = _open(args)
    w.needs_voice()
    found = server.align_lyrics(w.sid, server.LyricsReq(text=args.file.read_text(), language=args.language))
    ideas = found.get("suggestions") or []
    if not args.apply:
        when = lambda t: f"{t['start']:.2f}" if t and t.get("start") is not None else (t or {}).get("status")       # noqa: E731
        return {"words": [{"word": x["word"], "take": when(x["take"]), "reference": when(x.get("reference"))} for x in found["words"]],
                "suggestions": [{"number": k, "word": x["word"], "from": x["source"], "to": x["target"], "ms": x["delta_ms"]} for k, x in enumerate(ideas, 1)]}
    picked = range(1, len(ideas) + 1) if args.apply == "all" else sorted(_ids(args.apply))
    if not ideas or any(not 1 <= k <= len(ideas) for k in picked):
        raise Problem(f"There are {len(ideas)} suggestions.")
    edits = list(w.edits)
    for x in (ideas[k - 1] for k in picked):
        name = f"lyric-{x['index']}-{round(x['source'] * 1000)}-{round(x['target'] * 1000)}"
        edits = [e for e in edits if e.id != name] + [server.Edit(id=name, start=x["start"], end=x["end"], method="timing", anchors=[(x["source"], x["target"])])]
    return _keep(args, "word timing", [(w, edits)])


# ---------------------------------------------------------------- the song
def _key(text):
    """(tonic, scale) of "F minor", "Bb dorian", "Am" or chromatic."""
    if text.strip().lower() == "chromatic":
        return 0, "chromatic"
    m = re.fullmatch(r"\s*([A-Ga-g])([#♯b♭]?)\s*(m(?!\w)|\w[\w ]*)?\s*", text)
    scale = (m[3] or "major").strip().lower() if m else None
    scale = {"m": "minor", "min": "minor", "maj": "major"}.get(scale, scale)
    if scale not in server.SCALES:
        raise Problem(f"{text} is not a key VocalFix knows. Try F minor or Bb major. Scales: {', '.join(server.SCALES)}.")
    return (melody.LETTERS[m[1].upper()] + {"": 0, "#": 1, "♯": 1, "b": -1, "♭": -1}[m[2]]) % 12, scale


def do_key(args):
    w = _open(args)
    w.needs_voice()
    if args.name or args.steps or args.a4 or args.stretch or args.reset or args.drop is not None:
        if args.reset or args.drop is not None:
            req = server.KeyReq(reset=args.reset, drop=args.drop)
        else:
            now = w.s.an.key
            tonic, scale = _key(args.name) if args.name else (now["tonic"] or 0, None)
            if not scale and not args.steps:            # only the tuning changes
                kept = sorted((pc - tonic) % 12 for pc in now["scale_pcs"])
                scale = next((name for name, steps in server.SCALES.items() if steps == kept), None)
            steps = [int(x) for x in args.steps] if args.steps else None if scale else kept
            req = server.KeyReq(tonic=tonic, scale=scale or "major", steps=steps, temperament=args.temperament, cents=args.cents,
                                stretch=args.stretch, at=args.start, reference_hz=args.a4)
        with _undoable(w.sid, "key"):
            server.set_key(w.sid, req)
    key = w.s.an.key
    return {"key": key["name"], "tuning_cents": round(key["offset"], 1), "temperament": key.get("temperament", "equal"),
            "changes": [{"from": c["start"], "key": c["name"]} for c in key.get("changes") or []],
            "also_likely": [o["name"] for o in server._session_json(w.s)["key_options"]][:6]}


def _chart(text, grid, meter, duration):
    """Chord spans from a chart: one bar between each |, a dot holds the last chord, N is none (song.js readChart)."""
    if text.strip().lower() in ("", "none"):
        return []
    if not grid:
        raise Problem("Set a tempo first: the chords need bars.")
    beats, out = np.asarray(grid["beats"], dtype=float), []

    def at(k):
        i = int(np.clip(np.floor(k), 0, len(beats) - 2))
        return float(beats[i] + (k - i) * (beats[i + 1] - beats[i]))
    for bar, cell in enumerate(re.split(r"[|\n]", text.strip().strip("|"))):
        names = cell.split() or ["."]
        for i, name in enumerate(names):
            a, b = (at(grid["bar"] + (bar + (i + x) / len(names)) * meter) for x in (0, 1))
            if out and name in (".", out[-1]["name"]):
                out[-1]["end"] = b
            elif name != ".":
                out.append({"start": a, "end": b, "name": name})
    return [c for c in out if c["name"].upper() not in ("N", "NC", "N.C.") and c["start"] < duration]


def _changes(text):
    out = []
    for part in filter(None, (p.strip() for p in re.split(r"[,;]", text))):
        m = re.fullmatch(r"([\d.]+)\s*[:=]\s*(~?)\s*([\d.]+)", part)
        if not m:
            raise Problem(f"Write a tempo change as bar: BPM, such as 9: 98. {part} doesn't fit.")
        out.append({"bar": float(m[1]), "tempo": float(m[3]), "ramp": bool(m[2])})
    return out


def _set_song(w, args):
    fields = {k: v for k, v in w.s.song.items() if k in ("source", "tempo", "changes", "first", "meter", "downbeat")}
    if getattr(args, "tempo_map", None):
        fields |= {"source": "tempo", **notetools.read_tempo_map(args.tempo_map.read_bytes())}
    if args.tempo or args.bar1 is not None and fields["source"] == "tempo":
        fields |= {"source": "tempo", "tempo": args.tempo or fields["tempo"], **({"changes": []} if args.tempo else {})}
    elif args.bar1 is not None:
        raise Problem("Give --tempo with --bar1, or choose the backing's first beat with --downbeat.")
    for name, value in (("first", args.bar1), ("meter", args.meter)):
        if value is not None:
            fields[name] = value
    if getattr(args, "changes", None) is not None:
        fields["changes"] = _changes(args.changes)
    if getattr(args, "downbeat", None):
        fields["downbeat"] = args.downbeat - 1
    if getattr(args, "from_backing", False):
        fields["source"] = "backing"
    if getattr(args, "off", False):
        fields["source"] = "off"
    if getattr(args, "stretch_vocals", False):
        server.arrange_take(w.sid, server.ArrangeReq(kind="fit", edits=w.edits, protected=w.protected, song=server.SongReq(**fields)))
        w = Work(w.sid)
        fields = {k: w.s.song[k] for k in fields}
    chords = [{k: c[k] for k in ("start", "end", "name")} for c in w.s.song["chords"]]
    server.set_song(w.sid, server.SongReq(**fields, chords=chords))
    if getattr(args, "find_chords", False):
        chords = [{k: c[k] for k in ("start", "end", "name")} for c in server.detect_chords(w.sid)["chords"]]
    if args.chords is not None:
        chords = _chart(args.chords, server._grid(w.s), w.s.song["meter"], server._song_length(w.s))
    server.set_song(w.sid, server.SongReq(**fields, chords=chords))
    return w


def do_song(args):
    w = _open(args)
    if any(getattr(args, k) not in (None, False) for k in ("tempo", "bar1", "meter", "changes", "tempo_map", "from_backing", "downbeat", "off", "chords", "find_chords", "stretch_vocals")):
        with _undoable(w.sid, "song setup"):
            w = _set_song(w, args)
    song, grid = w.s.song, server._grid(w.s)
    return {"beats_from": song["source"] if grid else None, "tempo": grid and grid["tempo"], "bar_1_at": grid and round(grid["beats"][grid["bar"]], 3),
            "beats_per_bar": song["meter"], "tempo_changes": song["changes"], "chords": [{"from": c["start"], "to": c["end"], "chord": c["name"]} for c in song["chords"]],
            "key_from_chords": (server.songmod.key_hint(song["chords"]) or {}).get("name")}


def do_detection(args):
    w = _open(args)
    w.needs_voice()
    if args.settings or args.reset:
        now = {} if args.reset else server.Settings(**w.s.settings).model_dump()
        for name, value in args.settings:
            if name not in server.Settings.model_fields:
                raise Problem(f"{name} is not a setting. Use {', '.join(server.Settings.model_fields)}.")
            now[name] = _number(name, value)
        with _undoable(w.sid, "detection settings"):
            server.set_settings(w.sid, server.Settings(**now))
    return {**server.Settings(**w.s.settings).model_dump(), "open_issues": sum(f["state"] == "open" for f in _issues(w))}


def do_sound(args):
    w = _open(args)
    w.needs_voice()
    with _undoable(w.sid, f"mark {args.kind}"):
        server.mark_events(w.sid, server.EventsReq(kind=args.kind, start=args.range[0], end=args.range[1]))
    return [{"what": e["kind"], "from": round(e["start"], 2), "to": round(e["end"], 2)} for e in w.s.events]


def do_protect(args):
    w = _open(args)
    a, b = w.clip(*args.range)
    kept = [p for p in w.protected if p["end"] <= a or p["start"] >= b]
    if args.remove and kept == w.protected:
        raise Problem("Nothing is protected there.")
    new = kept if args.remove else sorted([*kept, {"start": a, "end": b}], key=lambda p: p["start"])
    with _undoable(w.sid, "protected phrase"):
        server.save_desktop_session(w.sid, server.SaveReq(edits=w.edits, protected=new))
    return [{"from": p["start"], "to": p["end"]} for p in new]


# ---------------------------------------------------------------- pitch
def _number(name, text):
    try:
        return float(str(text).rstrip("%")) / (100 if str(text).endswith("%") else 1)
    except ValueError:
        raise Problem(f"{name}={text}: that is not a number.") from None


def _seconds(pairs):
    return sorted((_number("move", a), _number("move", b)) for a, b in pairs or ())


def _cents(text, offset=0.0):
    """G#3, G#3+15 or G#3-20 as cents, in the take's tuning."""
    m = re.fullmatch(r"\s*([A-Ga-g][#♯b♭]?-?\d)\s*([+-]\d+(?:\.\d+)?)?\s*", text)
    if not m:
        raise Problem(f"{text} is not a pitch. Use a note and octave, such as G#3 or G#3+15 for 15 cents above it.")
    return 100 * melody.pitch_number(m[1]) + offset + float(m[2] or 0)


def _named(kind, w):
    k = 1
    while any(e.id == f"{kind}-{k}" for e in w.edits):
        k += 1
    return f"{kind}-{k}"


def _land(w, edits):
    """Make notes arrive where they were sent. A short note between others is all glide, and a sliding one settles
    beside its middle, so aim a little past the target by what would be missing."""
    s = w.s
    still, _ = server._plan(s, [])
    for e in edits:
        want = {}
        for i, goal in e.targets.items():
            if np.isfinite(w.notes[int(i)].centre):
                sung = server._note_pitch(s, still, w.notes[int(i)])
                # A creaky note is often read an octave off. It really is near its goal, so strength works from there:
                # part of the way up an octave would be a wrong note.
                slip = 1200 * round((goal - sung) / 1200) if abs(abs(goal - sung) - 1200) < 250 else 0
                want[i] = (goal, sung + slip + e.strength * (goal - sung - slip), 500 if slip else 200)
        for _ in range(3 if e.strength else 0):
            plan, _ = server._plan(s, [e])
            for i, (goal, there, most) in want.items():
                if e.note_scope is None and not e.start <= (w.notes[int(i)].start + w.notes[int(i)].end) / 2 < e.end:
                    continue
                aim = e.targets[i] + (there - server._note_pitch(s, plan, w.notes[int(i)])) / e.strength
                e.targets[i] = round(float(np.clip(aim, goal - most, goal + most)), 1)


def _knobs(args):
    return {"strength": 0.8 if args.strength is None else args.strength, "engine": args.renderer, "humanize": args.humanize, "vibrato": args.vibrato, "drift": args.drift,
            "entry": args.entry, "exit": args.exit, "transition_ms": args.glide, "fix_landing": args.land}


def _replace_under(edits, fresh):
    """Add pitch fixes. Older ones that lie wholly under a new one are dropped: otherwise both would claim the notes."""
    ids = {e.id for e in fresh}
    whole = [e for e in fresh if e.note_scope is None and e.method in PITCHED]
    under = lambda old: old.method in PITCHED and not old.anchors and any(e.start <= old.start + 0.02 and e.end >= old.end - 0.02 for e in whole)      # noqa: E731
    return [e for e in edits if e.id not in ids and not under(e)] + fresh


def do_fix(args):
    w = _open(args)
    w.needs_voice()
    knobs, issues, fresh = _knobs(args), _issues(w), []
    ways = [bool(args.issue), args.all, bool(args.set), bool(args.range and not args.all)]
    if sum(ways) != 1:
        raise Problem("Say what to fix with one of --issue, --all, --range or --set.")
    if args.to in ("reference", "curve") and w.s.orig is None:
        raise Problem("This session has no reference vocal.")
    if (args.ease or args.move) and args.all:
        raise Problem("--ease and --move work on one range or issue at a time.")
    way = {"key": {"method": "auto"}, "reference": {"method": "original"}, "curve": {"method": "original", "cover_mode": "curve"}}
    if args.set:
        ids = {}
        for i, pitch in args.set:
            if int(_number("note", i)) not in w.notes:
                raise Problem(f"There is no note {i}.")
            ids[int(i)] = _cents(pitch, w.s.an.key["offset"])
        if unclear := [i for i in ids if not np.isfinite(w.notes[i].centre)]:
            raise Problem(f"Note {unclear[0]} has no clear pitch to move.")
        chosen = [w.notes[i] for i in ids]
        edits = []
        for e in w.edits:                               # a note follows its newest target only
            if e.method == "manual" and e.note_scope is not None and set(e.note_scope) & set(ids):
                left = [i for i in e.note_scope if i not in ids]
                if not left:
                    continue
                e = e.model_copy(update={"note_scope": left, "targets": {str(i): e.targets[str(i)] for i in left}})
            edits.append(e)
        if args.strength is None:
            knobs["strength"] = 1.0
        fresh = [server.Edit(id=_named("notes", w), start=min(n.start for n in chosen), end=max(n.end for n in chosen), method="manual",
                             targets={str(i): c for i, c in ids.items()}, note_scope=sorted(ids), **knobs)]
        _land(w, fresh)
        return _keep(args, f"move {len(ids)} note{'s' * (len(ids) != 1)}", [(w, [*edits, *fresh])])
    if args.range:
        a, b = w.clip(*args.range)
        fresh = [server.Edit(id=f"range-{round(a * 1000)}-{round(b * 1000)}", start=a, end=b, **way[args.to or ("reference" if w.s.orig is not None else "key")], **knobs)]
    else:
        wanted = [f for f in issues if f["state"] == "open"] if args.all else [f for f in issues if f["issue"] in args.issue]
        if args.issue and (missing := set(args.issue) - {f["issue"] for f in issues}):
            raise Problem(f"There is no issue {sorted(missing)[0]}. List them with: vocalfix issues")
        for f in wanted:                                # issues that overlap become one phrase
            method = way[args.to] if args.to else way["reference" if f["src"] == "cover" else "key"]
            a, b = w.clip(f["from"] - 0.05, f["to"] + 0.05)
            last = fresh[-1] if fresh else None
            if last and (last.method, last.cover_mode) == (method["method"], method.get("cover_mode", "notes")) and a < last.end - 0.02:
                last.end = max(last.end, b)
                last.covers.append("f" + f["issue"])
            else:
                fresh.append(server.Edit(id="f" + f["issue"], start=a, end=b, **method, **knobs))
        if not fresh:
            raise Problem("There are no open issues.")
    fresh[0].spots = [server.Spot(start=a, end=b, strength=_number("ease", v)) for (a, b), v in ((_span(r), v) for r, v in args.ease or ())]
    fresh[0].anchors = _seconds(args.move)
    _inside(fresh[0])
    return _keep(args, f"pitch fix, {len(fresh)} phrase{'s' * (len(fresh) != 1)}", [(w, _replace_under(w.edits, fresh))])


def _span(text):
    from vocalfix.cli import span
    try:
        return span(text)
    except Exception as error:  # noqa: BLE001 - argparse's own error type
        raise Problem(str(error)) from error


def _inside(edit):
    for a, b in edit.anchors:
        if not (edit.start < a < edit.end and edit.start < b < edit.end):
            raise Problem(f"Moving {a:g} to {b:g} leaves the range {edit.start:.2f}-{edit.end:.2f}. Use a wider range: its ends hold still.")


def do_correct_pitch(args):
    plans = []
    for w in _opened(args):
        w.needs_voice()
        spec = server.Centering(notes=[], grid=args.grid, tuning=args.tuning, include_edited=args.include_edited, prioritize=args.prioritize)
        wanted = server.Edit(id="pitch-center", start=0, end=w.duration, method="center", centering=spec, **_knobs(args))
        plans.append((w, server._center_notes(w.s, w.edits, w.choose(args), wanted)))
    if all(edits == w.edits for w, edits in plans):
        raise Problem("None of those notes can be centered: they are fixed already, protected or unclear. --include-edited goes on top of other fixes.")
    return _keep(args, "Correct Pitch", plans)


def do_draw(args):
    w = _open(args)
    w.needs_voice()
    points = []
    for part in filter(None, (p.strip() for p in args.line.split(","))):
        t, _, pitch = part.partition(":")
        points.append((_number("line", t), _cents(pitch, w.s.an.key["offset"])))
    points.sort()
    if len(points) < 2:
        raise Problem("A line needs at least two points.")
    a, b = w.clip(points[0][0] - 0.03, points[-1][0] + 0.03)
    fresh = server.Edit(id=f"line-{round(a * 1000)}-{round(b * 1000)}", start=a, end=b, method="curve", curves=[points], **_knobs(args))
    return _keep(args, "drawn line", [(w, _replace_under(w.edits, [fresh]))])


def do_transpose(args):
    w = _open(args)
    if w.s.source == "vocal":
        raise Problem("Transpose works on percussion and mixed recordings. For a vocal use: vocalfix shape SESSION pitch=100")
    a, b = w.clip(*(args.range or (0, w.duration)))
    old = next((e for e in w.edits if e.method == "transpose" and abs(e.start - a) < 0.005 and abs(e.end - b) < 0.005), None)
    rest = [e for e in w.edits if e is not old]
    fresh = [server.Edit(id=old.id if old else f"transpose-{round(a * 1000)}-{round(b * 1000)}", start=a, end=b, method="transpose", strength=1,
                         transpose=100 * args.semitones)] if args.semitones else []
    return _keep(args, "transpose", [(w, rest + fresh)])


# ---------------------------------------------------------------- time
def do_timing(args):
    w = _open(args)
    a, b = w.clip(*args.range)
    fresh = server.Edit(id=f"timing-{round(a * 1000)}-{round(b * 1000)}", start=a, end=b, method="timing", anchors=_seconds(args.move), timing=args.amount)
    _inside(fresh)
    return _keep(args, "timing", [(w, [e for e in w.edits if e.id != fresh.id] + [fresh])])


def _macro(args, label, nothing, **fields):
    plans = []
    follow = getattr(args, "follow", None)
    for w in _opened(args):
        track = _track_named(w.sid, follow) if follow else None
        if track == w.sid:
            continue
        req = server.MacroReq(ids=sorted(w.choose(args)), track=track, edits=w.edits, **fields)
        found = server.macro(w.sid, req)["shapes"]
        plans.append((w, server._shape_notes(w.s, w.edits, found) if found else w.edits))
    if all(edits == w.edits for w, edits in plans):
        raise Problem(nothing)
    return _keep(args, label, plans)


def do_quantize(args):
    if args.grid == "track" and not args.follow:
        raise Problem("Say which track with --follow.")
    return _macro(args, "quantize", "No notes are close enough to the grid.", kind="quantize", grid=args.grid, division=args.division,
                  tempo=args.tempo, first_beat=args.first_beat, strength=args.strength)


def do_length(args):
    w = _open(args)
    with _undoable(w.sid, f"length: {args.change}"):
        if args.change == "undo":
            server.undo_arrange(w.sid)
        else:
            a, b = args.range or (args.at or 0, 0)
            if args.change == "insert" and args.at is None or args.change == "remove" and not args.range:
                raise Problem("insert needs --at, and remove needs --range.")
            server.arrange_take(w.sid, server.ArrangeReq(kind=args.change, at=a, end=b, beats=args.beats, seconds=args.seconds, track_only=args.this_track,
                                                         edits=w.edits, protected=w.protected))
    return {"was": round(w.duration, 2), "seconds": round(Work(w.sid).duration, 2)}


# ---------------------------------------------------------------- notes
def _shape_settings():
    out = {}
    for name, field in server.NoteShape.model_fields.items():
        low, high = (next((getattr(m, k) for m in field.metadata if hasattr(m, k)), None) for k in ("ge", "le"))
        out[name] = {"setting": name, "as_sung": field.default, "from": low if low is not None else -24 if name[:3] in ("eq_", "ove") else None,
                     "to": high if high is not None else 24 if name[:3] in ("eq_", "ove") else None}
    return out


def do_shape(args):
    known = _shape_settings()
    if args.list:
        return list(known.values())
    names = [k for k, _ in args.settings]
    if bad := [k for k in names if k not in known]:
        raise Problem(f"{bad[0]} is not a note setting. See: vocalfix shape {args.session} --list")
    if args.reset:
        change = {k: known[k]["as_sung"] for k in (names or known)}
    elif not names:
        raise Problem("Give a setting, such as vibrato=0.5. See them all with --list.")
    else:
        if empty := [k for k, v in args.settings if v is None]:
            raise Problem(f"{empty[0]} needs a value, such as {empty[0]}=0.5. To put it back as sung, add --reset.")
        change = {k: v.lower() in ("true", "yes", "1", "on") if k == "mute" else _number(k, v) for k, v in args.settings}
    return _keep(args, "note shape", [(w, server._shape_notes(w.s, w.edits, {str(i): change for i in w.choose(args)})) for w in _opened(args)])


def do_tone(args):
    works = _opened(args)
    kinds = {name: (kind, values) for kind, group in TONES.items() for name, values in group.items()}
    given = [(kinds[args.preset] if args.preset else None), ("eq", args.eq) if args.eq else None, ("over", args.overtones) if args.overtones else None]
    given = [g for g in given if g]
    if not given or args.match:
        w = works[0]
        if len(works) > 1:
            raise Problem("Compare one track at a time.")
        sound = server.tone_profiles(w.sid, server.ToneReq(tracks={w.sid: sorted(w.choose(args))}))
        if not args.match:
            table = lambda side: {k: [round(x, 1) for x in v] if isinstance(v, list) else v for k, v in side.items() if k in ("bands", "overtones")} if side else None      # noqa: E731
            return {"these_notes": table(sound["chosen"]), "other_notes": table(sound["rest"]), "bands_hz": [80, 160, 320, 640, 1250, 2500, 5000, 10000]}
        if not sound["chosen"] or not sound["rest"]:
            raise Problem("Choose some of the notes, so there are others to match.")
        mine, others = np.array(sound["chosen"]["bands"]), np.array(sound["rest"]["bands"])
        used = (others > others.max() - 50) & (mine > -100)
        if not used.any():
            raise Problem("There is too little sound here to compare.")
        gap = others - mine
        gap = np.where(used, np.clip(gap - gap[used].mean(), -9, 9), 0)
        gap[0] = min(gap[0], 0)                         # boosting 80 Hz mostly raises rumble
        given.append(("eq", (np.round(gap * 2) / 2).tolist()))
    change = {}
    for kind, values in given:
        if len(values) != {"eq": 8, "over": 9}[kind]:
            raise Problem("EQ needs 8 values and overtones 9.")
        change |= {f"{kind}_{k}": v for k, v in enumerate(values, 1)}
    return {**_keep(args, "tone", [(w, server._shape_notes(w.s, w.edits, {str(i): change for i in w.choose(args)})) for w in works]),
            "set": {k: v for k, v in change.items() if v}}


def do_level(args):
    return _macro(args, "level", "There is nothing to even out. Choose at least two notes.", kind="level", quiet=args.quiet, loud=args.loud)


def do_balance(args):
    change = {k: v for k, v in (("sibilant_db", args.sibilants), ("breath_db", args.breaths)) if v is not None}
    if not change:
        raise Problem("Give --sibilants or --breaths in dB.")
    return _keep(args, "sibilants and breaths", [(w, server._shape_notes(w.s, w.edits, {str(i): change for i in w.choose(args)})) for w in _opened(args)])


def do_vary(args):
    return _macro(args, "variation", "There are no notes to vary.", kind="vary", cents=args.cents, ms=args.ms)


def do_harmonize(args):
    return _macro(args, "harmony", "No notes sound together with that track.", kind="harmony", steps=args.steps)


def do_tune_hits(args):
    note = None
    if args.to:
        note = _key(args.to)[0]
    if _open(args).s.source != "percussive":
        raise Problem("tune-hits works on percussion sessions.")
    return _macro(args, "tune hits", "None of these hits has a clear note to tune.", kind="tune", note=note)


def do_note(args):
    w = _open(args)
    ids = sorted(_ids(args.notes)) if args.notes else []
    if args.change != "reset" and not ids:
        raise Problem("Say which notes with --notes.")
    if missing := [i for i in ids if i not in w.notes]:
        raise Problem(f"There is no note {missing[0]}.")
    with _undoable(w.sid, f"note {args.change}"):
        d = server.change_notes(w.sid, server.NotesReq(op=args.change, ids=ids, at=args.at, value=args.value, edits=w.edits))
        server.save_desktop_session(w.sid, server.SaveReq(edits=d["edits"], protected=w.protected))
    return {"done": f"note {args.change}", "notes": len(d["notes"])}


def do_copy(args):
    w = _open(args)
    if not args.range and not args.notes:
        raise Problem("Say what to copy with --range or --notes.")
    if args.notes:
        ids = [i for i in w.notes if i in w.choose(args)]
        order = list(w.notes)
        first, last = w.notes[ids[0]], w.notes[ids[-1]]
        before, after = order.index(ids[0]) - 1, order.index(ids[-1]) + 1
        a = max(0.0, w.notes[order[before]].end if before >= 0 else 0.0, first.start - 0.08)        # take the lead-in consonant along
        b = min(w.duration, w.notes[order[after]].start if after < len(order) else w.duration, last.end + 0.06)
        a, b, at = min(a, first.start), max(b, last.end), args.to - (first.start - min(a, first.start))
    else:
        (a, b), at = w.clip(*args.range), args.to
    if not 0 <= at < w.duration - 0.03:
        raise Problem("That lands outside the take. Add room first with: vocalfix length SESSION room --seconds 4")
    old = next((e for e in w.edits if e.method == "paste"), None)
    clips = [*(old.clips if old else []), server.Clip(id=uuid.uuid4().hex[:8], start=a, end=b, at=at, pitch=100 * args.pitch)]
    spans = [(c.at, min(w.duration, c.at + c.end - c.start)) for c in clips]
    fresh = server.Edit(id="note-paste", method="paste", strength=1, clips=clips, start=min(x for x, _ in spans), end=max(y for _, y in spans))
    return _keep(args, "copy", [(w, [e for e in w.edits if e is not old] + [fresh])])


# ---------------------------------------------------------------- fixes
def _fix_row(w, e):
    what = {"auto": "to the key", "original": "to the reference's " + ("pitch line" if e.cover_mode == "curve" else "notes"), "manual": "to chosen notes",
            "curve": "drawn line", "center": "Correct Pitch", "timing": "timing", "notes": "note shape", "paste": "copied parts",
            "transpose": f"transpose {e.transpose / 100:+g}"}[e.method]
    many = {"center": len(e.centering.notes) if e.centering else 0, "notes": len(e.shapes), "paste": len(e.clips), "manual": len(e.targets)}.get(e.method)
    return {"fix": e.id, "from": round(e.start, 2), "to": round(e.end, 2), "what": what, "count": many, "strength": e.timing if e.method == "timing" else e.strength,
            "renderer": e.engine if e.method in (*PITCHED, "center") else None}


def do_fixes(args):
    w = _open(args)
    return [_fix_row(w, e) for e in w.edits]


CHANGEABLE = {"strength": "strength", "renderer": "engine", "engine": "engine", "humanize": "humanize", "vibrato": "vibrato", "drift": "drift", "entry": "entry",
              "exit": "exit", "glide": "transition_ms", "land": "fix_landing", "timing": "timing", "from": "start", "to": "end", "match": "cover_mode"}


def do_change(args):
    w = _open(args)
    if not args.settings:
        raise Problem(f"Say what to change, such as strength=60%. You can change {', '.join(CHANGEABLE)}.")
    olds = [e for e in w.edits if (e.method in (*PITCHED, "center") if args.fix == "all" else e.id == args.fix)]
    if not olds:
        raise Problem(f"There is no fix {args.fix}. List them with: vocalfix fixes" if args.fix != "all" else "There are no pitch fixes yet.")
    if len(olds) > 1 and any(name in ("from", "to") for name, _ in args.settings):
        raise Problem("Change where a fix starts or ends one fix at a time.")
    fresh = {old.id: _changed(w, old, args.settings) for old in olds}
    return _keep(args, f"change {args.fix}", [(w, [fresh.get(e.id, e) for e in w.edits])])


def _changed(w, old, settings):
    new = old.model_dump()
    for name, value in settings:
        if name not in CHANGEABLE:
            raise Problem(f"{name} can't be changed. Use {', '.join(CHANGEABLE)}.")
        new[CHANGEABLE[name]] = value if name in ("renderer", "engine", "match") else value.lower() in ("true", "yes", "1") if name == "land" else _number(name, value)
    if new["cover_mode"] not in ("notes", "curve") or not 0 <= new["strength"] <= 1 or not 0 <= new["timing"] <= 1:
        raise Problem("match is notes or curve, and strength and timing go from 0 to 100%.")
    new["start"], new["end"] = w.clip(new["start"], new["end"])
    return server.Edit(**new)


def do_remove(args):
    w = _open(args)
    gone = {e.id for e in w.edits} if args.fix == ["all"] else set(args.fix)
    if missing := gone - {e.id for e in w.edits}:
        raise Problem(f"There is no fix {sorted(missing)[0]}.")
    out = _keep(args, "remove fixes", [(w, [e for e in w.edits if e.id not in gone])])
    return {"removed": sorted(gone), "session": out["session"]}


# ---------------------------------------------------------------- tracks
def do_tracks(args):
    sid, note = _find(args.session), None
    if sum(map(bool, (args.add, args.harmony, args.set, args.remove))) > 1:
        raise Problem("Do one of --add, --harmony, --set and --remove at a time.")
    if args.add:
        Work(sid)
        note = asyncio.run(server.add_track(sid, _upload(args.add), args.name or args.add.stem, not args.no_line_up))["note"]
    elif args.harmony:
        lead = Work(sid)
        lead.needs_voice()
        d = asyncio.run(server.add_track(sid, None, args.name or f"Harmony {args.harmony:+d}", False))
        try:
            w = Work(d["sid"])
            ids = [i for i, n in w.notes.items() if np.isfinite(n.centre)]
            found = server.macro(w.sid, server.MacroReq(kind="harmony", ids=ids, track=lead.sid, steps=args.harmony, edits=w.edits))["shapes"]
            server.save_desktop_session(w.sid, server.SaveReq(edits=server._shape_notes(w.s, w.edits, found), protected=w.protected))
        except Exception:                               # don't leave a copy that isn't a harmony in the song
            server.set_mix(sid, server.MixReq(tracks=[t for t in d["project"]["tracks"] if t["sid"] != d["sid"]]))
            _discard(d["sid"])
            raise
        note = f"{len(found)} notes moved. Large moves sound less natural, so listen to it."
    elif args.set or args.remove:
        target = _track_named(sid, args.set or args.remove)
        tracks = server._project_of(sid)["tracks"]
        with _undoable(sid, "tracks") if args.set else contextmanager(lambda: (yield))():
            if args.remove:
                tracks = [t for t in tracks if t["sid"] != target]
                note = f"{args.remove} left the song. It is still in vocalfix sessions."
            for name, value in args.settings if args.set else ():
                if name not in ("gain_db", "pan", "mute", "solo", "name"):
                    raise Problem("Use gain_db=, pan=, mute=, solo= or name=.")
                for t in tracks:
                    if t["sid"] == target:
                        t[name] = value if name == "name" else value.lower() in ("true", "yes", "1") if name in ("mute", "solo") else _number(name, value)
            server.set_mix(sid, server.MixReq(tracks=tracks))
        sid = tracks[0]["sid"] if args.remove and sid == target else sid
    project = server._project_of(sid)
    rows = [{"track": t["name"], **{k: t[k] for k in ("gain_db", "pan", "mute", "solo")}, "session": t["sid"]} for t in project["tracks"]] if project else []
    return {"note": note, "tracks": rows} if note else rows or {"tracks": "This session has one track. Add one with --add or --harmony."}


# ---------------------------------------------------------------- results
def _free(path):
    """The path, or the next free name: results never replace a file."""
    out, k = path, 2
    while out.exists():
        out, k = path.with_name(f"{path.stem} {k}{path.suffix}"), k + 1
    return out


def _folder(path):
    path = path.expanduser()
    if path.is_file():
        raise Problem(f"{path} is a file. Give a folder.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def do_export(args):
    w = _open(args)
    if args.parts in ("song", "tracks"):
        d = server.export_tracks(w.sid, server.TracksExportReq(parts="mix" if args.parts == "song" else "tracks", backing=args.with_backing, backing_gain=args.backing_gain))
    else:
        a, b = args.range or (None, None)
        d = server.export(w.sid, server.ExportReq(edits=w.edits, parts=args.parts, start=a, end=b, backing_gain=args.backing_gain))
    made = Path(server.download(w.sid, _name(d["download"])).path)
    out = args.out.expanduser()
    out = _folder(out) / made.name if out.is_dir() or not out.suffix else out
    if out.suffix.lower() != made.suffix:
        raise Problem(f"This export is a {made.suffix} file. Give a folder or a name ending in {made.suffix}.")
    if not out.parent.is_dir():
        raise Problem(f"There is no folder at {out.parent}")
    out = _free(out)
    shutil.copyfile(made, out)
    return {"wrote": str(out), "fixes": len(w.edits)}


def do_send_back(args):
    w = _open(args)
    d = server.send_back(w.sid, server.SendReq(edits=w.edits))
    return {"wrote": d["saved_to"], "replaced_earlier_version": d["updated"], "fixes": len(w.edits)}


def _name(url):
    from urllib.parse import unquote
    return unquote(url.rsplit("/", 1)[-1])


def do_midi(args):
    w = _open(args)
    d = server.export_midi(w.sid, server.MidiReq(edits=w.edits, tempo=args.tempo, tempo_only=args.tempo_only))
    out = _free(args.out.expanduser())
    shutil.copyfile(server.download(w.sid, _name(d["download"])).path, out)
    return {"wrote": str(out)}


# ---------------------------------------------------------------- files: check and mix
def _load(path):
    return core.load_audio(path, SR)


def do_check(args):
    before, after = measure.Heard(_load(args.before)), measure.Heard(_load(args.after))
    r = measure.compare(before, after, measure.Heard(_load(args.reference)) if args.reference else None, within=args.range)
    return {**_comparison(r), **({"details": r} if args.json else {})}


def _stereo(path):
    y = core.load_stereo(path, SR)
    return np.repeat(core.load_audio(path, SR)[:, None], 2, 1) if y is None else y


def do_mix(args):
    y = mixdown.mix(_load(args.vocal), _stereo(args.backing), _load(args.reference) if args.reference else None,
                    vocal_db=args.vocal_db, reference_db=args.reference_db, reverb=args.reverb, target=args.loudness)
    out = _free(args.out.expanduser())
    _write(out, y)
    return {"wrote": str(out), "loudness_lufs": measure.loudness(y), "true_peak_db": measure.true_peak(y)}


def _taken_out(song):
    """(vocal, everything else) of a finished song. Kept in the cache, since references are used again and again."""
    out = core.CACHE_DIR / "vocals" / (hashlib.sha256(song.read_bytes()).hexdigest()[:24] + ".flac")
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        half = out.with_name(f"{uuid.uuid4().hex}.flac")
        try:
            separate.extract_vocals(song, half)
            half.replace(out)
        except RuntimeError as error:
            raise Problem(str(error)) from error
        finally:
            half.unlink(missing_ok=True)
    whole, vocal = _stereo(song).astype(np.float64), _stereo(out).astype(np.float64)
    n = min(len(whole), len(vocal))
    return vocal[:n], whole[:n] - vocal[:n], whole[:n]


def _audited(path, song=False, backing=None):
    if song:
        vocal, backing, whole = _taken_out(path)
    else:
        two = core.load_stereo(path, SR)
        vocal, whole = _load(path) if two is None else two, None
    try:
        return audit.read(vocal, measure.Heard(core.mono(vocal).astype(np.float32)).track.f0, backing, whole)
    except ValueError as error:
        raise ValueError(f"{path.name}: {error}") from error


def do_audit(args):
    if args.separate and args.backing:
        raise Problem("--separate takes the music out of the song itself. Leave --backing out, or give the vocal on its own.")
    if args.separate_reference and not args.reference:
        raise Problem("--separate-reference needs a --reference.")
    if args.matched and not args.before:
        raise Problem("--matched makes the new vocal as loud as the one you give with --before.")
    if args.split and not args.separate:
        raise Problem("--split saves the parts that --separate finds.")
    if args.picture and args.picture.suffix.lower() != ".png":
        raise Problem("Name the picture with .png at the end.")
    backing = _stereo(args.backing) if args.backing else None
    r = _audited(args.vocal, args.separate, backing)
    refs = [_audited(path, args.separate_reference) for path in args.reference or []]
    found, fine, unknown = audit.findings(r, refs, args.separate, args.separate_reference)
    out, notes, old = {}, [], None
    if args.before:
        old = _audited(args.before, args.separate, backing)
        louder_s = None not in (r["s_usual_db"], old["s_usual_db"]) and r["s_usual_db"] > old["s_usual_db"] + 1
        gone = audit.since(found, audit.findings(old, refs, args.separate, args.separate_reference)[0], ("s sounds",) if louder_s else ())
        table, look_out = audit.changes(old, r)
        out = {"look_out": look_out or "No signs of too much.", "what_changed": table, "no_longer_found": gone}
    if not args.json:
        found = [f"{k}. {x['what']} ({x['step']}{', ' + x['since_before'] if 'since_before' in x else ''}). Matters: {x['matters']}. Sure: {x['sure']}. Measured: {x['measured']}. Try: {x['try']}"
                 + (f" At {', '.join(audit.clock(t) for t in x['at_s'])}." if x.get("at_s") else "") for k, x in enumerate(found, 1)]
    out = {**out, "to_change": found or "Nothing stands out in what could be checked. If something still sounds wrong, look at the picture and the numbers, and at the music and the layers.",
           "fine": fine, "not_judged": unknown}
    gap = r["between_phrases_db"]
    if not args.separate and gap is not None and gap > -12:
        notes.append("There is a lot of sound between the phrases. If this is a finished song and not a vocal on its own, use --separate; the numbers mean little otherwise.")
    if args.separate:
        notes.append("The vocal was taken out of the song by a model. Exporting the vocal and the music on their own gives a surer answer.")
    if args.separate_reference or any(map(audit._no_top, refs)):
        notes.append("A reference taken out of a finished song carries that song's effects and lacks its highest part. Treat it as a direction, not a target to match.")
    if args.backing:
        notes.append("The balance is only right if both files are at the levels you mix them at.")
    if args.split:
        folder = _folder(args.split)
        vocal, rest, _ = _taken_out(args.vocal)
        files = {name: _free(folder / f"{args.vocal.stem} {name}.wav") for name in ("vocal", "music")}
        _write(files["vocal"], vocal)
        _write(files["music"], rest)
        out["split"] = [str(path) for path in files.values()]
    if args.matched:
        new, path = _stereo(args.vocal) if core.load_stereo(args.vocal, SR) is not None else _load(args.vocal), _free(args.matched.expanduser())
        want = (old["loudness_lufs"] or 0) - (r["loudness_lufs"] or 0)
        gain = min(want, -0.3 - r["true_peak_db"]) if want > 0 else want
        _write(path, new * 10 ** (gain / 20))
        out["matched"] = str(path)
        if gain < want - 0.1:
            notes.append(f"The matched copy is still {want - gain:.1f} dB quieter: raising it further would clip. Turn the other one down by that much.")
    if args.picture:
        path = _free(args.picture.expanduser())
        audit.picture(path, r, refs, old)
        out["picture"] = str(path)
    numbers = {k: v for k, v in r.items() if k not in ("phrase_levels", "s_worst", "thumps", "bands_db")}
    if args.separate and not args.json:                 # not judged, so not shown as if they were
        for name in ("noise_under_voice_db", "between_phrases_db", "phrase_spread_db", "fall_after_phrases_ms"):
            numbers.pop(name)
    if "in_the_mix" in numbers and not args.json:
        numbers["in_the_mix"] = {k: v for k, v in r["in_the_mix"].items() if k not in ("phrases", "by_band_db")}
    return {**out, "notes": notes, "numbers": r if args.json else numbers, **({"references": refs} if args.json and refs else {})}


# ---------------------------------------------------------------- inspect and tune
LIKELY_SAME = 0.55                  # share of matching pitch under which a reference is probably another song


def _look(w):
    """What a take needs, in numbers and in plain advice."""
    s, advice = w.s, []
    peak, floor, loud = float(np.abs(s.take).max(initial=0)), measure.noise_floor(s.take), measure.loudness(s.take)
    out = {**{k: v for k, v in _status(w).items() if k not in ("session", "title", "fixes", "tracks", "chords")},
           "also_likely_keys": [o["name"] for o in server._session_json(s)["key_options"] if o["name"] != s.an.key["name"]][:3],
           "peak": round(peak, 2), "loudness_lufs": loud, "quietest_parts_db": floor, "from_key": measure.key_pitch(s.an.notes)}
    levels = [v for v in notetools.levels(s.take, s.an.notes).values() if v is not None]
    if levels:
        out["note_levels_spread_db"] = round(float(np.percentile(levels, 90) - np.percentile(levels, 10)), 1)
    if peak >= 0.999:
        advice.append("The recording peaks at full scale, so it may be clipped. Tuning can't undo that: use a cleaner take if there is one.")
    if loud is not None and floor > loud - 20:
        advice.append("The quiet parts are loud: noise, reverb or music may be in the recording. Tuning works best on a dry, clean vocal.")
    if len(s.an.notes) < 3:
        advice.append("Few notes were found. Check that this is a vocal without the band.")
    if w.duration > 5 and out["from_key"]["mean_cents"] and out["from_key"]["mean_cents"] > 35:
        advice.append("Many notes sit far from this key. Confirm the key before tuning to it.")
    if s.orig is not None:
        lag = s.cover_json["lag_ms"] / 1000
        out["sections"] = _sections(w)
        if any(x["singing"] == "alone" for x in out["sections"]):
            advice.append("The take sings where the reference doesn't. Those parts can only follow the key, so check it fits them.")
        offset, ref = measure.shared_offset(lag), _reference(w)
        me = measure.Heard.__new__(measure.Heard)
        me.audio, me.track = s.take, s.an.track
        out["reference_match"] = {"same_melody": measure.same_song(s.an.track, s.tr_or, s.mapping), 
                                  "starts_apart_s": lag, "timing": measure.timing(s.take, s.orig, offset),
                                  "pitch": measure.pitch(s.take, s.an.track, s.orig, s.tr_or, ref.notes, offset)}
        if out["reference_match"]["same_melody"] < LIKELY_SAME:
            advice.append("The reference doesn't follow the same melody. Check that both files are the same part of the same song.")
        if abs(lag) >= 0.15:
            advice.append(f"The take and the reference start {abs(lag):.2f} s apart. If both come from the same project, export them again from the same point.")
    else:
        advice.append("No reference vocal. Tune to the key, or give a melody, and confirm the key with the singer.")
    if s.beats:
        out["chords_in_backing"] = " | ".join(c["name"] for c in server.detect_chords(w.sid)["chords"])
    out["advice"] = advice or ["Nothing stands out."]
    return out


@contextmanager
def _scratch():
    """Work in a throwaway data folder, so looking at a file doesn't add a session."""
    kept = server.APP_DIR, server.LAST_SESSION
    with tempfile.TemporaryDirectory() as folder:
        server.APP_DIR, server.LAST_SESSION = Path(folder), Path(folder) / "last-session.json"
        try:
            yield
        finally:
            server.APP_DIR, server.LAST_SESSION = kept


def do_inspect(args):
    with _scratch():
        return _look(Work(_create(args.take, args.reference, backing=args.backing)))


def _around(spans, keep):
    """The spans without the parts to keep as sung."""
    for a, b in keep:
        spans = [part for x, y in spans for part in ((x, min(y, a)), (max(x, b), y)) if part[1] - part[0] > 0.04]
    return spans


def _key_targets(w):
    """Every note's nearest note of the key, going by what is heard: on a note that slides, the pitch it settles on can
    be nearer to a neighbour."""
    s = w.s
    still, _ = server._plan(s, [])
    return {str(i): float(server.keymod.nearest(s.an.key, server._note_pitch(s, still, n), (n.start + n.end) / 2, s.an.key["offset"]))
            for i, n in w.notes.items() if np.isfinite(n.centre)}


def _whole_notes(w, a, b, near=0.15):
    """A range moved to the nearest note edges, so a held note isn't tuned halfway."""
    a, b = w.clip(a, b)
    edges = np.array([t for n in w.notes.values() for t in (n.start, n.end)])
    snap = lambda t: float(edges[np.argmin(np.abs(edges - t))]) if np.abs(edges - t).min() <= near else t      # noqa: E731
    return (x, y) if (y := snap(b)) - (x := snap(a)) > 0.02 else (a, b)


def _phrases(notes, a, b, gap=0.2, pad=0.03):
    """Runs of singing. What lies between them (breaths, murmurs, room noise) is left as it is."""
    out = []
    for n in notes:
        if n.end <= a or n.start >= b:
            continue
        if out and n.start - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], n.end)
        else:
            out.append([n.start, n.end])
    return [(max(a, x - pad), min(b, y + pad)) for x, y in out]


def _tune_timing(w, wanted, strength, ids):
    """Move each note toward its time. If notes would collide, try again more gently."""
    s = w.s
    onsets = {i: notetools.musical_onset(n, s.raw_f0, s.take) for i, n in w.notes.items() if i in ids}
    where = {i: wanted(i, t) for i, t in onsets.items()}
    for amount in (strength, 0.85 * strength, 0.7 * strength, 0.5 * strength):
        moves = notetools.follow(s.an.notes, onsets, where, amount)
        edits = server._shape_notes(s, w.edits, {str(i): v for i, v in moves.items()}) if moves else w.edits
        try:
            server._plan(s, edits)
        except HTTPException:
            continue
        w.edits = edits
        return round(amount, 2), len(moves)
    return 0.0, 0


def do_tune(args):
    if args.stage:
        return _tune_stage(args)
    if args.take is None:
        raise Problem("Give a take to tune, or --stage for the takes on a stage.")
    if args.takes or args.label or args.note:
        raise Problem("--takes, --label and --note go with --stage.")
    if args.trial:
        args.trial = False
        args.out = args.out or _free(args.take.parent / f"{args.take.stem} trial")
        with _scratch():
            done = do_tune(args)
        return {k: v for k, v in done.items() if k != "session"}
    if args.melody and args.reference:
        raise Problem("Give a reference vocal or a melody, not both. A reference already carries the melody.")
    if args.separate_reference and not args.reference:
        raise Problem("--separate-reference needs --reference.")
    stem = args.take.stem
    tune = melody.read(args.melody.read_bytes(), args.melody.name) if args.melody else None
    out = args.out.expanduser() if args.out else _free(args.take.parent / f"{stem} tuned")
    last = server.LAST_SESSION.read_text() if server.LAST_SESSION.exists() else None
    sid = _create(args.take, args.reference, args.separate_reference, backing=args.backing)
    if args.title:
        server.rename_session(sid, server.TitleReq(title=args.title))
    try:
        return _tune(args, Work(sid), stem, tune, out)
    except Exception:                                   # nothing half-tuned is left among the sessions
        _discard(sid, last)
        raise


def _tune_stage(args):
    """Tune takes on a stage. Every result is a draft beside the others: only the singer keeps one, in the app."""
    if args.take or args.reference or args.backing or args.separate_reference or args.out or args.trial or args.title:
        raise Problem("With --stage, the takes, reference and backing are the stage's own and nothing is exported. "
                      "Leave out the take, --reference, --backing, --out, --title and --trial.")
    stage = _stage(args.stage)
    here = server.takes.state(stage)["takes"]
    wanted = _ids(args.takes) if args.takes else {t["take"] for t in here}
    if missing := sorted(wanted - {t["take"] for t in here}):
        raise Problem(f"There is no take {missing[0]} on this stage. It has {', '.join(str(t['take']) for t in here) or 'none'}.")
    chosen = [t for t in here if t["take"] in wanted]
    tune = melody.read(args.melody.read_bytes(), args.melody.name) if args.melody else None
    made, failed, notes = [], [], []
    with server.takes.working(stage, "Getting ready…") as say:
        sources = {t["take"]: t["versions"][0]["sid"] for t in chosen}
        args.reference = server.takes.read(stage)["reference_path"]
        args.backing = server.takes.read(stage)["backing_path"]
        shared = None
        if not (args.reference or tune):                # takes of one part share a key and a tuning, whatever each was detected as
            for t in here:
                server.takes.preview(t["versions"][0]["sid"])
            shared = server.takes.keys(stage)
            if args.key:
                tonic, scale = _key(args.key)
                args.key = "chromatic" if scale == "chromatic" else f"{server.NAMES[tonic]} {scale}"
            elif shared:
                args.key = shared["use"]
                if not shared["chosen"]:
                    notes.append(_unsure(shared))
        for k, take in enumerate(chosen, 1):
            say(f"Tuning take {take['take']} ({k} of {len(chosen)}), {args.style}…")
            sid = server.takes.new_version(stage, sources[take["take"]], args.label or args.style.capitalize(), args.note)
            try:
                with tempfile.TemporaryDirectory() as folder:
                    mine = copy.copy(args)              # tuning fills in some of the options
                    mine.no_mix = True
                    w = Work(sid)
                    if shared and args.key and not args.backing:
                        tonic, scale = _key(args.key)
                        server.set_key(sid, server.KeyReq(tonic=tonic, scale=scale, reference_hz=440 * 2 ** (shared["offset"] / 1200)))
                    r = _tune(mine, w, Path(take["name"]).stem, tune, Path(folder) / "out")
                label = server.takes.show(sid)
            except (Problem, HTTPException, ValueError) as error:
                server.takes.drop(sid)                  # one take that can't be tuned doesn't stop the others
                failed.append({"take": take["take"], "why": str(getattr(error, "detail", error))})
                continue
            except BaseException:
                server.takes.drop(sid)
                raise
            made.append({"take": take["take"], "version": sid, "label": label, **{k: r[k] for k in ("did", "result", "worth_a_listen", "warnings") if k in r}})
    if not made:
        raise Problem("; ".join(f"Take {f['take']}: {f['why']}" for f in failed))
    out = {"stage": stage, "style": args.style, "made": made, "not_tuned": failed, "notes": notes, "next": LISTEN}
    return out if args.json else {**out, "made": [{"take": m["take"], "version": m["version"], "label": m["label"], **{
        k: v for k, v in m["result"].items() if k.startswith(("notes_from", "timing_from"))}, "worth_a_listen": len(m["worth_a_listen"]),
        "warnings": len(m["warnings"])} for m in made]}


def tune_proposal(sid, args):
    """Tune a session from the start, on a copy the singer can hear and use in the editor."""
    if args.take or args.reference or args.backing or args.separate_reference or args.out or args.trial or args.title or args.takes or args.stage or args.fit_tempo:
        raise Problem("The session has its own take, reference and backing. Leave those options, --takes, --fit-tempo, --out, --title and --trial out.")
    _, info = server._saved(sid)
    if info.get("source", "vocal") != "vocal":
        raise Problem("tune works on vocals. For drums and mixes make a draft, and use transpose, tune-hits, shape and quantize.")
    draft = server.proposals.make(sid, sid, args.label or args.style.capitalize(), args.note, empty=True)
    try:
        args = copy.copy(args)
        args.no_mix, args.reference, args.backing = True, info.get("reference_path"), info.get("backing_path")
        with tempfile.TemporaryDirectory() as folder:
            r = _tune(args, Work(draft), Path(info["take_name"]).stem, None, Path(folder) / "out")
        label = server.proposals.show(draft)
    except BaseException:
        server.takes.drop(draft)
        raise
    return {"version": draft, "label": label, **{k: r[k] for k in ("did", "result", "worth_a_listen", "warnings") if k in r}}


def _style(args):
    """The style's settings, with whatever was asked for on top."""
    style = STYLES[args.style]
    way = "with" if args.reference or args.melody else "alone"
    out = {**{k: v for k, v in style.items() if k not in ("with", "alone")}, "match": "notes", **style[way]}
    return {**out, **{k: v for k in out if (v := getattr(args, k, None)) is not None}}


def _tune(args, w, stem, tune, out):
    sid, style = w.sid, _style(args)
    s, did, warnings = w.s, [], []
    if not w.notes:
        raise Problem("No notes were found in this recording.")
    a, b = w.clip(*args.range) if args.range else (0.0, w.duration)

    keep = sorted(_whole_notes(w, *k) for k in args.keep or ())
    if keep:
        did.append(f"Left as sung: {', '.join(f'{x:.2f}-{y:.2f} s' for x, y in keep)}.")
    kept = {i for i, n in w.notes.items() if any(n.start < y - 0.01 and n.end > x + 0.01 for x, y in keep)}
    inside = {i for i, n in w.notes.items() if n.start >= a and n.end <= b} - kept

    # the song
    if args.key:
        tonic, scale = _key(args.key)
        server.set_key(sid, server.KeyReq(tonic=tonic, scale=scale, reference_hz=440 if args.backing or tune else None))
    elif args.backing or tune:                          # instruments are tuned to A440, whatever the singer drifted to
        now = s.an.key
        server.set_key(sid, server.KeyReq(tonic=now["tonic"] or 0, steps=[(pc - (now["tonic"] or 0)) % 12 for pc in now["scale_pcs"]], reference_hz=440))
        s.an.key["name"] = now["name"]
        server._save_assignment(s)
    if args.fit_tempo and not args.tempo:
        raise Problem("--fit-tempo needs the vocal's own tempo too: --tempo.")
    if args.tempo or args.chords:
        if args.tempo is None:
            args.bar1 = args.bar1 or None
        args.meter = args.meter if args.tempo else None
        w = _set_song(w, args)
        s = w.s
    if not args.key and not args.reference and not tune:
        warnings.append(f"The key was detected as {s.an.key['name']}. If that is wrong, notes were moved to the wrong place: run again with --key.")

    # timing
    for at, name in args.key_change or ():
        tonic, scale = _key(name)
        server.set_key(sid, server.KeyReq(tonic=tonic, scale=scale, at=_number("--key-change", at)))
    timing, tuned_to, alone, apart, far, lone = style["timing"], None, [], [], [], []
    if s.orig is not None:
        alike = measure.same_song(s.an.track, s.tr_or, s.mapping)
        if alike < LIKELY_SAME and not args.force:
            raise Problem(f"The reference doesn't seem to follow the same melody (only {alike:.0%} of the singing agrees). "
                          "Check that both files are the same part of the same song, or add --force.")
        lag = s.cover_json["lag_ms"] / 1000
        shared = measure.shared_offset(lag) == 0 and not args.separate_starts

        def wanted(_, t):
            there = align.counterpart(s.sync, t)
            return there if shared else server._reference_time(s, there)
        alone, apart, far = _parts(w)
        lone = sorted([*alone, *((w.notes[i].start, w.notes[i].end) for i in apart)])
        inside -= {i for i, n in w.notes.items() if i in apart or any(x <= n.start < y for x, y in alone)}
        if style["match"] == "steps":
            tuned_to = {i: _semitone(cents) for i, n in w.notes.items() if i not in apart and (cents := _reference_pitch(s, n)) is not None and np.isfinite(n.centre)}
        did.append(f"The take and the reference {'share a start, so lateness against it is corrected' if shared else f'start {abs(lag):.2f} s apart, and that gap is kept'}.")
    elif tune:
        order = list(w.notes)
        sung = [(w.notes[i].start, w.notes[i].end, w.notes[i].centre / 100) for i in order]
        placed = [(x + args.melody_start, y + args.melody_start, p) for x, y, p in tune]
        if min(y for _, y, _ in placed) > w.duration or max(y for _, y, _ in placed) < sung[0][0]:
            raise Problem("The melody doesn't overlap the singing. Say where it starts with --melody-start.")
        found, octave = melody.match(sung, placed)
        part = {i: j for i, j in zip(order, found) if j is not None}
        far = [i for i, j in part.items() if abs(w.notes[i].centre / 100 - placed[j][2] - octave) > 3]
        if len(far) > len(part) / 3 and not args.force:
            raise Problem("Most notes are far from the melody. Check the file and --melody-start, or add --force.")
        tuned_to = {i: 100 * (placed[j][2] + octave) for i, j in part.items()}
        if octave:
            did.append(f"The melody was moved {octave // 12:+d} octave to fit the voice.")
        firsts = {}
        for i, j in part.items():
            firsts.setdefault(j, i)

        def wanted(i, t):                               # the note that starts a melody note moves to its start
            return placed[part[i]][0] if i in part and firsts[part[i]] == i else None
    if timing and (s.orig is not None or tune):
        amount, count = _tune_timing(w, wanted, timing, inside)
        did.append(f"Timing: {count} notes moved, at {amount:.0%}." if count else "Timing: nothing could be moved safely.")
    elif timing and (grid := server._grid(s)):
        w.division = division = args.division or _division(w)
        found = server.macro(sid, server.MacroReq(kind="quantize", grid="beats", ids=sorted(inside), division=division, strength=timing))["shapes"]
        w.edits = server._shape_notes(s, w.edits, found) if found else w.edits
        did.append(f"Timing: {len(found)} notes moved toward the beat ({grid['tempo']:g} BPM, {division} per beat), at {timing:.0%}.")
    elif args.timing:
        raise Problem("Timing needs something to follow: a reference, a melody, a tempo or a backing.")

    # level, then pitch
    chosen = [i for i, n in w.notes.items() if n.start < b and n.end > a and i not in kept]
    if style["level"]:
        found = server.macro(sid, server.MacroReq(kind="level", ids=chosen, quiet=style["level"], loud=0.7 * style["level"]))["shapes"]
        if found:
            w.edits = server._shape_notes(s, w.edits, found)
            did.append(f"Level: {len(found)} notes evened out.")
    strength = style["pitch"]
    if tuned_to is not None:
        how = {"method": "manual", "targets": {str(i): cents + s.an.key["offset"] for i, cents in tuned_to.items()}}
    else:
        how = {"method": "original", "cover_mode": style["match"]} if s.orig is not None else {"method": "manual", "targets": _key_targets(w)}
    how |= {"humanize": style["humanize"], "vibrato": style["vibrato"], "drift": style["drift"], "entry": style["entry"], "exit": style["exit"],
            "transition_ms": style["glide"]}
    if strength:
        spans = _around(_phrases(s.an.notes, a, b), [*keep, *lone])
        w.edits = [*w.edits, *(server.Edit(id=f"phrase-{k}", start=x, end=y, strength=strength, engine=args.renderer, **how) for k, (x, y) in enumerate(spans, 1))]
        to = "the reference's " + {"curve": "whole pitch line", "notes": "notes", "steps": "notes, each on its semitone"}[style["match"]] if s.orig is not None else "the written melody" if tune else s.an.key["name"]
        own = [(max(x, a), min(y, b)) for x, y in _around(lone, keep) if x < b and y > a]
        by_key = {k: v for k, v in how.items() if k not in ("method", "cover_mode", "targets")}
        w.edits += [server.Edit(id=f"own-{k}", start=x, end=y, strength=STYLES[args.style]["alone"]["pitch"], engine=args.renderer, method="manual", targets=_key_targets(w), **by_key)
                    for k, (x, y) in enumerate(own, 1)]
        if alone:
            did.append(f"No reference at {', '.join(f'{x:.1f}-{y:.1f} s' for x, y in alone)}: tuned to the key there, and the timing left as sung.")
        if apart:
            did.append(f"The reference can't be trusted on {len(apart)} note{'s' * (len(apart) != 1)}, near {_times(w, apart)} s: tuned to the key instead.")
        if far := [i for i in far if a <= w.notes[i].start < b and i not in kept]:
            did.append(f"The take sings other notes than the reference near {_times(w, far)} s: moved to the reference's, by more than 3 semitones. Listen there.")
        did.append(f"Pitch: {len(spans)} phrase{'s' * (len(spans) != 1)} to {to}, at {strength:.0%}, with {args.renderer}.")
        _land(w, [e for e in w.edits if e.method == "manual"])
    w.protected = [{"start": x, "end": y} for x, y in keep]
    server.save_desktop_session(sid, server.SaveReq(edits=w.edits, protected=w.protected))

    # results
    if tuned_to is not None:
        w.goal = ("melody" if tune else "reference", how["targets"])
    w.keep, w.only = keep, args.range
    result = _deliver(w, out, offset=None if s.orig is None or shared else round(lag, 3), fit=args.fit_tempo and (args.tempo, args.fit_tempo), mixes=not args.no_mix)
    did += result.pop("did", [])
    return {"session": sid, "style": args.style, "settings": {k: v for k, v in style.items() if k != "match" or s.orig is not None}, "did": did,
            **{**result, "warnings": warnings + result["warnings"]}}


def _where_heard(w, edits):
    """Where each note sounds after these fixes: {uid: (start, end, onset)}."""
    return {n["i"]: (n["start"], n["end"], n["onset"]) for n in server._heard_notes(w.s, edits) if n["i"] is not None}


def _middle(track, a, b):
    """The pitch heard in the middle of a note, or nan."""
    i, j = int(a * 100), int(b * 100)
    here = track.cents[i + (j - i) // 4:j - (j - i) // 4]
    return float(np.nanmedian(here)) if np.isfinite(here).sum() > 3 else np.nan


def _aims(w, before, after):
    """For work without a reference: how far notes are from their target and from the beat, as heard, before and after."""
    out, key = {}, w.s.an.key
    sides = [(before.track, _where_heard(w, [])), (after.track, _where_heard(w, w.edits))]
    name, targets = getattr(w, "goal", (None, None))
    scale = np.array([pc * 100 + 1200 * o + key["offset"] for o in range(11) for pc in key["scale_pcs"]])
    far = []
    for track, where in sides:
        heard = {i: _middle(track, x, y) for i, (x, y, _) in where.items() if y - x >= 0.1}
        far.append([abs(p - targets[str(i)]) if targets else np.abs(scale - p).min() for i, p in heard.items() if np.isfinite(p) and (not targets or str(i) in targets)])
    if all(far):
        out[f"notes_from_{'melody' if name == 'melody' else 'target' if targets else 'key'}"] = " -> ".join(f"{np.mean(x):.1f}" for x in far) + " cents"
    grid = server._grid(w.s)
    if grid:
        division = _division(w)
        k = np.arange((len(grid["beats"]) - 1) * division + 1) / division
        lines = np.interp(k, np.arange(len(grid["beats"])), grid["beats"])
        out["timing_from_beat"] = " -> ".join(f"{1000 * np.mean([np.abs(lines - on).min() for *_, on in where.values()]):.0f}" for _, where in sides) + f" ms (grid of {division} per beat)"
    return out


def _division(w):
    """8ths or 16ths, from how fast the notes follow each other. When in doubt 16ths, which move notes less."""
    if chosen := getattr(w, "division", None):
        return chosen
    starts = sorted(n.start for n in w.notes.values())
    beat = float(np.median(np.diff(server._grid(w.s)["beats"])))
    return 4 if len(starts) > 3 and np.median(np.diff(starts)) < 0.6 * beat else 2


def _same_stretch(take, tuned, a, b):
    """The part of a range that is the recording itself, sample for sample. Its first moments are a crossfade."""
    i, j = int(a * SR), int(b * SR)
    moved = np.flatnonzero(np.abs(take[i:j] - tuned[i:j]) > 1e-4)
    edges = np.r_[-1, moved, j - i]
    k = int(np.argmax(np.diff(edges)))
    return f"{(i + edges[k] + 1) / SR:.2f}-{(i + edges[k + 1]) / SR:.2f} s" if np.diff(edges)[k] > 0.02 * SR else None


def _deliver(w, out, offset=None, fit=None, mixes=True):
    """Everything to hand over, in one folder."""
    s, did, warnings = w.s, [], []
    stem, reference = Path(s.take_name).stem, _reference(w)
    r = server._render_full(s, w.edits)
    out.mkdir(parents=True, exist_ok=True)
    before, after = measure.Heard(s.take), measure.Heard(r["out"])
    compared = measure.compare(before, after, reference, offset, getattr(w, "only", None))
    result = _comparison(compared)
    if reference is None or hasattr(w, "goal"):
        result = {**_aims(w, before, after), **result}
    final, raw, checked = r["out"], s.take, _worth(w, r)
    if fit and abs(fit[1] - fit[0]) > 0.01:
        song = {k: s.song[k] for k in ("changes", "first", "meter", "downbeat")}
        server.arrange_take(w.sid, server.ArrangeReq(kind="fit", edits=w.edits, song=server.SongReq(source="tempo", tempo=fit[1], **song)))
        w = Work(w.sid)
        s, final, raw = w.s, server._render_full(w.s, w.edits)["out"], w.s.take
        did.append(f"Tempo: stretched from {fit[0]:g} to {fit[1]:g} BPM. Bar 1 is now at {s.song['first']:.2f} s. The numbers are from before the stretch.")
        if not 0.85 <= fit[1] / fit[0] <= 1.18:
            warnings.append("That is a big tempo change, so long notes may sound stretched. Listen to them.")
    files = {"vocal": _free(out / f"{stem} tuned.wav")}
    sf.write(files["vocal"], final, SR, subtype="PCM_24")
    files["before"] = _free(out / f"{stem} before.wav")
    loud = [measure.loudness(x) for x in (raw, final)]
    level = 0.0 if None in loud else min(loud[1] - loud[0], -0.1 - measure.true_peak(raw))      # as loud as the result, so louder doesn't win
    sf.write(files["before"], raw * 10 ** (level / 20), SR, subtype="PCM_24")
    if mixes and (path := server._backing_file(s)):
        backing, others = _stereo(path), []
        project = server._project_of(w.sid)
        for t in server.trackmod.audible(project["tracks"]) if project else ():
            if t["sid"] != w.sid:
                y = sf.read(server._track_audio(server._load(t["sid"])), dtype="float64")[0]
                own = next(x for x in project["tracks"] if x["sid"] == w.sid)
                others.append((core.mono(y), t["gain_db"] - own["gain_db"], t["pan"]))
        beside = s.orig is not None and not s.steps and measure.shared_offset(s.cover_json["lag_ms"] / 1000) == 0 and not offset
        plans = [("mix", final, None, others), ("before mix", raw, None, ()), *([("mix with reference", final, s.orig, others)] if beside else [])]
        for name, vocal, under, voices in plans:
            files[name.replace(" ", "_")] = target = _free(out / f"{stem} {name}.wav")
            sf.write(target, mixdown.mix(vocal, backing, under, others=voices), SR, subtype="PCM_24")
        if others:
            did.append(f"The mix has {len(others)} more track{'s' * (len(others) != 1)}.")
    if kept := getattr(w, "keep", None):
        result["identical_to_the_take"] = ", ".join(filter(None, (_same_stretch(before.audio, after.audio, *k) for k in kept))) or "nothing"
    result.pop("warnings")
    full = {"files": {k: str(v) for k, v in files.items()}, "result": result, "warnings": warnings + compared["warnings"], **checked,
            "remember": "These numbers can't hear. Ask the singer to listen before calling it done."}
    (out / "report.json").write_text(json.dumps({**full, "details": compared}, indent=1, ensure_ascii=False))
    return {**full, **({"did": did} if did else {})}


def do_deliver(args):
    w = _open(args)
    w.needs_voice()
    project = server._project_of(w.sid)
    if project and project["tracks"][0]["sid"] != w.sid:            # the lead is what the others are mixed around
        w = Work(project["tracks"][0]["sid"])
    return {"session": w.sid, **_deliver(w, _folder(args.out))}
