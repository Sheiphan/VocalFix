"""The chat panel: what its agent may touch, and that an answer always ends."""
import json
import os
import stat
import sys

import pytest

from test_note_session import client  # noqa: F401 - fixture
from test_takes import _tuned, quick, stage  # noqa: F401 - fixtures
from vocalfix.app import server, tools

chat = server.chat
HOME = {"host": "127.0.0.1:8770"}


# ---------------------------------------------------------------- the tools
@pytest.fixture
def desk(stage):  # noqa: F811
    return tools.Desk("stage-" + stage["id"])


def _said(desk, *words):
    r = desk.call("vocalfix", {"arguments": list(words)})
    return r["content"][0]["text"], r.get("isError", False)


def test_a_version_the_singer_may_have_heard_stays_as_it_is(desk, stage):  # noqa: F811
    heard, sung = _tuned(stage), stage["takes"][0]["versions"][0]["sid"]
    before = (server.APP_DIR / heard / "accepted.json").read_text()
    for sid in (heard, sung):
        for words in (["shape", sid, "gain_db=-6"], ["remove", sid, "all"], ["undo", sid], ["key", sid, "A minor"], ["tone", sid, "--preset", "Warmer"]):
            text, failed = _said(desk, *words)
            assert failed and "Copy it first" in text, words
    assert (server.APP_DIR / heard / "accepted.json").read_text() == before
    assert not _said(desk, "notes", heard)[1] and not _said(desk, "key", heard)[1] and not _said(desk, "tone", heard)[1]
    text, failed = _said(desk, "draft", heard, "--label", "Softer")
    copy = next(iter(desk.fresh))
    assert not failed and copy in text and not _said(desk, "shape", copy, "gain_db=-6", "--notes", "0")[1]
    assert "gain_db" in (server.APP_DIR / copy / "accepted.json").read_text() and (server.APP_DIR / heard / "accepted.json").read_text() == before


def test_the_agent_stays_on_its_page_and_away_from_files(desk, client, stage, tmp_path):  # noqa: F811
    mine, target = _tuned(stage), tmp_path / "out.wav"
    refused = [["export", mine, str(target)], ["deliver", mine, str(tmp_path / "x")], ["stage", str(tmp_path / "in.wav")], ["send-back", mine], ["pack", mine, "a.zip"],
               ["review", mine, "--out", str(target)], ["draft", client.sid, "--label", "x"], ["notes", client.sid], ["notes", "last"], ["takes", "0123456789ab"],
               ["tune", "--stage", "0123456789ab"], ["tune", str(tmp_path / "in.wav")], ["tune", "--melody", str(tmp_path / "in.wav")], ["rename", mine, "x"],
               ["takes", "--discard", mine], ["takes", "--list"], ["--mac-app", "takes"], ["notes", "../" + mine], ["keep", mine], [], ["tracks", mine, "--add", str(tmp_path / "in.wav")]]
    for words in refused:
        assert _said(desk, *words)[1], words
    assert not target.exists() and not (tmp_path / "x").exists() and (server.APP_DIR / mine).exists()
    assert desk.call("picture", {"version": client.sid})["isError"] and desk.call("bash", {"command": "ls"})["isError"]
    assert "usage" in _said(desk, "tone", "--help")[0] and not _said(desk, "takes")[1]


def test_one_answer_cannot_fill_the_page(desk, stage, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tools, "MOST_VERSIONS", 1)
    sung = stage["takes"][0]["versions"][0]["sid"]
    assert not _said(desk, "draft", sung, "--label", "One")[1] and "enough versions" in _said(desk, "draft", sung, "--label", "Two")[0]


def test_the_tools_speak_the_protocol(stage):  # noqa: F811
    out = []
    asked = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
             {"id": 3, "method": "tools/call", "params": {"name": "vocalfix", "arguments": {"arguments": ["takes"]}}}, {"id": 4, "method": "resources/list"}]
    tools.serve("stage-" + stage["id"], ["nonsense\n", *(json.dumps(a) for a in asked)], out.append)
    got = {m["id"]: m for m in map(json.loads, out)}
    assert set(got) == {1, 2, 3, 4} and [t["name"] for t in got[2]["result"]["tools"]] == ["vocalfix", "picture", "manual", "offer_to_open"]
    assert stage["id"] in got[3]["result"]["content"][0]["text"] and "error" in got[4]


