"""Advisory checks after a preview render (server._review) and render request queueing."""
from types import SimpleNamespace

import numpy as np

from vocalfix import core
from vocalfix.app import server

SR = server.SR


def session(sung_cents, take=None):
    n = len(sung_cents)
    track = SimpleNamespace(f0=core.cents_to_hz(sung_cents), times=np.arange(n) / 100)
    track.cents = core.hz_to_cents(track.f0)
    if take is None:
        take = np.full(int(n / 100 * SR), 0.25, dtype=np.float32)
    return SimpleNamespace(an=SimpleNamespace(track=track), take=take)


def gentle_slide(n=300):
    """5700 c, a 200 c slide over 200 ms starting at frame 100, then 5900 c."""
    sung = np.full(n, 5700.0)
    sung[100:120] = np.linspace(5700, 5900, 20)
    sung[120:] = 5900
    return sung


def test_abrupt_target_move_is_flagged_and_owned_by_the_right_edit():
    sung = gentle_slide()
    plan = sung.copy()
    plan[100:120] = 5900                       # the fix snaps to the new note in one frame
    s = session(sung)
    edits = [server.Edit(id="a", start=0.0, end=0.9), server.Edit(id="b", start=0.9, end=3.0)]
    checks, _ = server._review(s, edits, s.take.copy(), core.cents_to_hz(plan), [(0.0, 3.0)])
    abrupt = [c for c in checks if c["kind"] == "abrupt"]
    assert len(abrupt) == 1
    assert abrupt[0]["start"] <= 1.0 <= abrupt[0]["end"]
    assert abrupt[0]["edit_id"] == "b"


def test_a_transition_the_singer_already_made_is_not_flagged():
    sung = np.full(300, 5700.0)
    sung[100:] = 5900                          # the singer jumped sharply; the target keeps that jump
    s = session(sung)
    checks, _ = server._review(s, [server.Edit(id="a", start=0, end=3)], s.take.copy(), core.cents_to_hz(sung + 20), [(0, 3)])
    assert not [c for c in checks if c["kind"] == "abrupt"]


def test_abrupt_moves_outside_the_rendered_regions_are_ignored():
    sung = gentle_slide()
    plan = sung.copy()
    plan[100:120] = 5900
    s = session(sung)
    checks, _ = server._review(s, [server.Edit(id="a", start=2, end=3)], s.take.copy(), core.cents_to_hz(plan), [(2.0, 3.0)])
    assert not checks


def test_rendered_pitch_that_strays_from_the_target_is_flagged_only_when_it_lasts():
    sung = np.full(300, 5700.0)
    s = session(sung)
    edits = [server.Edit(id="a", start=0, end=3)]
    measured = sung.copy()
    measured[50:62] += 90                      # 120 ms, 90 c sharp
    measured[200:203] -= 90                    # 30 ms blip: too short to matter
    checks, _ = server._review(s, edits, s.take.copy(), core.cents_to_hz(sung), [(0, 3)], measured)
    stray = [c for c in checks if c["kind"] == "stray"]
    assert len(stray) == 1 and "90 c sharp" in stray[0]["reason"]
    checks, _ = server._review(s, edits, s.take.copy(), core.cents_to_hz(sung), [(0, 3)], measured[:-1])
    assert len([c for c in checks if c["kind"] == "stray"]) == 1      # a measurement a frame short still lines up
    measured[100:150] = sung[100:150] + 1200   # an octave slip in the renderer
    checks, _ = server._review(s, edits, s.take.copy(), core.cents_to_hz(sung), [(0, 3)], measured)
    assert any("octave" in c["reason"] for c in checks)


def test_clipping_and_peak_rise_are_reported_with_levels():
    sung = np.full(300, 5700.0)
    s = session(sung)
    out = s.take.copy()
    out[int(1.0 * SR)] = 1.3                   # over full scale
    checks, levels = server._review(s, [server.Edit(id="a", start=0.5, end=1.5)], out, core.cents_to_hz(sung), [(0.5, 1.5)])
    assert [c["kind"] for c in checks] == ["clip"] and checks[0]["severity"] == "likely"
    assert levels[0]["peak_db"] > 0 > levels[0]["take_peak_db"]
    out = s.take.copy()
    out[int(1.0 * SR)] = 0.5                   # +6 dB over the take, still under full scale
    checks, _ = server._review(s, [server.Edit(id="a", start=0.5, end=1.5)], out, core.cents_to_hz(sung), [(0.5, 1.5)])
    assert [c["kind"] for c in checks] == ["peak"]


def test_owner_follows_render_order():
    edits = [server.Edit(id="late", start=0.5, end=1.0), server.Edit(id="early", start=0.0, end=2.0)]
    assert server._owner(edits, 0.7) == "late"   # applied after "early" because it starts later
    assert server._owner(edits, 1.5) == "early"
    assert server._owner(edits, 2.5) is None


def test_a_queued_render_is_skipped_once_a_newer_one_was_requested(monkeypatch):
    s = session(np.full(100, 5700.0))
    s.wanted = 0
    monkeypatch.setitem(server.SESSIONS, "sid", s)
    monkeypatch.setattr(server, "_render", lambda *a: (_ for _ in ()).throw(AssertionError("should not render")))
    s.wanted = 5
    assert server.render("sid", server.RenderReq(edits=[], seq=4)) == {"superseded": True}
