"""The command line: it reaches everything the app can do, and its own reading, matching and measuring is right."""
import json
import re
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from test_note_session import client  # noqa: F401 - fixture
from vocalfix import cli, commands, measure, melody, mixdown, notetools
from vocalfix.app import server

SR = 44100
SOURCE = Path(commands.__file__).read_text()

# What the app's engine offers, and the command that does it. A new route has to be added here, with a command.
REACHED = {
    "POST /api/session": "open", "POST /api/session/{sid}/backing": "backing", "POST /api/session/{sid}/lyrics": "lyrics",
    "GET /api/sessions": "sessions", "POST /api/sessions/{sid}/title": "rename", "POST /api/sessions/{sid}/open": "status",
    "GET /api/sessions/{sid}/package": "pack", "POST /api/sessions/import": "unpack", "POST /api/session/{sid}/replace-take": "replace-take",
    "POST /api/desktop/session/{sid}/save": "fix", "POST /api/session/{sid}/render": "review", "POST /api/session/{sid}/notes": "note",
    "POST /api/session/{sid}/key": "key", "POST /api/session/{sid}/settings": "detection", "POST /api/session/{sid}/events": "sound",
    "POST /api/tempo-map": "song", "POST /api/session/{sid}/song": "song", "POST /api/session/{sid}/arrange": "length",
    "POST /api/session/{sid}/arrange/undo": "length", "POST /api/session/{sid}/chords/detect": "song", "POST /api/session/{sid}/macro": "level",
    "POST /api/session/{sid}/midi": "midi", "POST /api/session/{sid}/export": "export", "GET /api/session/{sid}/download/{name}": "export",
    "POST /api/session/{sid}/tracks": "tracks", "POST /api/session/{sid}/mix": "tracks", "GET /api/session/{sid}/tracks/{track}": "notes",
    "POST /api/session/{sid}/tone": "tone", "POST /api/session/{sid}/together": "shape", "POST /api/session/{sid}/together/undo": "undo",
    "POST /api/session/{sid}/tracks/export": "export", "POST /api/desktop/open-file": "open", "POST /api/session/{sid}/send-back": "send-back",
    "GET /api/stages": "takes", "POST /api/stages": "stage", "GET /api/stages/{stage}": "takes", "POST /api/stages/{stage}/takes": "stage",
    "POST /api/stages/{stage}/tune": "tune", "POST /api/stages/{stage}/key": "takes", "GET /api/stages/{stage}/versions/{sid}": "takes", "POST /api/stages/{stage}/discard": "takes",
    "GET /api/session/{sid}/chain": "chain", "POST /api/session/{sid}/chain/versions": "chain", "POST /api/session/{sid}/chain/versions/{vid}": "chain",
    "POST /api/session/{sid}/chain/versions/{vid}/ideas": "chain", "POST /api/session/{sid}/chain/versions/{vid}/discard": "chain",
    "GET /api/session/{sid}/chain/versions/{vid}": "chain", "POST /api/session/{sid}/chain/export": "chain",
}
ONLY_IN_THE_WINDOW = {
    "GET /api/session/{sid}/audio/{name}": "plays audio in the page", "GET /api/desktop/latest": "start screen", "POST /api/desktop/resume": "start screen",
    "POST /api/session/{sid}/feedback": "a person's ratings and marks",
    "GET /api/stages/{stage}/versions/{sid}/audio": "plays audio in the page", "GET /api/stages/{stage}/audio/{kind}": "plays audio in the page",
    **{f"{m} /api/chat{path}": "the chat panel" for m, path in (("GET", ""), ("POST", "/account"), ("GET", "/at/{place}"), ("POST", "/at/{place}"),
                                                                ("POST", "/at/{place}/stop"), ("POST", "/at/{place}/clear"))},
    **{f"{m} /api/session/{{sid}}/proposals/{{draft}}{path}": "the chat's suggestions, for the singer to hear and decide on" for m, path in (
        ("GET", ""), ("GET", "/audio"), ("POST", "/use"), ("POST", "/back"), ("POST", "/discard"))},
    "GET /api/home": "the Home page; agents list songs with sessions and takes", "GET /api/home/{sid}/wave": "pictures on the Home page",
    "GET /api/home/{sid}/listen": "plays audio in the page",
    "GET /api/chain": "names and limits for the page", "GET /api/session/{sid}/chain/versions/{vid}/audio/{sig}": "plays audio in the page",
    "POST /api/session/{sid}/chain/balance": "how loud the beat plays beside the vocal",
    "POST /api/stages/{stage}/keep": "only the singer keeps a version, after listening",
}


