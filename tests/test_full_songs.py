"""What a whole song needs that a short clip doesn't: length, sections, and octaves that change."""
from types import SimpleNamespace

import numpy as np
import pytest

from vocalfix import commands, core, notetools
from vocalfix.analysis.notes import Note
from vocalfix.app import server
from vocalfix.cover import transfer
from vocalfix.models import game_notes


def test_a_long_recording_is_cut_in_silences_and_a_short_one_not_at_all():
    sr, rng = 1000, np.random.default_rng(0)
    y = rng.standard_normal(100 * sr).astype(np.float32)
    pauses = [11, 23, 34, 46, 58, 70, 82, 93]
    for p in pauses:
        y[int((p - .2) * sr):int((p + .2) * sr)] = 0
    cuts = [c / sr for c in game_notes.cut_points(y, sr)]
    assert cuts and all(min(abs(c - p) for p in pauses) < .2 for c in cuts)
    assert max(np.diff([0, *cuts, 100])) <= game_notes.PIECE_S[1] + 1e-6
    assert game_notes.cut_points(y[:29 * sr], sr) == []


def test_pieces_are_put_back_in_place_and_a_cut_note_is_joined():
    game = game_notes.GameNotes.__new__(game_notes.GameNotes)
    game.sr = 100
    whole = game_notes.GameNotes.extract

    def piece(self, audio, *a, **k):
        return whole(self, audio, *a, **k) if len(audio) > 30 * self.sr else [(0.0, 1.0, 60.0), (2.0, len(audio) / self.sr, 62.0 if len(audio) % 2 else 60.0)]
    game.extract = piece.__get__(game)
    y = np.ones(40 * 100, np.float32)
    notes = game.extract(y)
    assert notes[0][0] == 0 and notes[-1][1] == pytest.approx(40) and all(a[1] <= b[0] + 1e-9 for a, b in zip(notes, notes[1:]))
    assert any(e - s > 1.01 and s > 1 for s, e, _ in notes)


def _song():
    """My take: like the guide, then alone, then an octave above it, then one wrong note."""
    guide = np.r_[np.full(300, 5600.), np.full(300, np.nan), np.full(300, 5800.), np.full(100, 6300.)]
    mine = np.r_[np.full(280, 5630.), np.full(20, np.nan), np.full(250, 5710.), np.full(50, np.nan), np.full(290, 7020.), np.full(10, np.nan), np.full(100, 7000.)]
    return guide, mine


def test_octaves_follow_the_phrases():
    guide, mine = _song()
    shifts = transfer.octave_shifts(mine, guide)
    assert (shifts[:280] == 0).all() and (shifts[600:890] == 1200).all()
    harmony = transfer.octave_shifts(guide[:300] + 700, guide[:300])        # a fifth above is not an octave
    assert (harmony == transfer.octave_shift(guide[:300] + 700, guide[:300])).all()


@pytest.mark.parametrize("mode", ["curve", "notes"])
def test_a_phrase_an_octave_up_is_tuned_where_it_was_sung(mode):
    guide, mine = _song()
    track = lambda c: SimpleNamespace(cents=c)       # noqa: E731
    notes = [SimpleNamespace(start=0, end=3, centre=5600.), SimpleNamespace(start=6, end=9, centre=5800.), SimpleNamespace(start=9, end=10, centre=6300.)]
    cfg = core.load_config()
    cfg["repair"]["strength"] = 1.0
    f0, _, _ = transfer.build(track(mine), track(guide), notes, np.arange(1000.), cfg, mode=mode)
    out = core.hz_to_cents(f0)
    assert np.nanmedian(out[50:250]) == pytest.approx(5600, abs=3) and np.nanmedian(out[650:850]) == pytest.approx(7000, abs=3)
    assert np.nanmedian(out[350:500]) == pytest.approx(5710, abs=3)          # nobody to follow: as sung


def test_parts_without_a_reference_and_wrong_notes_are_found():
    guide, mine = _song()
    f0 = core.cents_to_hz(mine)
    track = server.pitchmod.PitchTrack(np.arange(1000) / 100, f0, np.ones(1000), f0.copy(), np.zeros(1000, bool))
    spans = [(0, 1.5), (1.5, 2.8), (3, 4.2), (4.2, 5.5), (6, 7.5), (7.5, 8.9), (9, 10)]
    notes = [Note(a, b, 0, centre=float(np.nanmedian(mine[int(a * 100):int(b * 100)])), uid=i) for i, (a, b) in enumerate(spans)]
    s = SimpleNamespace(source="vocal", take=np.zeros(441000, np.float32), raw_f0=f0, orig=True, sync=np.arange(1000.), tr_or=SimpleNamespace(cents=guide), steps=[], events=[],
                        shifted={}, an=SimpleNamespace(track=track, notes=notes, key={"offset": 0.0, "tonic": 5, "scale_pcs": [0, 1, 3, 5, 7, 8, 10]}))
    alone, apart = commands._parts(SimpleNamespace(s=s, notes=notetools.by_uid(notes)))
    assert alone == [(3, 5.5)] and apart == [6]
