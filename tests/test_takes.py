"""The takes stage: takes lined up, versions as drafts, and nothing kept unless the singer does it."""
import io
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from test_cli import ask  # noqa: F401 - fixture
from test_note_session import client  # noqa: F401 - fixture
from vocalfix import cli, commands
from vocalfix.app import handoff, server

SR = server.SR


@pytest.fixture(autouse=True)
def quick(client, monkeypatch):  # noqa: F811
    """The pitch the fake analysis gives stands in for the tracker on results too."""
    track = server.SESSIONS[client.sid].an.track
    monkeypatch.setattr(server.takes.measure, "Heard", lambda audio, cfg=None: SimpleNamespace(audio=np.asarray(audio, np.float32), track=track, notes=[]))


def _take(seed=1, late=0.0):
    rng = np.random.default_rng(seed)
    y = .2 * np.sin(np.arange(2 * SR) * .03) * (np.arange(2 * SR) % 9000 > 3000) + .001 * rng.standard_normal(2 * SR)
    return np.r_[np.zeros(int(late * SR)), y]


def _file(audio, name="take.wav"):
    out = io.BytesIO()
    sf.write(out, audio, SR, format="WAV")
    return name, out.getvalue()


@pytest.fixture
def stage(client):  # noqa: F811
    d = client.post("/api/stages", files=[("takes", _file(_take(), "one.wav")), ("takes", _file(_take(2, late=.5), "two.wav"))], data={"title": "Verse"})
    assert d.status_code == 200, d.text
    return d.json()


def _tuned(stage, take=0, label="Natural"):
    sid = server.takes.new_version(stage["id"], stage["takes"][take]["versions"][0]["sid"], label)
    server._save_json(server.APP_DIR / sid / "accepted.json", [server.Edit(id="a", start=0, end=.9, method="auto").model_dump()])
    server.takes.show(sid)
    return sid


def test_takes_are_lined_up_and_stay_off_the_session_list(client, stage):  # noqa: F811
    assert [t["name"] for t in stage["takes"]] == ["one.wav", "two.wav"]
    assert stage["takes"][0]["note"] is None and "earlier" in stage["takes"][1]["note"]
    a, b = (server.core.load_audio(server.APP_DIR / t["versions"][0]["sid"] / "take.wav", SR) for t in stage["takes"])
    assert abs(server.trackmod.find_lag(b, a, SR)) < .02
    assert [s["sid"] for s in client.get("/api/sessions").json()] == [client.sid]
    assert client.get("/api/desktop/latest").json()["sid"] == client.sid


def test_a_version_becomes_a_session_only_when_it_is_kept(client, stage):  # noqa: F811
    sid, root = _tuned(stage), f"/api/stages/{stage['id']}"
    client.post(f"/api/sessions/{sid}/open", json={})
    assert json.loads(server.LAST_SESSION.read_text())["sid"] == client.sid                 # looking at a draft is not opening a session
    assert [s["sid"] for s in client.get("/api/sessions").json()] == [client.sid]
    kept = client.post(root + "/keep", json={"sid": sid}).json()
    assert kept["title"] == "Verse: take 1, natural"
    now = client.get(root).json()
    assert now["kept"] == sid and [v["kept"] for v in now["takes"][0]["versions"]] == [False, True]
    assert {s["sid"] for s in client.get("/api/sessions").json()} == {client.sid, sid}
    assert len(client.post(f"/api/sessions/{sid}/open", json={}).json()["edits"]) == 1
    assert client.post(root + "/discard", json={"sid": sid}).status_code == 400             # it is a session now
    assert client.post(root + "/discard", json={"sid": stage["takes"][0]["versions"][0]["sid"]}).status_code == 400


def test_the_preview_follows_a_change_from_another_program(client, stage):  # noqa: F811
    sid, root = _tuned(stage), f"/api/stages/{stage['id']}"
    find = lambda: next(v for t in client.get(root).json()["takes"] for v in t["versions"] if v["sid"] == sid)     # noqa: E731
    first, sound = find(), client.get(f"{root}/versions/{sid}/audio").content
    assert first["numbers"]["against"] == "key"
    shape = server.Edit(id="note-shape", start=0, end=2, method="notes", strength=1, shapes={"0": {"gain_db": -12}}).model_dump()
    server._save_json(server.APP_DIR / sid / "accepted.json", [shape])                      # not through this server
    changed = find()
    assert changed["sig"] != first["sig"] and changed["numbers"] is None
    assert client.get(f"{root}/versions/{sid}/audio").content != sound and find()["numbers"]
    assert len(list((server.APP_DIR / sid).glob("preview-*.wav"))) == 1


def test_versions_have_their_own_names_and_go_with_their_take(client, stage):  # noqa: F811
    made = [_tuned(stage), _tuned(stage), _tuned(stage, take=1)]
    root = f"/api/stages/{stage['id']}"
    now = client.get(root).json()
    assert [[v["label"] for v in t["versions"]] for t in now["takes"]] == [["As sung", "Natural", "Natural 2"], ["As sung", "Natural"]]
    client.post(root + "/discard", json={"sid": made[0]})
    left = client.post(root + "/discard", json={"sid": stage["takes"][1]["versions"][0]["sid"]}).json()
    assert [[v["label"] for v in t["versions"]] for t in left["takes"]] == [["As sung", "Natural 2"]]
    assert not (server.APP_DIR / made[2]).exists() and (server.APP_DIR / made[1]).exists()