def options(command):
    sub = next(a for a in cli.parser()._actions if a.dest == "command")
    return {a.dest: a for a in sub.choices[command]._actions}


def test_every_engine_feature_has_a_command():
    routes = {f"{m} {r.path}" for r in server.app.routes if getattr(r, "path", "").startswith("/api/") for m in r.methods - {"HEAD"}}
    assert routes == REACHED.keys() | ONLY_IN_THE_WINDOW.keys()
    names = set(next(a for a in cli.parser()._actions if a.dest == "command").choices)
    assert set(REACHED.values()) <= names
    assert names == {n[3:].replace("_", "-") for n in dir(commands) if n.startswith("do_")}


def test_every_choice_the_engine_knows_can_be_asked_for():
    allowed = lambda model, field: set(server.__dict__[model].model_fields[field].annotation.__args__)      # noqa: E731
    assert allowed("NotesReq", "op") - {"restore"} == set(options("note")["change"].choices)                # restore is undo
    assert allowed("ArrangeReq", "kind") - {"fit"} <= set(options("length")["change"].choices)              # fit is song --stretch-vocals
    assert allowed("MacroReq", "grid") == set(options("quantize")["grid"].choices)
    for kind in allowed("MacroReq", "kind"):
        assert f'kind="{kind}"' in SOURCE
    assert allowed("Centering", "grid") == set(options("correct-pitch")["grid"].choices)
    assert set(server.RENDERERS) == set(options("fix")["renderer"].choices)
    assert set(commands._shape_settings()) == set(server.NoteShape.model_fields)
    for method in ("auto", "original", "manual", "curve", "center", "timing", "notes", "paste", "transpose"):
        assert f'"{method}"' in SOURCE
    words = set(re.findall(r"\w+", SOURCE))
    assert set(server.Edit.model_fields) - words == {"curve_bounds"}                # limits a drawn line to the note under the pen


def test_tone_presets_match_the_editor():
    text = (server.STATIC / "tone.js").read_text()
    text = text[text.index("const TONE_PRESETS"):]
    found = {(a or b).strip(): [float(x) for x in values.split(",")] for a, b, values in re.findall(r"(?:'([^']+)'|(\w+)): \[([-\d., ]+)\]", text[:text.index("};")])}
    assert found == {name: values for kind in cli.TONES.values() for name, values in kind.items()}


# ---------------------------------------------------------------- a session, start to finish
@pytest.fixture
def ask(client, monkeypatch, capsys):  # noqa: F811
    def ask(*args, code=0):
        try:
            got = cli.main([str(a) for a in args] + ["--json"])
        except SystemExit as error:
            got = error.code
        out, err = capsys.readouterr()
        assert got == code, err
        return json.loads(out) if code == 0 else err
    ask.sid = client.sid
    return ask


def test_fix_try_keep_and_undo(ask, tmp_path):
    sid = ask.sid
    n = ask("notes", sid)[0]["note"]
    tried = ask("shape", sid, "--notes", n, "gain_db=-6", "--try", tmp_path / "try.wav")
    assert tried["saved"] is False and (tmp_path / "try.wav").exists() and ask("fixes", sid) == []
    ask("shape", sid, "gain_db=-6", "vibrato=0.5", "--notes", n)
    ask("shape", sid, "pitch=100", "--notes", n)
    assert ask("notes", sid)[0]["shaped"] == "pitch=100, vibrato=0.5, gain_db=-6"       # settings add up
    ask("protect", sid, "--range", "0.1-0.2")
    assert ask("undo", sid)["undone"] == "protected phrase"
    ask("undo", sid)
    assert ask("notes", sid)[0]["shaped"] == "vibrato=0.5, gain_db=-6"
    ask("undo", sid)
    assert ask("fixes", sid) == []
    assert "nothing to undo" in ask("undo", sid, code=1)


