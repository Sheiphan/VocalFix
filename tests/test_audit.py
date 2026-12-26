"""The audit finds the faults put into a made-up voice, and leaves a healthy one alone."""
import json
from functools import lru_cache

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, sosfiltfilt

from vocalfix import audit, cli, commands, measure

SR = 44100
RNG = np.random.default_rng(1)
LINES = [(1 + 3 * k, 3 + 3 * k) for k in range(7)]


def voice(s_db=-13, line_db=(0, 1, -1, 1, 0, -1, 1), hole_db=0, thump=False):
    """Seven sung lines of 2 s, each followed by an S, with the pitch track that belongs to them."""
    n, f0 = 23 * SR, np.zeros(2300)
    out, t = np.zeros(n), np.arange(n) / SR
    dip = lambda k: 10 ** (hole_db / 20) if 2800 < 220 * k < 3550 else 1                   # noqa: E731
    tone = sum(dip(k) * np.sin(2 * np.pi * 220 * k * t + k * k) / k ** 1.4 for k in range(1, 73))
    hiss = sosfiltfilt(butter(4, [5000, 10000], "band", fs=SR, output="sos"), RNG.standard_normal(n))
    level = np.sqrt((tone ** 2).mean())
    for (a, b), db in zip(LINES, line_db):
        i, j = int(a * SR), int(b * SR)
        ramp = np.minimum(1, np.minimum(np.arange(j - i), np.arange(j - i)[::-1]) / 400)
        out[i:j] += tone[i:j] * ramp * 10 ** (db / 20)
        out[j:j + SR // 8] += hiss[j:j + SR // 8] / hiss.std() * level * 10 ** (s_db / 20)
        f0[int(a * 100):int(b * 100)] = 220
    out += RNG.standard_normal(n) * level * 10 ** (-55 / 20)
    if thump:
        i = int(3.5 * SR)
        out[i:i + 4410] += np.sin(2 * np.pi * 45 * t[:4410]) * np.hanning(4410) * level
    return 0.05 * out / level, f0


@lru_cache
def heard(**faults):
    return audit.read(*voice(**faults))


def told(r, refs=(), **how):
    return {x["what"]: x for x in audit.findings(r, refs, **how)[0]}


def about(found, words):
    return [x for what, x in found.items() if words in what]


def test_a_healthy_voice_gets_no_repairs():
    found = told(heard())
    assert not [x for x in found.values() if x["step"] in ("repair", "level", "s sounds")] and not about(found, "hole")


def test_faults_are_found_where_they_are():
    r = heard(s_db=-3, line_db=(0, 0, 7, 0, 0, -6, 0), hole_db=-14, thump=True)
    found = told(r)
    s = about(found, "S sounds")[0]
    assert r["s_usual_db"] == pytest.approx(-3, abs=2) and s["at_s"][0] == pytest.approx(3, abs=.3)
    level = about(found, "Phrases jump")[0]["try"]
    assert "Down at 0:07.0-0:09.0" in level and "Up at 0:16.0-0:18.0" in level
    assert "3.15 kHz" in about(found, "hole")[0]["what"]
    assert about(found, "thumps")[0]["at_s"] == pytest.approx([3.5], abs=.1)
    steps = [x["step"] for x in found.values()]
    assert steps == sorted(steps, key=audit.STEPS.index)


def test_a_hole_shared_with_the_reference_is_not_a_fault():
    odd = heard(hole_db=-14)
    assert about(told(odd), "hole") and not about(told(odd, [odd]), "hole")
    against = about(told(odd, [heard()]), "hole")[0]
    assert "below your references" in against["measured"] and against["sure"] == "strong"


def test_presence_that_is_already_strong_is_not_raised_further():
    r = heard(hole_db=-14)
    r["tone_db"]["presence_2k5_4k5"] = -14.0
    assert not about(told(r), "hole")


def test_what_separation_blurs_is_left_out():
    r = heard(line_db=(0, 0, 7, 0, 0, -6, 0), thump=True)
    assert not [x for x in told(r, separated=True).values() if x["step"] in ("repair", "level", "space")]


def _like_music(n, top=20000):
    """Noise that falls towards the top, as music does, in stereo."""
    spectrum = np.fft.rfft(RNG.standard_normal((n, 2)), axis=0)
    hz = np.maximum(np.fft.rfftfreq(n, 1 / SR), 40)
    return np.fft.irfft(spectrum * (hz ** -0.8 * (hz < top))[:, None], n, axis=0)


@pytest.mark.parametrize("db, says", [(-3, "sits low"), (3, None), (10, "sits high")])
def test_the_level_over_the_backing(db, says):
    sound, f0 = voice()
    beat = _like_music(len(sound))
    sung = np.repeat(f0 > 0, 441)
    loud = lambda x: audit._db(np.mean(audit._perceived(x)[sung] ** 2))      # noqa: E731
    beat *= 10 ** ((loud(sound) - loud(beat) - db) / 20)
    r = audit.read(sound, f0, beat)
    assert r["in_the_mix"]["vocal_over_backing_db"] == pytest.approx(db, abs=.3)
    seat = [what for what in told(r) if "The vocal sits" in what]
    assert seat == ([f"The vocal {says}"] if says else [])


def test_a_stereo_beat_is_as_loud_as_the_same_beat_in_mono():
    sound, f0 = voice()
    beat = .1 * _like_music(len(sound))[:, 0]
    over = [audit.read(sound, f0, b)["in_the_mix"]["vocal_over_backing_db"] for b in (beat, np.stack([beat, beat], 1))]
    assert over[0] == over[1]


def test_a_phrase_under_a_loud_moment_is_named():
    sound, f0 = voice()
    beat = 0.02 * RNG.standard_normal((len(sound), 2))
    beat[10 * SR:12 * SR] *= 6
    sunk = about(told(audit.read(sound, f0, beat)), "sink into")[0]
    assert sunk["at_s"] == [10]


def test_width_that_vanishes_on_one_speaker():
    sound, f0 = voice()
    wide = np.stack([sound, -0.6 * sound], 1)
    assert about(told(audit.read(wide, f0)), "one speaker") and audit.read(np.stack([sound, sound], 1), f0)["stereo"] is None


def test_before_and_after_shows_what_a_move_did():
    a, b = heard(s_db=-13), heard(s_db=-8)
    table, warn = audit.changes(a, b)
    row = next(x for x in table if x["what"] == "S sounds, usual")
    assert row["after"] - row["before"] == pytest.approx(5, abs=1) and any("S sounds got" in w for w in warn)
    sound, f0 = voice()
    assert any("6.0 dB louder" in w for w in audit.changes(audit.read(sound, f0), audit.read(2 * sound, f0))[1])
    assert audit.changes(a, a)[1] == []


def test_silence_is_refused():
    with pytest.raises(ValueError, match="less than a second"):
        audit.read(np.zeros(SR * 3), np.zeros(300))


def test_the_command(tmp_path, monkeypatch, capsys):
    sound, f0 = voice(s_db=-3)
    monkeypatch.setattr(measure, "Heard", lambda audio: type("Heard", (), {"track": type("Track", (), {"f0": f0})}))
    vocal, beat, picture = tmp_path / "vocal.wav", tmp_path / "beat.wav", tmp_path / "look.png"
    sf.write(vocal, sound, SR)
    sf.write(beat, 0.02 * RNG.standard_normal((len(sound), 2)), SR)
    args = ["audit", str(vocal), "--backing", str(beat), "--reference", str(vocal), "--reference", str(vocal), "--before", str(vocal), "--picture", str(picture)]
    assert cli.main([*args, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert {"to_change", "fine", "what_changed", "numbers"} <= out.keys() and len(out["references"]) == 2 and picture.stat().st_size > 10000
    assert cli.main(args) == 0 and "S sounds are loud" not in capsys.readouterr().err
    assert cli.main(["audit", str(vocal), "--reference", str(tmp_path / "none.wav")]) == 2
    for wrong in (["--separate", "--backing", str(beat)], ["--matched", "x.wav"], ["--split", "x"], ["--separate-reference"], ["--picture", "x.jpg"]):
        assert cli.main(["audit", str(vocal), *wrong]) == 1
    louder, same = tmp_path / "louder.wav", tmp_path / "same.wav"
    sf.write(louder, sound * 2, SR)
    assert cli.main(["audit", str(louder), "--before", str(vocal), "--matched", str(same)]) == 0
    assert measure.loudness(sf.read(same)[0]) == pytest.approx(measure.loudness(sound), abs=.1)


def test_a_finished_song_is_taken_apart_once(tmp_path, monkeypatch):
    sound, _ = voice()
    song = tmp_path / "song.wav"
    sf.write(song, np.stack([sound, sound], 1), SR)
    monkeypatch.setattr(commands.core, "CACHE_DIR", tmp_path / "cache")
    calls = []
    monkeypatch.setattr(commands.separate, "extract_vocals", lambda source, out: (calls.append(out), sf.write(out, np.stack([sound, sound], 1) / 2, SR)))
    for _ in range(2):
        vocal, rest, whole = commands._taken_out(song)
    assert len(calls) == 1 and np.allclose(vocal + rest, whole) and len(list((tmp_path / "cache/vocals").iterdir())) == 1


def test_music_with_nothing_above_the_bass_is_the_first_thing_to_fix():
    sound, f0 = voice()
    dull = _like_music(len(sound), top=250)
    found = told(audit.read(sound, f0, dull * np.sqrt((sound ** 2).mean() / (dull ** 2).mean())))
    assert about(found, "music leaves the middle")[0]["matters"] == "a lot"
    full = _like_music(len(sound))
    assert not about(told(audit.read(sound, f0, full * np.sqrt((sound ** 2).mean() / (full ** 2).mean()))), "music leaves the middle")


def test_a_reference_without_highs_is_no_yardstick_for_air():
    r = heard()
    cut = {**r, "bands_db": {**r["bands_db"], 16000: r["bands_db"][10000] - 30}, "tone_db": {**r["tone_db"], "air_10k_16k": r["tone_db"]["air_10k_16k"] - 12}}
    assert not about(told(r, [cut]), "air") and any("air above" in x for x in audit.findings(r, [cut])[2])


def test_what_was_not_judged_is_said():
    sound, f0 = voice()
    assert any("balance" in x for x in audit.findings(audit.read(sound, f0))[2])
    assert any("takes a reference" in x for x in audit.findings(audit.read(sound, f0))[2])
    short = audit.findings(audit.read(sound[:7 * SR], f0[:700]))[2]
    assert any("S sounds" in x for x in short) and any("fewer than five" in x for x in short) and any("only 4 s" in x for x in short)


def test_an_overdone_eq_is_named_as_the_cause():
    sound, f0 = voice()
    loud = sound + 3 * sosfiltfilt(butter(2, [4500, 9000], "band", fs=SR, output="sos"), sound)
    a, b = audit.read(sound, f0), audit.read(loud, f0)
    warn = audit.changes(a, b)[1]
    assert "try half of that EQ move" in warn[0] and "undo part of that before you de-ess" in warn[1]
    found = audit.findings(b)[0]
    gone = audit.since(found, audit.findings(a)[0])
    assert next(x for x in found if "S sounds" in x["what"])["since_before"] == "new" and gone == []
    audit.since(found, found, ("s sounds",))
    assert {x["since_before"] for x in found if x["step"] == "s sounds"} == {"worse"}


def test_flattening_the_big_moment_is_noticed():
    a, b = heard(line_db=(0, -1, 1, 4, 4, 0, 0)), heard(line_db=(0,) * 7)
    assert any("0:10.0-0:15.0 used to stand out" in w for w in audit.changes(a, b)[1])
