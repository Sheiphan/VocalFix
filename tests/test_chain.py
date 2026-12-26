"""The vocal chain: fitted to the voice, inside its limits, and never making S sounds louder than they were."""
import io
import json
import re
import zipfile
from types import SimpleNamespace

import numpy as np
import pyloudnorm
import pytest
import soundfile as sf

from test_audit import LINES, SR, heard, voice
from test_cli import ask  # noqa: F401 - fixture
from test_note_session import client  # noqa: F401 - fixture
from vocalfix import audit, chain
from vocalfix.app import server, tools

SHARP = {"s_db": -4, "hole_db": -14, "line_db": (0, 3, -3, 2, -2, 3, -1)}


@pytest.fixture(scope="module")
def sharp():
    return voice(**SHARP)


# ---------------------------------------------------------------- the engine
@pytest.mark.parametrize("vibe", chain.VIBES)
def test_every_vibe_fits_the_voice_and_its_parts_add_up(sharp, vibe):
    audio, f0 = sharp
    before = audit.read(audio, f0)
    made = chain.suggest(before, vibe, 1.0)
    out = chain.render(audio, f0, made, 100)
    assert made == chain.tidy(made) and not [s for s in made["steps"].values() if s["on"] and not s["why"]]
    assert np.allclose(out["dry"] + out["space"] + out["moments"], out["finished"])
    assert np.isfinite(out["finished"]).all() and np.abs(out["finished"]).max() <= 10 ** (chain.CEILING_DB / 20) + 1e-6
    assert len(out["prepared"]) == len(audio) and np.array_equal(out["dry"][:, 0], out["dry"][:, 1])
    if vibe != "lo-fi":                                 # which has no top left to measure
        after = audit.read(out["dry"][:len(audio), 0], f0)
        assert after["s_usual_db"] < before["s_usual_db"] - 2
        assert .1 < after["phrase_spread_db"] < before["phrase_spread_db"]


def test_repairs_follow_the_measurements():
    plain, faulty = chain.suggest(heard(), "clean")["steps"], chain.suggest(heard(**SHARP), "clean")["steps"]
    assert plain["sibilants"]["db"] == 0 and faulty["sibilants"]["db"] >= 4
    assert not plain["presence"]["on"] and 2 <= faulty["presence"]["db"] <= 4 and faulty["presence"]["hz"] == 3150
    airy = chain.suggest(heard(**SHARP), "airy")["steps"]
    assert airy["tone"]["air_db"] == 0 and "S sounds" in airy["tone"]["why"]                # the voice is sharp enough already


def test_the_amount_grows_the_feeling_and_leaves_the_repairs():
    r = heard(**SHARP)
    none, some, all_ = (chain.suggest(r, "dreamy", a)["steps"] for a in (0, .4, 1))
    assert {k for k, s in none.items() if s["on"]} <= set(chain.REPAIRS) and none["sibilants"]["on"]
    assert some["room"]["db"] < all_["room"]["db"] and some["compress"]["db"] < all_["compress"]["db"]
    assert some["sibilants"] == all_["sibilants"]
    said = [x["why"] for v in chain.VIBES for x in chain.suggest(r, v, .5)["steps"].values()]
    assert not [w for w in said if re.search(r"\d\.\d\d\d", w)]                          # not "about 11.3333 is usual"


def test_a_chain_with_nothing_on_gives_back_the_vocal(sharp):
    audio, f0 = sharp
    out = chain.render(audio, f0, {"steps": {}})
    assert np.allclose(out["finished"][:, 0], audio) and np.allclose(out["prepared"], audio) and not out["space"].any()


def test_made_up_settings_are_refused_or_kept_inside_the_limits():
    made = chain.tidy({"steps": {"presence": {"on": True, "db": 99}, "echo": {"db": -99}}, "amount": 7})
    assert made["steps"]["presence"]["db"] == 6 and made["steps"]["echo"]["db"] == -40 and made["amount"] == 1
    for bad in ({"steps": {"flanger": {}}}, {"steps": {"room": {"size": 3}}}, {"steps": {"echo": {"note": "1/3"}}}, {"steps": {"tone": {"air_db": float("nan")}}},
                {"moments": [{"kind": "stutter", "start": 1, "end": 2}]}, {"moments": [{"kind": "echo", "start": 2, "end": 1}]}):
        with pytest.raises(ValueError):
            chain.tidy(bad)


def _level(x, a, b):
    return 20 * np.log10(np.sqrt((x[int(a * SR):int(b * SR)] ** 2).mean()) + 1e-9)