def test_only_the_named_settings_are_reset(ask):
    sid = ask.sid
    ask("shape", sid, "gain_db=-6", "vibrato=0.5", "--notes", 0)
    for order in (("--reset", "gain_db", "--notes", 0), ("--notes", 0, "--reset", "gain_db"), ("gain_db", "--reset", "--notes", 0)):
        ask("shape", sid, *order)
        assert ask("notes", sid)[0]["shaped"] == "vibrato=0.5"
        ask("undo", sid)


def test_undo_refuses_to_lose_newer_work_from_the_app(ask):
    sid = ask.sid
    ask("shape", sid, "gain_db=-6")
    path = server.APP_DIR / sid / "accepted.json"
    path.write_text("[]")
    assert "changed in the app" in ask("undo", sid, code=1)
    ask("undo", sid, "--force")


def test_wrong_requests_are_explained_and_change_nothing(ask):
    sid = ask.sid
    for args, words in ((("shape", sid, "loudness=3"), "not a note setting"), (("shape", sid, "gain_db=99"), "less than or equal"), (("shape", sid, "gain_db"), "needs a value"), (("shape", sid, "--notes", "999", "gain_db=1"), "no note 999"),
                        (("fix", sid), "Say what to fix"), (("fix", sid, "--range", "0.1-0.5", "--to", "reference"), "no reference"), (("key", sid, "Q minor"), "not a key"),
                        (("song", sid, "--chords", "Am | F"), "tempo first"), (("remove", sid, "nope"), "no fix nope"), (("status", "nobody"), "no session called"),
                        (("export", sid, "/nowhere/x.wav"), "no folder")):
        assert words in ask(*args, code=1)
    assert "not a range" in ask("notes", sid, "--range", "4", code=2)
    assert "unrecognized" in ask("notes", sid, "--loud", code=2)
    assert ask("fixes", sid) == []


def test_exports_never_replace_a_file(ask, tmp_path):
    first, second = (Path(ask("export", ask.sid, tmp_path)["wrote"]) for _ in range(2))
    assert first != second and first.exists() and second.exists()


def test_a_new_fix_takes_over_what_it_covers():
    old = [server.Edit(id="a", start=1, end=2), server.Edit(id="b", start=2.5, end=4), server.Edit(id="t", start=1, end=2, method="timing", anchors=[(1.5, 1.6)])]
    kept = commands._replace_under(old, [server.Edit(id="new", start=0.9, end=3)])
    assert [e.id for e in kept] == ["b", "t", "new"]                 # partly covered pitch and timing stay


def test_a_harmony_of_a_lead_tuned_to_a_reference_can_be_rendered(client):  # noqa: F811
    folder = server.APP_DIR / client.sid
    sf.write(folder / "input-reference.wav", .2 * np.sin(np.arange(2 * SR) * .03), SR)
    info = json.loads((folder / "session.json").read_text())
    (folder / "session.json").write_text(json.dumps({**info, "reference_name": "r.wav", "reference_path": "input-reference.wav"}))
    server._save_json(folder / "accepted.json", [server.Edit(id="o", start=0, end=1, method="original").model_dump()])
    made = client.post(f"/api/session/{client.sid}/tracks", data={"name": "Third"}, files={"unused": ("x", b"")}).json()["sid"]
    assert json.loads((server.APP_DIR / made / "session.json").read_text())["reference_path"] == "input-reference.wav"
    assert (server.APP_DIR / made / "input-reference.wav").exists()