def test_other_sessions_and_made_up_names_are_out_of_reach(client, stage):  # noqa: F811
    root = f"/api/stages/{stage['id']}"
    for sid in (client.sid, "../" + client.sid, "nothing"):
        assert client.post(root + "/discard", json={"sid": sid}).status_code == 404
        assert client.post(root + "/keep", json={"sid": sid}).status_code == 404
    for name in ("..", "../..", "abc", stage["id"] + "/.."):
        with pytest.raises(server.HTTPException):
            server.takes.folder_of(name)
    assert (server.APP_DIR / client.sid).exists()


def test_a_file_that_is_not_audio_leaves_nothing_behind(client):  # noqa: F811
    before = {p.name for p in server.APP_DIR.iterdir()}
    bad = client.post("/api/stages", files=[("takes", _file(_take())), ("takes", ("broken.wav", b"not audio"))])
    assert bad.status_code == 400 and "broken.wav" in bad.json()["detail"]
    assert {p.name for p in server.APP_DIR.iterdir()} - before <= {"stages"} and client.get("/api/stages").json() == []


def test_a_packed_version_does_not_join_the_stage_again(client, stage):  # noqa: F811
    sid = _tuned(stage)
    package = client.get(f"/api/sessions/{sid}/package").content
    fresh = client.post("/api/sessions/import", files={"file": ("s.zip", package)}).json()["sid"]
    assert "stage" not in json.loads((server.APP_DIR / fresh / "session.json").read_text())
    assert len(server.takes.members(stage["id"])) == 3


# ---------------------------------------------------------------- from the command line
def test_the_command_line_tunes_drafts_and_cannot_keep(ask, client, tmp_path, monkeypatch):  # noqa: F811
    paths = []
    for k in (1, 2):
        paths.append(tmp_path / f"t{k}.wav")
        sf.write(paths[-1], _take(k), SR)
    made = ask("stage", *paths, "--title", "Chorus")
    assert [v["label"] for v in made["versions"]] == ["As sung", "As sung"] and made["singer_kept"] == "nothing yet"

    def tune(args, w, stem, melody, out):
        if w.s.take_name == "t2.wav" and args.style == "tight":
            raise cli.Problem("No notes were found in this recording.")
        assert args.key == "C major"                    # one key for all takes
        server.save_desktop_session(w.sid, server.SaveReq(edits=[server.Edit(id="p", start=0, end=.9, method="auto")]))
        return {"did": [], "result": {"notes_from_key": "40.0 -> 5.0 cents"}, "worth_a_listen": [], "warnings": []}
    monkeypatch.setattr(commands, "_tune", tune)
    first = ask("tune", "--stage", "last", "--style", "natural", "--note", "Light touch")
    assert [(m["take"], m["label"]) for m in first["made"]] == [(1, "Natural"), (2, "Natural")]
    second = ask("tune", "--stage", "Chorus", "--style", "tight")
    assert [m["take"] for m in second["made"]] == [1] and second["not_tuned"][0]["take"] == 2
    assert "no take 5" in ask("tune", "--stage", "last", "--takes", "5", code=1)
    assert "stage's own" in ask("tune", paths[0], "--stage", "last", code=1)
    sid = first["made"][0]["version"]
    copy = ask("draft", sid, "--label", "Softer")
    ask("shape", copy["version"], "gain_db=-6", "--notes", 0)
    assert len(ask("fixes", copy["version"])) == 2 and len(ask("fixes", sid)) == 1          # the one that was heard is as it was
    assert not list((server.APP_DIR / copy["version"]).glob("cli-history/*")) or ask("undo", copy["version"])["more_to_undo"] == 0
    assert ask("sessions") == [s for s in ask("sessions") if s["session"] == client.sid]
    stage = made["stage"]
    assert server.takes.state(stage)["working"] == [] and server.takes.state(stage)["kept"] is None
    # keeping remembers the file, so the result can go back beside it
    server.takes.keep(stage, sid)
    assert handoff.read(server.APP_DIR / sid)["file"] == str(paths[0].resolve())
    assert ask("takes", stage)["singer_kept"] == sid
    assert not re.search(r"takes\.keep\(", (commands.__file__ and open(commands.__file__).read()))


def test_a_stage_that_fails_half_way_is_not_left_there(ask, tmp_path):  # noqa: F811
    good, bad = tmp_path / "good.wav", tmp_path / "bad.wav"
    sf.write(good, _take(), SR)
    bad.write_bytes(b"nothing to hear")
    assert "bad.wav" in ask("stage", good, bad, code=1)
    assert ask("takes", "--list") == []


def test_tuning_from_the_window_reports_what_went_wrong(client, stage, monkeypatch):  # noqa: F811
    import sys
    real, seen = server.takes.subprocess.Popen, []

    def popen(command, **kw):
        seen.append(command)
        return real([sys.executable, "-c", "import sys; print('vocalfix: That key is unknown.', file=sys.stderr); sys.exit(1)"], **kw)
    monkeypatch.setattr(server.takes.subprocess, "Popen", popen)
    root = f"/api/stages/{stage['id']}"
    assert client.post(root + "/tune", json={"style": "tight", "key": "--force", "takes": [1]}).json()["working"]
    assert seen[0][3:] == ["tune", "--stage", stage["id"], "--style", "tight", "--key=--force", "--takes", "1"]
    server.takes.JOBS[stage["id"]]["process"].wait(20)
    now = client.get(root).json()
    assert now["problem"] == "That key is unknown." and now["working"] == []
    assert client.post(root + "/tune", json={"style": "loud"}).status_code == 422
