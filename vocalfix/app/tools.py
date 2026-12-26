"""The tools the chat gives its agent: the command line, limited to what the singer has open.

    python -m vocalfix.app.tools PLACE        stage-ID (the Takes page), session-ID (the editor) or home

Speaks the Model Context Protocol on stdin and stdout, one JSON message per line. One process serves one message from
the singer. It can read every version there, but it can only change versions made in this process, so nothing the singer
has already heard changes under them. It opens and writes no files of the singer's, and only the singer can keep or use
a version.
"""
import base64
import contextlib
import io
import json
import re
import signal
import sys
import tempfile
from pathlib import Path

READING = {"status", "notes", "issues", "review", "fixes"}
CHANGING = {"key", "detection", "sound", "protect", "fix", "correct-pitch", "draw", "timing", "quantize", "shape", "tone", "level", "balance", "vary",
            "note", "change", "remove", "undo", "copy", "transpose", "tune-hits"}
MAKING = {"tune", "draft"}
MOST_VERSIONS = 16                      # one message can't fill the page
MOST_CHAINS = 4
LONGEST = 24000                         # characters of a result
TOOLS = [
    {"name": "vocalfix", "description": "Run one VocalFix command on what is open. Give the words after `vocalfix` as a list, such as "
     '["tune", "--takes", "2", "--style", "natural", "--label", "Softer"] or ["notes", "VERSION", "--range", "4-6"]. '
     f"Commands: takes, sessions, chain, {', '.join(sorted(MAKING | READING | CHANGING))}. Add --help to a command for its options.",
     "inputSchema": {"type": "object", "properties": {"arguments": {"type": "array", "items": {"type": "string"}}}, "required": ["arguments"]}},
    {"name": "picture", "description": "See the pitch of a version over time: as sung in blue, the result in green, the reference in pink.",
     "inputSchema": {"type": "object", "properties": {"version": {"type": "string"}, "from": {"type": "number", "description": "seconds"},
                                                      "to": {"type": "number", "description": "seconds"}}, "required": ["version"]}},
    {"name": "manual", "description": "Read VocalFix's user guide, to explain how something is done in the app. Without a topic it lists the sections.",
     "inputSchema": {"type": "object", "properties": {"topic": {"type": "string"}}}},
    {"name": "offer_to_open", "description": "Put a button under your answer that opens a saved session, the takes page or a new session.",
     "inputSchema": {"type": "object", "properties": {"session": {"type": "string", "description": "a session id from: sessions"},
                                                      "page": {"type": "string", "enum": ["takes", "new"]}}}},
]
GUIDE = Path(__file__).resolve().parents[2] / "guide/USER_GUIDE.md"


class Refused(Exception):
    pass