# ---------------------------------------------------------------- reading
def test_keys_pitches_charts_and_ranges():
    assert commands._key("F minor") == (5, "minor") and commands._key("Bb") == (10, "major") and commands._key("Am") == (9, "minor") and commands._key("c# dorian") == (1, "dorian")
    assert commands._cents("G#3") == 5600 and commands._cents("Ab3-20", 5) == 5585 and commands._cents("C-1") == 0
    grid = {"beats": [0, .5, 1, 1.5, 2, 2.5, 3, 3.5, 4], "bar": 0}
    assert commands._chart("Fm | G# . | N | C E", grid, 2, 9) == [{"start": 0, "end": 1, "name": "Fm"}, {"start": 1, "end": 2, "name": "G#"},
                                                                 {"start": 3, "end": 3.5, "name": "C"}, {"start": 3.5, "end": 4, "name": "E"}]
    assert commands._changes("9: 98, 17: ~105") == [{"bar": 9, "tempo": 98, "ramp": False}, {"bar": 17, "tempo": 105, "ramp": True}]
    assert cli.span("1.5-3") == (1.5, 3) and commands._ids("3,5-7") == {3, 5, 6, 7}
    assert cli.share("80%") == cli.share("0.8") == cli.share("80") == .8


def test_melody_files():
    midi = notetools.midi_file([(0.5, 1.0, 60, 90), (1.0, 2.0, 63, 90)], tempo=90)
    assert [(round(a, 2), round(b, 2), n) for a, b, n in melody.read(midi, "m.mid")] == [(.5, 1, 60), (1, 2, 63)]
    assert melody.read(b"start,end,note\n0.5,1,G#3\n1,2,63\n", "m.csv") == [(.5, 1, 56), (1, 2, 63)]
    for bad in (b"MThd\0\0\0\6\0\1\0\1\1\xe0MTrk\0\0\0\x20\0", b"start,end,note\n2,1,C3\n", b""):
        with pytest.raises(ValueError):
            melody.read(bad, "m")


def test_the_melody_finds_its_notes_through_octaves_splits_and_gaps():
    written = [(0, .5, 72), (.5, 1, 74), (1, 1.5, 76), (1.5, 2, 72)]
    sung = [(.05, .3, 60.4), (.3, .5, 59.6), (.6, 1, 62.3), (1.02, 1.4, np.nan), (1.6, 2, 59.8)]
    found, octave = melody.match(sung, written)
    assert found == [0, 0, 1, None, 3] and octave == -12


# ---------------------------------------------------------------- measuring
def _voice(starts, hz=220, seconds=5):
    y, rng = np.zeros(int(seconds * SR), np.float32), np.random.default_rng(2)
    for k, start in enumerate(starts):
        t, i = np.arange(int(.25 * SR)) / SR, int(start * SR)
        y[i:i + len(t)] += .15 * sum(np.sin(2 * np.pi * hz * h * t) / (1 + abs(h - 2 - 3 * (k % 4))) for h in range(1, 14)) * np.exp(-5 * t) * np.minimum(1, t / .003)
        y[i - 900:i] += .03 * rng.standard_normal(900).astype(np.float32)
    return y


def test_timing_is_measured_and_a_wanted_offset_is_not_an_error():
    starts = np.array([.5, .9, 1.4, 1.8, 2.1, 2.7, 3.1, 3.6, 4.0])
    reference, late = _voice(starts), _voice(starts + .06, hz=247)
    assert measure.timing(reference, reference)["mean_ms"] < 2
    assert measure.timing(late, reference)["mean_ms"] == pytest.approx(60, abs=12)
    assert measure.timing(late, reference, offset=.06)["mean_ms"] < 12


def test_marks_left_by_an_edit_are_found():
    clean = _voice([.5, 1, 1.5, 2, 2.5])
    broken = clean.copy()
    broken[int(1.1 * SR)] += .5
    broken[int(2.05 * SR):int(2.05 * SR) + 220] = 0
    assert measure.new_clicks(clean, clean) == [] and measure.holes(clean) == []
    assert any(abs(t - 1.1) < .02 for t in measure.new_clicks(clean, broken))
    assert any(abs(t - 2.05) < .01 for t in measure.holes(broken))


def test_the_mix_is_loud_enough_and_never_clips():
    voice, t = _voice([.5, 1, 1.5, 2, 2.5, 3]), np.arange(6 * SR) / SR
    backing = np.stack([.2 * np.sin(2 * np.pi * 110 * t), .2 * np.sin(2 * np.pi * 165 * t)], 1)
    out = mixdown.mix(voice, backing, reference=voice)
    assert out.shape == (6 * SR, 2) and measure.loudness(out) == pytest.approx(-14, abs=1.5) and measure.true_peak(out) <= -.9
    with pytest.raises(ValueError, match="silent"):
        mixdown.mix(np.zeros(SR), backing)