# ---------------------------------------------------------------- the conversation, with a stand-in for Claude Code
FAKE = """#!{python}
import json, os, sys, time
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True, "subscriptionType": "pro", "email": "someone@example.com"}})); sys.exit()
asked = sys.stdin.read()
json.dump({{"argv": sys.argv[1:], "asked": asked, "env": dict(os.environ)}}, open({log!r}, "w"))
say = lambda **e: print(json.dumps(e), flush=True)
part = lambda t: say(type="stream_event", event={{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": t}}}})
{body}
"""
ANSWER = """
say(type="assistant", message={"content": [{"type": "tool_use", "name": "mcp__vocalfix__vocalfix", "input": {"arguments": ["tune", "--takes", "1"]}}]})
part("Take 1 is "); part("**ready**.")
say(type="result", subtype="success", is_error=False, session_id="abc", result="Take 1 is ready.")
"""


@pytest.fixture
def claude(tmp_path, monkeypatch):
    log = tmp_path / "asked.json"

    def make(body=ANSWER):
        path = tmp_path / "claude"
        path.write_text(FAKE.format(python=sys.executable, log=str(log), body=body))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setattr(chat, "find_claude", lambda: str(path))
        return lambda: json.loads(log.read_text())
    monkeypatch.setattr(chat, "_known", {"at": 0.0, "is": None})
    monkeypatch.setattr(chat, "_folders", lambda: [None])
    monkeypatch.setattr(chat, "find_codex", lambda: None)
    for name in chat.OTHERS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(chat, "RUNS", {})
    return make


def _ask(client, stage, text="Tune take 1", **more):  # noqa: F811
    root = f"/api/chat/at/stage-{stage['id']}"
    r = client.post(root, json={"text": text, **more}, headers=HOME)
    assert r.status_code == 200, r.text
    chat.RUNS["stage-" + stage["id"]].thread.join(20)
    return client.get(root).json()


def test_a_question_and_its_answer(client, stage, claude, monkeypatch):  # noqa: F811
    asked, sung = claude(), stage["takes"][0]["versions"][0]["sid"]
    monkeypatch.setenv("CLAUDECODE", "1")
    d = _ask(client, stage, playing={"sid": sung, "at": 1, "loop": [.5, 1.25]})
    assert d["running"] is False and d["messages"][0] == {"role": "singer", "text": "Tune take 1"}
    assert d["messages"][1] == {"role": "agent", "text": "Take 1 is **ready**.", "steps": ["Tuning"], "made": [], "chains": [], "open": [], "problem": None}
    seen = asked()
    assert "Tune take 1" not in " ".join(seen["argv"]) and seen["asked"].endswith("Tune take 1")
    assert sung in seen["asked"] and "looping 0.50 to 1.25" in seen["asked"] and "CLAUDECODE" not in seen["env"]
    argv = seen["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv and not any("dangerous" in a or "bypass" in a for a in argv) and "--resume" not in argv
    d = _ask(client, stage, "And take 2")                                                   # the conversation goes on
    assert len(d["messages"]) == 4 and asked()["argv"][-2:] == ["--resume", "abc"]
    assert client.post(f"/api/chat/at/stage-{stage['id']}/clear", headers=HOME).json()["messages"] == []
    _ask(client, stage)
    assert "--resume" not in asked()["argv"]


def test_a_lost_conversation_starts_again(client, stage, claude):  # noqa: F811
    claude("""
if "--resume" in sys.argv:
    print("No conversation found", file=sys.stderr); sys.exit(1)
""" + ANSWER)
    _ask(client, stage)
    d = _ask(client, stage, "Again")
    assert d["messages"][-1]["text"] == "Take 1 is **ready**." and d["messages"][-1]["problem"] is None


def test_a_problem_is_shown_and_ends_the_answer(client, stage, claude):  # noqa: F811
    claude('say(type="result", subtype="success", is_error=True, result="You have reached your usage limit.")\nsys.exit(1)')
    assert _ask(client, stage)["messages"][-1]["problem"] == "You have reached your usage limit."
    claude('print("Something broke", file=sys.stderr); sys.exit(2)')
    assert _ask(client, stage)["messages"][-1]["problem"] == "Something broke"


def test_stop(client, stage, claude):  # noqa: F811
    claude('part("Working"); time.sleep(60)')
    root = f"/api/chat/at/stage-{stage['id']}"
    client.post(root, json={"text": "Go"}, headers=HOME)
    assert client.post(root, json={"text": "Go on"}, headers=HOME).status_code == 400        # one at a time
    d = client.post(root + "/stop", headers=HOME).json()
    assert d["running"] is False and d["messages"][-1]["problem"] == "Stopped."
    assert chat.RUNS["stage-" + stage["id"]].process.poll() is not None


def test_only_this_computer_can_ask(client, stage, claude):  # noqa: F811
    claude()
    assert client.post(f"/api/chat/at/stage-{stage['id']}", json={"text": "Hi"}, headers={"host": "evil.example"}).status_code == 403
    assert client.get("/api/chat", headers={"host": "evil.example"}).status_code == 403     # it names the account


def test_a_key_in_the_terminal_is_never_used_unasked(client, stage, claude, monkeypatch):  # noqa: F811
    asked = claude()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "work-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.work.example/v1")
    now = client.get("/api/chat", headers=HOME).json()
    assert now["chosen"] is None and [a["label"] for a in now["accounts"]] == ["Claude: Pro plan, someone@example.com", "Claude: API key from your terminal (gateway.work.example)"]
    assert client.post(f"/api/chat/at/stage-{stage['id']}", json={"text": "Hi"}, headers=HOME).status_code == 400
    plan, key = (a["id"] for a in now["accounts"])
    assert client.post("/api/chat/account", json={"id": "made-up"}, headers=HOME).status_code == 400
    assert client.post("/api/chat/account", json={"id": plan}, headers=HOME).json()["chosen"] == plan
    _ask(client, stage)
    assert not chat.OTHERS & set(asked()["env"])
    client.post("/api/chat/account", json={"id": key}, headers=HOME)
    _ask(client, stage)
    assert asked()["env"]["ANTHROPIC_BASE_URL"] == "https://gateway.work.example/v1" and client.get("/api/chat", headers=HOME).json()["accounts"][1]["to"] == "gateway.work.example"