def test_moments_sound_where_they_belong(sharp):
    audio, f0 = sharp
    line = LINES[3]
    made = lambda kind, **steps: chain.render(audio, f0, {"steps": steps, "moments": [chain.moment(kind, *line)]}, 120)      # noqa: E731
    for kind in ("echo", "bloom"):
        got = made(kind)["moments"]
        assert _level(got, line[1] + .3, line[1] + .9) > -60 and not got[:int((line[1] - 1) * SR)].any()
    swell = made("reverse")["moments"]
    assert _level(swell, line[0] - .3, line[0]) > _level(swell, line[0] - 1.1, line[0] - .8) + 6 and _level(swell, line[0] + .1, line[1]) < -90
    room = {"room": {"on": True, "db": -12}}
    assert _level(made("dry", **room)["space"], line[0] + .2, line[1] - .2) < -100 < _level(chain.render(audio, f0, {"steps": room})["space"], line[0] + .2, line[1] - .2)
    small = made("telephone")["dry"][:, 0]
    low = lambda x: _level(audit._band(x, 180, 260), line[0] + .3, line[1] - .3)           # noqa: E731
    assert low(small) < low(audio) - 10 and np.allclose(small[:int(line[0] * SR) - SR // 5], audio[:int(line[0] * SR) - SR // 5])


def test_a_hard_consonant_does_not_pop_out_of_a_dense_vocal(sharp):
    audio, f0 = sharp[0].copy(), sharp[1]
    at = int((LINES[4][0] - .03) * SR)
    audio[at:at + 300] += np.hanning(300) * np.abs(audio).max() * np.random.default_rng(3).uniform(-1, 1, 300)
    out = np.abs(chain.voice(audio, f0, chain.suggest(audit.read(audio, f0), "in your face"))["voice"])
    assert out[at - 200:at + 500].max() < 1.2 * np.percentile(out, 99.9)


def test_ideas_wait_for_gaps_and_leave_most_of_them_empty():
    lines = [(0, 2), (2.2, 4), (5.2, 8), (8.2, 10), (14, 16), (16.3, 18), (19.4, 22)]
    got = chain.ideas(lines, 120)
    assert {m["kind"] for m in got} == {"echo", "bloom", "reverse"}
    assert not [m for m in got if m["end"] == 2] and [m["start"] for m in got if m["kind"] == "reverse"][-1] == 14
    assert chain.ideas([(0, 2), (2.2, 4), (4.2, 6)], 120) == []


def test_the_card_names_real_settings():
    made = chain.suggest(heard(**SHARP), "melancholy")
    text = chain.card(made, heard(**SHARP), 120, "Song", 3.0)
    assert "750 ms (1/4 dotted)" in text and "Fruity Parametric EQ 2" in text and "S sounds down" in text and "3 dB over the beat" in text


# ---------------------------------------------------------------- the page
@pytest.fixture
def song(client, monkeypatch, sharp):  # noqa: F811
    """A session whose tuned vocal is the made-up voice."""
    audio, f0 = sharp
    s = server.SESSIONS[client.sid]
    monkeypatch.setattr(server.chains, "HEARD", {})
    monkeypatch.setattr(server.chains, "VOICES", {})
    monkeypatch.setattr(server.chains.measure, "Heard", lambda a, cfg=None: SimpleNamespace(track=SimpleNamespace(f0=f0)))
    monkeypatch.setattr(server, "_render_full", lambda s, edits: {"out": audio * (0.5 if edits else 1)})
    client.root = f"/api/session/{client.sid}/chain"
    client.folder = s.dir
    return client


def test_versions_are_made_changed_and_kept_with_the_session(song):
    d = song.post(song.root + "/versions", json={"vibe": "warm"}).json()
    vid = d["made"]
    assert [v["label"] for v in d["versions"]] == ["Tuned only", "Warm"]
    first = song.get(f"{song.root}/versions/{vid}").json()
    assert first["check"]["after"]["s_usual_db"] < first["check"]["before"]["s_usual_db"]
    sound = song.get(f"{song.root}/versions/{vid}/audio/{first['sig']}")
    assert sf.info(io.BytesIO(sound.content)).channels == 2
    d = song.post(f"{song.root}/versions/{vid}", json={"settings": {"room.db": -12, "echo.on": False}}).json()
    v = d["versions"][1]
    assert v["sig"] != first["sig"] and v["chain"]["steps"]["room"]["db"] == -12 and not v["chain"]["steps"]["echo"]["on"]
    v = song.post(f"{song.root}/versions/{vid}", json={"amount": 1.0}).json()["versions"][1]       # what was set by hand stays
    assert v["chain"]["steps"]["room"]["db"] == -12 and v["chain"]["amount"] == 1
    v = song.post(f"{song.root}/versions/{vid}", json={"reset": True}).json()["versions"][1]
    assert v["chain"]["steps"]["room"]["db"] != -12 and v["own"] == {}
    assert song.post(f"{song.root}/versions/{vid}", json={"settings": {"room.size": 3}}).status_code == 400
    copied = song.post(song.root + "/versions", json={"source": vid}).json()
    assert [v["label"] for v in copied["versions"]] == ["Tuned only", "Warm", "Warm 2"]
    left = song.post(f"{song.root}/versions/{vid}/discard", json={}).json()
    assert [v["label"] for v in left["versions"]] == ["Tuned only", "Warm 2"] and not list(song.folder.glob(f"chain-{vid}-*"))


def test_a_version_follows_new_fixes(song):
    vid = song.post(song.root + "/versions", json={"vibe": "clean"}).json()["made"]
    before = song.get(f"{song.root}/versions/{vid}").json()
    edit = server.Edit(id="a", start=0, end=.9, method="auto").model_dump()
    song.post(f"/api/desktop/session/{song.sid}/save", json={"edits": [edit], "protected": []})
    d = song.get(song.root).json()
    after = song.get(f"{song.root}/versions/{vid}").json()
    assert d["fixes"] == 1 and after["sig"] != before["sig"] and after["lufs"] == pytest.approx(before["lufs"] - 6, abs=.3)


def test_a_vocal_that_is_too_short_is_said_plainly(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server.chains.measure, "Heard", lambda a, cfg=None: SimpleNamespace(track=SimpleNamespace(f0=np.zeros(200))))
    r = client.get(f"/api/session/{client.sid}/chain")
    assert r.status_code == 400 and "less than a second" in r.json()["detail"]


def test_export_gives_files_that_start_and_end_together(song, tmp_path):
    vid = song.post(song.root + "/versions", json={"vibe": "dreamy"}).json()["made"]
    folder = tmp_path / "project"
    folder.mkdir()
    ask_for = {"version": vid, "parts": ["finished", "prepared", "dry", "space", "moments", "tuned", "card"], "folder": str(folder)}
    d = song.post(song.root + "/export", json=ask_for).json()
    assert len(d["files"]) == 6 and not [f for f in d["files"] if "moments" in f]           # there are none in this one
    with zipfile.ZipFile(io.BytesIO(song.get(d["download"]).content)) as z:
        waves = {n: sf.read(io.BytesIO(z.read(n)))[0] for n in z.namelist() if n.endswith(".wav")}
    assert len({len(y) for y in waves.values()}) == 1 and waves["in - Dreamy - prepared.wav"].ndim == 1
    assert np.abs(waves["in - Dreamy - without space.wav"] + waves["in - Dreamy - echo and reverb.wav"] - waves["in - Dreamy - finished.wav"]).max() < 1e-6
    song.post(song.root + "/export", json=ask_for)
    assert len(list(folder.iterdir())) == 12                # the first ones are still there
    assert song.post(song.root + "/export", json={**ask_for, "parts": ["mix"]}).status_code == 400


def test_the_beat_sits_where_the_singer_put_it(song):
    n, t = 24 * SR, np.arange(24 * SR) / SR
    wav = io.BytesIO()
    sf.write(wav, .3 * np.sin(2 * np.pi * 300 * t[:n]), SR, format="WAV")
    song.post(f"/api/session/{song.sid}/backing", files={"backing": ("beat.wav", wav.getvalue())})
    vid = song.post(song.root + "/versions", json={"vibe": "clean"}).json()["made"]
    levels = []
    for db in (0, 6):
        assert song.post(song.root + "/balance", json={"db": db}).json() == {"balance": db}
        s, _, h = server.chains.heard(song.sid)
        out = server.chains.rough_mix(s, h, chain.render(h.audio, h.f0, server.chains.read(song.sid)["versions"][0]["chain"])["finished"], db)
        levels.append(_level(audit._band(out, 290, 310), 3.4, 3.9) - _level(audit._band(out, 215, 225), 1.2, 2.8))
    assert vid and levels[0] - levels[1] == pytest.approx(6, abs=.5)


def test_versions_are_measured_as_they_play_from_two_speakers(song):
    vid = song.post(song.root + "/versions", json={"vibe": "clean"}).json()["made"]
    meter = pyloudnorm.Meter(SR)
    for v in ("tuned", vid):
        d = song.get(f"{song.root}/versions/{v}").json()
        y = sf.read(io.BytesIO(song.get(f"{song.root}/versions/{v}/audio/{d['sig']}").content), always_2d=True)[0]
        left, right = y[:, 0], y[:, -1]                 # a file with one channel plays from both
        assert d["lufs"] == pytest.approx(meter.integrated_loudness(np.stack([left, right], 1)), abs=.06)
    kept = next(song.folder.glob("chain-tuned-*.json"))
    server._save_json(kept, {"lufs": -99, "sig": kept.stem[-12:]})                        # measured by an older version
    assert song.get(f"{song.root}/versions/tuned").json()["lufs"] > -60


def test_one_channel_and_two_the_same_measure_alike(sharp):
    audio, f0 = sharp
    one, two = (server.chains._shown(y, f0 > 0, {}) for y in (audio, np.stack([audio, audio], 1)))
    assert (one["lufs"], one["sung_db"], one["peak_db"]) == (two["lufs"], two["sung_db"], two["peak_db"])


def test_a_session_file_cannot_bring_in_anything_odd(song):
    good = chain.suggest(heard(), "clean")
    server._save_json(song.folder / "chain.json", {"balance": "loud", "versions": []})
    assert server.chains.read(song.sid) == {"versions": [], "balance": 3.0}
    server._save_json(song.folder / "chain.json", {"balance": 99, "versions": [
        {"id": "../../x", "label": "a", "chain": good}, {"id": "0123abcd", "label": "b" * 99, "chain": good, "by": "nobody"}, {"id": "0123abce", "label": "c", "chain": {"steps": {"rm": {}}}}, 7]})
    kept = server.chains.read(song.sid)
    assert kept["balance"] == 15 and [(v["id"], len(v["label"]), v["by"]) for v in kept["versions"]] == [("0123abcd", 40, "singer")]
    for bad in ("..%2F..%2Fsession", "zzzzzzzz"):
        assert song.get(f"{song.root}/versions/{bad}/audio/000000000000").status_code == 404


def test_versions_travel_with_a_session_file(song):
    song.post(song.root + "/versions", json={"vibe": "airy"})
    package = song.get(f"/api/sessions/{song.sid}/package").content
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        assert [n for n in z.namelist() if n.endswith("chain.json")]
        assert not [n for n in z.namelist() if "chain-" in n]


# ---------------------------------------------------------------- agents
def test_the_command_adds_versions_and_leaves_the_singers_alone(song, ask, tmp_path):  # noqa: F811
    vid = song.post(song.root + "/versions", json={"vibe": "warm"}).json()["made"]
    before = server.chains.read(song.sid)["versions"][0]
    made = ask("chain", song.sid, "--from", vid, "--set", "room.db=-15", "--set", "echo.on=no", "--moment", "echo=3", "--label", "Closer", "--note", "Less room")
    after = {v["id"]: v for v in server.chains.read(song.sid)["versions"]}
    assert after[vid] == before and made["label"] == "Closer" and made["moments"][0]["kind"] == "echo" and after[made["version"]]["by"] == "agent"
    assert made["measured"]["after"]["s_usual_db"] < made["measured"]["before"]["s_usual_db"]
    shown = ask("chain", song.sid)
    assert len(shown["lines"]) == 7 and [v["label"] for v in shown["versions"]] == ["Warm", "Closer"]
    assert "no line 99" in ask("chain", song.sid, "--moment", "echo=99", code=1) and "no vibe" in ask("chain", song.sid, "--vibe", "spooky", code=1)
    assert len(ask("chain", song.sid, "--version", vid, "--export", tmp_path / "out")["wrote"]) == 6


def test_the_chat_can_propose_but_not_discard_or_write_files(song, tmp_path):
    vid = song.post(song.root + "/versions", json={"vibe": "warm"}).json()["made"]
    desk = tools.Desk("session-" + song.sid)
    say = lambda *words: (r := desk.call("vocalfix", {"arguments": ["chain", song.sid, *words]}))["content"][0]["text"] + ("!" if r.get("isError") else "")     # noqa: E731
    assert say("--vibe", "airy", "--label", "Light").endswith("same loudness.")
    assert say("--discard", vid).endswith("!") and say("--version", vid, "--export", str(tmp_path / "x")).endswith("!") and not (tmp_path / "x").exists()
    for _ in range(tools.MOST_CHAINS - 1):
        say("--vibe", "clean")
    assert "enough versions" in say("--vibe", "warm")
    assert tools.Desk("home").call("vocalfix", {"arguments": ["chain", song.sid]})["isError"]
    page = server.chat._page("session-" + song.sid, server.chat.Playing(sid=vid, page="chain", loop=(1, 2)))
    assert "Vocal chain page" in page and "listening to Warm" in page and "looping 1.00 to 2.00" in page
    assert len(server.chat._show("session-" + song.sid)["chains"]) == 1 + tools.MOST_CHAINS


def test_the_page_uses_what_the_engine_offers(client):  # noqa: F811
    about = client.get("/api/chain").json()
    assert [v["id"] for v in about["vibes"]] == list(chain.VIBES) and list(about["steps"]) == list(chain.STEPS) and set(about["moments"]) == set(chain.MOMENTS)
    text = (server.STATIC / "chain.js").read_text()
    assert set(json.loads(json.dumps(list(chain.MOMENTS)))) <= {w for w in chain.MOMENTS if w + ":" in text}      # each kind has its colour