# ---------------------------------------------------------------- the skill
ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vocalfix"
DOCS = [ROOT / "README.md", *sorted((PLUGIN / "skills").rglob("*.md"))]


def _shown(text):
    """Every full vocalfix command in a document, without comments."""
    code = [line.split("  #")[0] for block in re.findall(r"```sh\n(.*?)```", text, re.S) for line in block.splitlines()]
    code += re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S))
    for line in code:
        m = re.match(r"(?:uv run --locked (?:--project \S+ )?)?vocalfix ([a-z-]+ .+)", line.strip())
        if m:
            yield m[1]


def test_every_command_in_the_documents_is_real():
    import shlex
    shown = [(doc.name, line) for doc in DOCS for line in _shown(doc.read_text())]
    assert len(shown) > 40
    for doc, line in shown:
        words = shlex.split(line)
        for a, b in (("S", "last"), ("A-B", "1-2"), ("FROM=TO", "1.2=1.3"), ("FIX", "phrase-1"), ("SESSION", "last"), ("FOLDER", "out")):
            words = [b if w == a else w for w in words]
        top = cli.parser()
        top.error = lambda message: pytest.fail(f"{doc}: {line}\n{message}")       # noqa: B023
        try:
            _, rest = top.parse_known_args(words)
        except SystemExit:
            pytest.fail(f"{doc}: {line}")
        assert all("=" in w and not w.startswith("-") for w in rest), f"{doc}: {line}"