def test_two_sign_ins_are_two_choices_and_the_chosen_one_is_used(client, stage, claude, monkeypatch):  # noqa: F811
    asked = claude()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/somewhere/else")
    monkeypatch.setattr(chat, "_folders", lambda: [None, "/second"])
    monkeypatch.setattr(chat, "_signed_in", lambda program, folder: {"id": f"plan-{folder}", "kind": "plan", "folder": folder, "to": "Anthropic", "who": (folder,), "label": str(folder)})
    assert client.get("/api/chat", headers=HOME).json()["chosen"] is None
    client.post("/api/chat/account", json={"id": "plan-/second"}, headers=HOME)
    _ask(client, stage)
    assert asked()["env"]["CLAUDE_CONFIG_DIR"] == "/second"
    client.post("/api/chat/account", json={"id": "plan-None"}, headers=HOME)
    _ask(client, stage)
    assert "CLAUDE_CONFIG_DIR" not in asked()["env"]


def test_without_claude_code(client, stage, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(chat, "find_claude", lambda: None)
    assert client.get("/api/chat", headers=HOME).json()["installed"] is False
    assert _ask(client, stage)["messages"][-1]["problem"] == "Claude Code is not installed."


def test_the_guide_goes_along():
    guide = chat._guide("stage")
    assert "Takes to choose from" in guide and "# VocalFix workflows" in guide and "\nname: vocalfix\n" not in guide
    assert os.path.isdir(chat.SKILL)
    assert "Nothing is open" in chat._guide("home") and "# VocalFix workflows" not in chat._guide("home") and "{here}" not in guide


# ---------------------------------------------------------------- Codex
CODEX = """#!{python}
import json, sys
if sys.argv[1:] == ["login", "status"]:
    print("Logged in using ChatGPT", file=sys.stderr); sys.exit()
if sys.argv[1:] == ["features", "list"]:
    print({features!r}); sys.exit()
json.dump({{"argv": sys.argv[1:], "asked": sys.stdin.read()}}, open({log!r}, "w"))
say = lambda **e: print(json.dumps(e), flush=True)
say(type="thread.started", thread_id="thread-1")
say(type="item.completed", item={{"type": "agent_message", "phase": "commentary", "text": "Let me look."}})
say(type="item.started", item={{"type": "mcp_tool_call", "tool": "vocalfix", "arguments": {{"arguments": ["tone", "x"]}}}})
say(type="item.completed", item={{"type": "agent_message", "phase": "final_answer", "text": "Done."}})
say(type="turn.completed", usage={{}})
"""


@pytest.fixture
def codex(claude, tmp_path, monkeypatch):
    log = tmp_path / "codex.json"

    def make(features="shell_tool stable true\nhooks stable true\nold_thing removed true\nfast_mode stable true"):
        path = tmp_path / "codex"
        path.write_text(CODEX.format(python=sys.executable, log=str(log), features=features))
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setattr(chat, "find_codex", lambda: str(path))
        return lambda: json.loads(log.read_text())
    monkeypatch.setattr(chat, "find_claude", lambda: None)
    return make


def test_codex_answers_with_its_own_tools_switched_off(client, stage, codex):  # noqa: F811
    asked = codex()
    assert client.get("/api/chat", headers=HOME).json()["accounts"][0]["label"] == "Codex: ChatGPT plan"
    d = _ask(client, stage)
    assert d["messages"][-1] == {"role": "agent", "text": "Done.", "steps": ["Shaping the tone"], "made": [], "chains": [], "open": [], "problem": None}
    argv = asked()["argv"]
    assert {"features.shell_tool=false", "features.hooks=false", 'sandbox_mode="read-only"', 'web_search="disabled"', "--ignore-user-config"} <= set(argv)
    assert not any("old_thing" in a or "unified_exec" in a or "dangerous" in a for a in argv)          # only what this version knows
    _ask(client, stage, "Go on")
    assert asked()["argv"][:2] == ["exec", "resume"] and asked()["argv"][-2:] == ["thread-1", "-"]


def test_a_codex_that_cannot_be_limited_is_not_started(client, stage, codex, tmp_path):  # noqa: F811
    codex(features="something_new stable true")
    assert "can't be limited" in _ask(client, stage)["messages"][-1]["problem"] and not (tmp_path / "codex.json").exists()


def test_changing_accounts_takes_the_conversation_along(client, stage, claude, codex, monkeypatch):  # noqa: F811
    asked_codex, asked_claude = codex(), claude()
    pick = lambda name: client.post("/api/chat/account", json={"id": next(a["id"] for a in client.get("/api/chat", headers=HOME).json()["accounts"] if a["label"].startswith(name))}, headers=HOME)     # noqa: E731
    pick("Claude")
    _ask(client, stage, "Make take 1 warmer")
    pick("Codex")
    _ask(client, stage, "Less of that")
    assert "resume" not in asked_codex()["argv"] and "Singer: Make take 1 warmer" in asked_codex()["asked"] and asked_codex()["asked"].endswith("Less of that")
    assert "<earlier>" not in asked_claude()["asked"]


# ---------------------------------------------------------------- in the editor
@pytest.fixture
def editor(client):  # noqa: F811
    server._save_json(server.APP_DIR / client.sid / "accepted.json", [server.Edit(id="mine", start=0, end=.9, method="auto").model_dump()])
    desk = tools.Desk("session-" + client.sid)
    desk.root = f"/api/session/{client.sid}/proposals"
    desk.saved = lambda: json.loads((server.APP_DIR / client.sid / "accepted.json").read_text())
    return desk


def _suggest(desk, sid, label="Softer", gain=-6):
    text, failed = _said(desk, "draft", sid, "--label", label)
    assert not failed, text
    made = max(desk.fresh, key=lambda s: server._saved(s)[1]["stage"]["made"])
    assert not _said(desk, "shape", made, f"gain_db={gain}", "--notes", "0")[1]
    return made


def test_a_suggestion_changes_nothing_until_it_is_used_and_can_be_taken_back(editor, client):  # noqa: F811
    before = editor.saved()
    for words in (["shape", client.sid, "gain_db=-6"], ["remove", client.sid, "all"], ["undo", client.sid]):
        assert _said(editor, *words)[1], words
    made = _suggest(editor, client.sid)
    assert editor.saved() == before and [s["sid"] for s in client.get("/api/sessions").json()] == [client.sid]
    listed = client.get(f"/api/chat/at/session-{client.sid}").json()["versions"]
    assert [(v["sid"], v["label"], v["used"]) for v in listed] == [(made, "Softer", False)]
    assert client.get(f"{editor.root}/{made}").json()["pitch"] and client.get(f"{editor.root}/{made}/audio").status_code == 200
    d = client.post(f"{editor.root}/{made}/use", json={}).json()
    assert d["sid"] == client.sid and len(d["edits"]) == 2 and len(editor.saved()) == 2
    assert client.get(f"/api/chat/at/session-{client.sid}").json()["versions"][0]["used"] is True
    assert len(client.post(f"{editor.root}/{made}/back", json={}).json()["edits"]) == 1 and editor.saved() == before


def test_your_own_changes_are_not_replaced_without_asking(editor, client):  # noqa: F811
    made = _suggest(editor, client.sid)
    server._save_json(server.APP_DIR / client.sid / "accepted.json", [])                      # the singer removed their fix meanwhile
    r = client.post(f"{editor.root}/{made}/use", json={})
    assert r.status_code == 409 and r.json()["detail"].startswith("You changed") and editor.saved() == []
    assert client.post(f"{editor.root}/{made}/use", json={"force": True}).status_code == 200
    server._save_json(server.APP_DIR / client.sid / "accepted.json", editor.saved()[:1])
    assert client.post(f"{editor.root}/{made}/back", json={}).status_code == 400 and len(editor.saved()) == 1


def test_a_suggestion_can_build_on_another_and_stays_with_its_session(editor, client, stage):  # noqa: F811
    first = _suggest(editor, client.sid)
    later = tools.Desk("session-" + client.sid)
    assert _said(later, "shape", first, "gain_db=-3")[1]                                     # heard already
    second = _suggest(later, first, gain=-3)
    names = [v["label"] for v in server.proposals.summary(client.sid)]
    assert names == ["Softer", "Softer 2"] and client.post(f"{editor.root}/{second}/use", json={}).status_code == 200
    taken = stage["takes"][0]["versions"][0]["sid"]
    assert _said(later, "notes", taken)[1] and client.get(f"{editor.root}/{taken}").status_code == 404 and client.post(f"{editor.root}/{client.sid}/discard").status_code == 404
    assert client.post(f"/api/chat/at/session-{client.sid}/clear", headers=HOME).status_code == 200
    assert server.proposals.listed(client.sid) == [] and not (server.APP_DIR / first).exists() and (server.APP_DIR / client.sid).exists()


def test_tuning_in_the_editor_makes_a_suggestion(editor, client, monkeypatch):  # noqa: F811
    from vocalfix import commands

    def tune(args, w, stem, melody, out):
        assert w.sid != client.sid and w.edits == [] and args.reference is None
        server.save_desktop_session(w.sid, server.SaveReq(edits=[server.Edit(id="p", start=0, end=.5, method="auto")]))
        return {"did": ["Pitch"], "result": {}, "worth_a_listen": [], "warnings": []}
    monkeypatch.setattr(commands, "_tune", tune)
    assert not _said(editor, "tune", "--style", "tight")[1] and [v["label"] for v in server.proposals.summary(client.sid)] == ["Tight"]
    assert _said(editor, "tune", "--stage", "last")[1] and len(editor.saved()) == 1


def test_the_agent_hears_what_is_open_in_the_editor(client, claude):  # noqa: F811
    asked = claude()
    root = f"/api/chat/at/session-{client.sid}"
    client.post(root, json={"text": "Softer here", "playing": {"sid": client.sid, "loop": [.25, .75], "previewing": True}}, headers=HOME)
    chat.RUNS["session-" + client.sid].thread.join(20)
    said = asked()["asked"]
    assert client.sid in said and "working on the range 0.25 to 0.75" in said and "isn't accepted yet" in said and asked()["argv"][-1] != "home"


# ---------------------------------------------------------------- on the start screen
def test_the_start_screen_finds_sessions_and_explains(client, claude):  # noqa: F811
    desk = tools.Desk("home")
    assert client.sid in _said(desk, "sessions")[0] and _said(desk, "notes", client.sid)[1] and _said(desk, "tune")[1] and _said(desk, "draft", client.sid, "--label", "x")[1]
    ask = lambda name, **given: desk.call(name, given)      # noqa: E731
    assert "Compare takes and keep one" in ask("manual")["content"][0]["text"] and "Tune all" in ask("manual", topic="compare takes")["content"][0]["text"]
    assert ask("offer_to_open", session="nothing")["isError"] and not ask("offer_to_open", session=client.sid).get("isError")
    claude(f"""
say(type="assistant", message={{"content": [{{"type": "tool_use", "name": "mcp__vocalfix__offer_to_open", "input": {{"session": "{client.sid}"}}}}]}})
part("Here it is.")
say(type="result", is_error=False, session_id="abc", result="Here it is.")
""")
    client.post("/api/chat/at/home", json={"text": "Open my last one"}, headers=HOME)
    chat.RUNS["home"].thread.join(20)
    assert client.get("/api/chat/at/home").json()["messages"][-1]["open"] == [{"sid": client.sid, "title": "in.wav"}]


def test_a_chat_needs_a_place_that_is_there(client, claude):  # noqa: F811
    for place in ("nowhere", "stage-0123456789ab", "session-missing", "session-..", "home-1"):
        assert client.get(f"/api/chat/at/{place}").status_code == 404, place