def manual(topic=None):
    """A section of the user guide, by the words of its heading."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)\n*", "", GUIDE.read_text())
    parts = {p.split("\n", 1)[0]: p for p in re.split(r"(?m)^## ", text)[1:]}
    parts.pop("Contents", None)
    words = set(re.findall(r"\w{3,}", (topic or "").lower()))
    if not words:
        return "Sections: " + "; ".join(parts)
    rate = lambda name: (5 * len(words & set(re.findall(r"\w{3,}", name.lower()))) + sum(min(4, parts[name].lower().count(w)) for w in words))     # noqa: E731
    best = max(parts, key=rate)
    return parts[best] if rate(best) else "Nothing about that. Sections: " + "; ".join(parts)


def _paths(value):
    return isinstance(value, Path) or isinstance(value, (list, tuple)) and any(map(_paths, value))


def _only_looks(args):
    """Some commands show how things are when they are given nothing to change."""
    if args.command == "tone":
        return not (args.preset or args.match or args.eq or args.overtones)
    if args.command == "key":
        return not (args.name or args.reset or args.steps or args.cents or args.stretch or args.a4 or args.start is not None or args.drop is not None
                    or args.temperament != "equal")
    return args.command == "shape" and args.list


class Desk:
    def __init__(self, place):
        self.kind, _, self.id = place.partition("-")
        self.fresh, self.chains = set(), 0

    def versions(self):
        from vocalfix.app import server
        if self.kind == "stage":
            return {s for s, _ in server.takes.members(self.id)}
        return {self.id, *(s for s, _ in server.proposals.listed(self.id))} if self.kind == "session" else set()

    def _version(self, sid):
        if sid not in self.versions():
            raise Refused(f"{sid} is not open here. " + {"stage": "Use an id from: takes", "session": "Use the session's own id, or one of the suggestions listed with the message."}
                          .get(self.kind, "Offer to open it with offer_to_open, so the singer can work on it with you there."))

    def check(self, args):
        """Refuse whatever reaches past what is open. Raises Refused with what to do instead."""
        name = args.command
        if name not in {"takes", "sessions", "chain"} | READING | CHANGING | MAKING:
            raise Refused(f"{name} is not available in the chat. The singer can do that in the app.")
        if args.mac_app or any(_paths(v) for v in vars(args).values()):
            raise Refused("The chat can't open or write files. The singer adds recordings in the app.")
        if name == "takes" and self.kind != "stage":
            raise Refused("There are no takes open here. The singer finds them under Takes.")
        if name == "chain":
            if self.kind != "session":
                raise Refused("The vocal chain works on one open recording. Ask the singer to keep a take and open it, or offer to open a session.")
            if args.discard:
                raise Refused("The singer discards versions on the page.")
            self._version(args.session)
            if self.chains >= MOST_CHAINS and (args.vibe or args.source or args.settings or args.moment or args.ideas):
                raise Refused("That is enough versions for one answer. Ask the singer to listen first.")
        if name in MAKING and self.kind == "home":
            raise Refused("Nothing is open yet. Offer to open a session with offer_to_open.")
        if self.kind == "stage" and name in ("takes", "tune"):
            if args.stage not in (None, "last", self.id):
                raise Refused("Only the takes on this page can be used here.")
            args.stage = self.id
        if name == "takes" and (args.discard or args.show or args.list):
            raise Refused("The singer discards versions on the page.")
        if name in MAKING and len(self.fresh) >= MOST_VERSIONS:
            raise Refused("That is enough versions for one answer. Ask the singer to listen first.")
        if name in READING | CHANGING | {"draft"}:
            self._version(args.session)
        if name in CHANGING and args.session not in self.fresh and not _only_looks(args):
            raise Refused(f"{args.session} is the singer's, or they may have heard it, so it stays as it is. Copy it first: draft {args.session} --label NAME. Then change the copy.")

    def _run(self, args):
        from vocalfix import commands
        from vocalfix.app import server
        if self.kind == "session" and args.command == "tune":
            return commands.tune_proposal(self.id, args)
        if self.kind == "session" and args.command == "draft":
            draft = server.proposals.make(self.id, args.session, args.label, args.note)
            return {"version": draft, "label": server.proposals.show(draft), "next": "Change this copy. The singer hears it when you are done."}
        return commands.run(args)

    def vocalfix(self, words):
        from vocalfix import cli
        said = io.StringIO()
        try:
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                args = cli.parse([str(w) for w in words])
        except SystemExit as error:                     # --help, or options that are wrong
            if error.code:
                raise Refused(said.getvalue().strip()) from error
            return said.getvalue().strip()
        args.json = False
        self.check(args)
        with contextlib.redirect_stdout(sys.stderr):    # the models print, and stdout is for messages
            result = self._run(args)
        if args.command in MAKING:
            self.fresh |= {m["version"] for m in result["made"]} if "made" in result else {result["version"]}
        if args.command == "chain" and "measured" in result:
            self.chains += 1
        text = cli.show(result)
        return text if len(text) <= LONGEST else text[:LONGEST] + "\n(cut off: ask for less, such as with --range)"

    def picture(self, version, start=None, end=None):
        from vocalfix import cli, commands
        self._version(version)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "pitch.png"
            words = ["picture", version, str(out)] + (["--range", f"{start:g}-{end:g}"] if start is not None and end is not None else [])
            with contextlib.redirect_stdout(sys.stderr):
                commands.run(cli.parse(words))
            return base64.b64encode(out.read_bytes()).decode()

    def offer(self, session=None, page=None):
        from vocalfix.app import server
        if session is None and page not in ("takes", "new"):
            raise Refused("Give a session id, or a page: takes or new.")
        if session is not None and session not in {s["sid"] for s in server.list_sessions()}:
            raise Refused(f"There is no session {session}. List them with: sessions")
        return "The singer sees a button for it under your answer."

    def call(self, name, given):
        from vocalfix.cli import Problem
        try:
            if name == "vocalfix":
                words = given.get("arguments")
                if not isinstance(words, list) or not words:
                    raise Refused('Give the words of the command as a list, such as ["takes"].')
                return {"content": [{"type": "text", "text": self.vocalfix(words[1:] if words[0] == "vocalfix" else words)}]}
            if name == "picture":
                return {"content": [{"type": "image", "mimeType": "image/png", "data": self.picture(str(given.get("version")), given.get("from"), given.get("to"))}]}
            if name in ("manual", "offer_to_open"):
                text = manual(given.get("topic")) if name == "manual" else self.offer(given.get("session"), given.get("page"))
                return {"content": [{"type": "text", "text": text[:LONGEST]}]}
            raise Refused(f"There is no tool called {name}.")
        except (Refused, Problem) as error:
            text = str(error)
        except Exception as error:  # noqa: BLE001 - the agent should hear about it and go on
            text = f"That did not work: {type(error).__name__}: {error}"
        return {"content": [{"type": "text", "text": text}], "isError": True}


def serve(place, lines, write):
    desk = Desk(place)
    for line in lines:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or message.get("id") is None:
            continue                                    # a notification needs no answer
        method, given, answer = message.get("method"), message.get("params") or {}, {"jsonrpc": "2.0", "id": message["id"]}
        if method == "initialize":
            answer["result"] = {"protocolVersion": given.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                                "serverInfo": {"name": "vocalfix", "version": "1"}}
        elif method == "tools/list":
            answer["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            answer["result"] = desk.call(given.get("name"), given.get("arguments") or {})
        elif method == "ping":
            answer["result"] = {}
        else:
            answer["error"] = {"code": -32601, "message": f"{method} is not supported"}
        write(json.dumps(answer) + "\n")


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))       # so a version that is half made is cleared away
    out = sys.stdout

    def write(text):
        out.write(text)
        out.flush()
    serve(sys.argv[1], sys.stdin, write)


if __name__ == "__main__":
    main()
