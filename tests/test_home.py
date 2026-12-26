"""The Home page: all work in one list, a picture and the sound of each, and dates that only move when something changed."""
import os

import numpy as np

from test_note_session import client  # noqa: F401 - fixture
from test_takes import quick, stage  # noqa: F401 - fixtures
from vocalfix.app import server


def test_songs_and_takes_share_one_list_newest_first(client, stage):  # noqa: F811
    work = client.get("/api/home").json()
    assert {item["kind"] for item in work} == {"session", "takes"}
    assert [item["changed"] for item in work] == sorted((item["changed"] for item in work), reverse=True)
    takes = next(item for item in work if item["kind"] == "takes")
    assert (takes["title"], takes["takes"], takes["kept"]) == ("Verse", 2, False)
    assert client.get(f"/api/home/{takes['sid']}/listen").status_code == 200


def test_vocal_chain_versions_are_counted_and_move_the_date(client):  # noqa: F811
    song = next(item for item in client.get("/api/home").json() if item["sid"] == client.sid)
    assert song["versions"] == 0
    path = server.APP_DIR / client.sid / "chain.json"
    path.write_text('{"versions": [{}, {}]}')
    os.utime(path, (song["changed"] + 60,) * 2)
    after = next(item for item in client.get("/api/home").json() if item["sid"] == client.sid)
    assert after["versions"] == 2 and round(after["changed"] - song["changed"]) == 60
    path.write_text("half a fi")                         # a broken file must not hide the song
    assert next(item for item in client.get("/api/home").json() if item["sid"] == client.sid)["versions"] == 0


def test_the_picture_follows_the_take(client):  # noqa: F811
    path = server.APP_DIR / client.sid / "take.wav"
    quiet = np.zeros(server.SR * 2, np.float32)
    quiet[server.SR:] = .25
    server.sf.write(path, quiet, server.SR)
    os.utime(path, (1, 1))
    d = client.get(f"/api/home/{client.sid}/wave").json()
    assert d["seconds"] == 2 and 0 < len(d["bars"]) <= 400
    half = len(d["bars"]) // 2
    assert max(d["bars"][:half - 1]) == 0 and min(d["bars"][half + 1:]) == 1
    server.sf.write(path, quiet[::-1], server.SR)
    assert client.get(f"/api/home/{client.sid}/wave").json()["bars"][0] == 1


def test_only_saved_songs_can_be_heard(client):  # noqa: F811
    assert client.get("/api/home/20200101-000000-aaaa/listen").status_code == 404
    assert client.get("/api/home/..%2F..%2Fsecret/listen").status_code == 404


def test_saving_the_same_fixes_does_not_make_a_song_the_newest(client):  # noqa: F811
    save = lambda edits: client.post(f"/api/desktop/session/{client.sid}/save", json={"edits": edits, "protected": []})  # noqa: E731
    path = server.APP_DIR / client.sid / "accepted.json"
    edit = {"id": "a", "start": 0, "end": .9, "method": "auto"}
    assert save([edit]).status_code == 200
    os.utime(path, (1000, 1000))
    save([edit])
    assert path.stat().st_mtime == 1000
    save([])
    assert path.stat().st_mtime > 1000 and path.read_text() == "[]"


def test_browsers_ask_for_the_page_again(client):  # noqa: F811
    assert client.get("/").headers["cache-control"] == "no-cache"