def test_the_plugin_is_put_together_right():
    claude, codex = (json.loads((PLUGIN / d / "plugin.json").read_text()) for d in (".claude-plugin", ".codex-plugin"))
    assert claude == codex
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    assert (ROOT / market["plugins"][0]["source"]).resolve() == PLUGIN and market["plugins"][0]["name"] == claude["name"]
    for skill in ("vocalfix", "vocal-mix"):
        assert (ROOT / f".agents/skills/{skill}/SKILL.md").read_text() == (PLUGIN / f"skills/{skill}/SKILL.md").read_text()
    for doc in DOCS[1:]:
        for target in re.findall(r"\]\((?!https?:)([^)#]+)?(?:#([\w-]+))?\)", doc.read_text()):
            page = (doc.parent / target[0]) if target[0] else doc
            assert page.exists(), target
            if target[1]:
                assert target[1] in {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", page.read_text(), re.M)}, target


def test_styles_run_from_natural_to_robotic_and_can_be_changed():
    ask = lambda *extra: commands._style(cli.parser().parse_args(["tune", "a.wav", *extra]))      # noqa: E731
    order = [ask("--style", s) for s in cli.STYLES]
    assert [s["pitch"] for s in order] == sorted(s["pitch"] for s in order) and [s["drift"] for s in order] == sorted((s["drift"] for s in order), reverse=True)
    assert ask()["timing"] == 0 and ask("--reference", "r.wav")["timing"] == 1
    assert ask("--reference", "r.wav", "--style", "robotic", "--vibrato", "1", "--timing", "0") | {"vibrato": 1, "timing": 0} == ask("--reference", "r.wav", "--style", "robotic", "--vibrato", "1", "--timing", "0")
    keys = {"match", "pitch", "timing", "level", "humanize", "vibrato", "drift", "entry", "exit", "glide"}
    assert all(set(s) == keys for s in order)


# ---------------------------------------------------------------- found by agents following the skill
def _shaped(client, sid, **shape):  # noqa: F811
    edit = server.Edit(id="note-shape", start=0, end=2, method="notes", strength=1, shapes={"0": shape})
    server._save_json(server.APP_DIR / sid / "accepted.json", [edit.model_dump()])


def test_varying_a_harmony_keeps_it_a_harmony(ask, client):  # noqa: F811
    _shaped(client, ask.sid, pitch=300, dt_start=.05, dt_end=.05)
    ask("vary", ask.sid, "--cents", 6, "--ms", 5)
    shape = server._accepted(server.APP_DIR / ask.sid)[0].shapes["0"]
    assert abs(shape.pitch - 300) <= 6 and shape.pitch != 300 and abs(shape.dt_start - .05) <= .0051


def test_a_note_is_sent_all_the_way_and_the_list_says_what_is_heard(ask):
    first = ask("notes", ask.sid)[0]
    assert first["sung"] == first["now"] == "A3+40"
    ask("fix", ask.sid, "--set", f"{first['note']}=A3")
    assert ask("notes", ask.sid)[0]["now"] in ("A3", "A3+1", "A3-1")


def test_a_short_note_between_others_still_arrives():
    from types import SimpleNamespace

    from vocalfix import core
    from vocalfix.analysis.notes import Note
    cents = np.r_[np.full(60, 5600.), np.full(12, 5960.), np.full(60, 5500.)]
    f0 = core.cents_to_hz(cents)
    track = server.pitchmod.PitchTrack(np.arange(132) / 100, f0, np.ones(132), f0.copy(), np.zeros(132, bool))
    notes = [Note(0, .6, 56, centre=5600., uid=0), Note(.6, .72, 60, centre=5960., uid=1), Note(.72, 1.32, 55, centre=5500., uid=2)]
    s = SimpleNamespace(source="vocal", take=np.zeros(int(1.32 * SR), np.float32), raw_f0=f0, orig=None, steps=[], events=[], shifted={},
                        an=SimpleNamespace(track=track, notes=notes, key={"offset": 0.0, "tonic": 0, "scale_pcs": list(range(12))}))
    w = SimpleNamespace(s=s, notes=notetools.by_uid(notes), edits=[])
    edit = server.Edit(id="n", start=.6, end=.72, method="manual", strength=1, targets={"1": 5800.}, note_scope=[1])
    heard = lambda: server._note_pitch(s, server._plan(s, [edit])[0], notes[1])        # noqa: E731
    before = abs(heard() - 5800)
    commands._land(w, [edit])
    assert abs(heard() - 5800) < 15 and abs(heard() - 5800) <= before
    # read an octave low: a gentle fix still ends in the right octave
    low = server.Edit(id="o", start=0, end=.6, method="manual", strength=.8, targets={"0": 6790.}, note_scope=[0])
    commands._land(w, [low])
    assert server._note_pitch(s, server._plan(s, [low])[0], notes[0]) == pytest.approx(6792, abs=8)


def test_a_kept_part_is_cut_out_at_note_edges():
    from types import SimpleNamespace
    assert commands._around([(0, 5), (6, 9)], [(2, 3), (8.5, 9.5)]) == [(0, 2), (3, 5), (6, 8.5)]
    w = SimpleNamespace(notes={0: SimpleNamespace(start=1.0, end=2.0), 1: SimpleNamespace(start=2.0, end=3.0)}, clip=lambda a, b: (a, b))
    assert commands._whole_notes(w, 1.9, 3.1) == (2.0, 3.0) and commands._whole_notes(w, 1.5, 3.0) == (1.5, 3.0)


def test_folders_are_made_and_every_pitch_fix_can_change_at_once(ask, tmp_path):
    assert Path(ask("export", ask.sid, tmp_path / "new" / "folder")["wrote"]).parent == tmp_path / "new" / "folder"
    ask("fix", ask.sid, "--range", "0-0.9")
    ask("fix", ask.sid, "--range", "1.1-1.9")
    ask("change", ask.sid, "all", "strength=40%")
    assert [f["strength"] for f in ask("fixes", ask.sid)] == [.4, .4]


def test_other_voices_are_in_the_mix():
    lead, other, backing = _voice([.5, 1.5, 2.5]), _voice([1, 2, 3], hz=330), np.full((5 * SR, 2), .0) + .05 * np.sin(np.arange(5 * SR) * .02)[:, None]
    alone, both = mixdown.mix(lead, backing), mixdown.mix(lead, backing, others=[(other, -6, 1)])
    i, j = int(3.05 * SR), int(3.2 * SR)
    assert both[i:j, 1].std() > 1.3 * alone[i:j, 1].std() and both[i:j, 0].std() < both[i:j, 1].std()
