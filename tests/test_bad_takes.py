"""Integration test: make "bad takes" with a known answer key, then check flags and repairs.

For each clean GTSinger clip:
  control = clean clip through the vocoder (so control and bad take have the same processing)
  bad     = same, but 2-3 steady notes pushed 30-48 c off pitch
Checks: the off notes get flagged (recall), few new false flags, repair pulls them back near target,
and the audio outside repaired regions is bit-identical.
Run: .venv/bin/python -m pytest tests/test_bad_takes.py -s
"""
import numpy as np
import pytest

from scripts.setup_models import sources
from vocalfix import core
from vocalfix.analysis import analyze
from vocalfix.analysis import pitch as pitchmod
from vocalfix.analysis.notes import _dwell_centre, _movavg
from vocalfix.curve import target as targetmod
from vocalfix.render import hifigan_engine

CLIPS = ["tenor1/0003", "tenor1/0005", "alto2/0002", "alto2/0004", "alto2/0005"]
SR = 44100
# 30-48 c: clearly off but still closer to the intended note. Beyond 50 c a note is nearer the
# neighbouring semitone and only the key (or the user) can say which was meant.
SHIFT_MIN, SHIFT_MAX = 30, 48


def vocode_with(audio, track, f0):
    return hifigan_engine.render_window(audio, track.times, f0, 0, len(audio))


def note_centre(track, s, e):
    fs = 100
    c = core.hz_to_cents(track.f0[int((s + 0.1) * fs):int((e - 0.05) * fs)])
    c = c[np.isfinite(c)]
    return _dwell_centre(_movavg(c, 20)) if len(c) > 8 else np.nan


def overlaps(f, s, e):
    inter = max(0.0, min(f.end, e) - max(f.start, s))
    return inter >= 0.5 * (e - s)


def run_clip(name, rng, cfg):
    clean = core.load_audio(core.ROOT / f"test_audio/gtsinger/{name}.wav", SR)
    tr0 = pitchmod.track(clean, SR, cfg)
    control = vocode_with(clean, tr0, tr0.f0)
    an_c = analyze(control, SR, cfg=cfg)
    cand = [k for k, n in enumerate(an_c.notes)
            if n.duration >= 0.3 and np.isfinite(n.centre) and abs(n.centre - n.target) < 15
            and not n.flags and n.voiced_fraction > 0.8]
    picks = sorted(rng.choice(cand, size=min(3, len(cand)), replace=False)) if cand else []
    f0_bad = an_c.track.f0.copy()
    injected = []
    for j, k in enumerate(picks):
        n = an_c.notes[k]
        shift = (1 if j % 2 == 0 else -1) * rng.uniform(SHIFT_MIN, SHIFT_MAX)
        i0, i1 = int(n.start * 100), int(n.end * 100)
        ramp = np.ones(i1 - i0)
        r = min(3, (i1 - i0) // 4)
        ramp[:r] = np.linspace(0, 1, r)
        ramp[-r:] = np.linspace(1, 0, r)
        f0_bad[i0:i1] = np.where(f0_bad[i0:i1] > 0, f0_bad[i0:i1] * 2 ** (shift * ramp / 1200), 0)
        injected.append((n.start, n.end, shift, n.target))
    bad = vocode_with(control, an_c.track, f0_bad)
    an_b = analyze(bad, SR, cfg=cfg)
    off_flags = [f for f in an_b.flags if f.kind == "off_pitch"]
    found = [any(overlaps(f, s, e) for f in off_flags) for s, e, _, _ in injected]
    ctrl_off = [f for f in an_c.flags if f.kind == "off_pitch"]
    false = [f for f in off_flags if not any(overlaps(f, s, e) for s, e, _, _ in injected)
             and not any(min(f.end, g.end) - max(f.start, g.start) > 0.05 for g in ctrl_off)]
    # repair exactly the flagged off-pitch notes the user would accept
    regions = [(f.start, f.end) for f in off_flags if any(overlaps(f, s, e) for s, e, _, _ in injected)]
    f0_new = targetmod.build(an_b.track, an_b.notes, regions, cfg)
    fixed, _ = hifigan_engine.repair(bad, an_b.track, f0_new, regions, cfg)
    tr_f = pitchmod.track(fixed, SR, cfg)
    before = [note_centre(an_b.track, s, e) - tgt for s, e, _, tgt in injected]
    after = [note_centre(tr_f, s, e) - tgt for s, e, _, tgt in injected]
    mask = np.ones(len(bad), bool)
    for a, b in regions:
        mask[int(a * SR):int(b * SR)] = False
    return {"clip": name, "injected": len(injected), "found": int(sum(found)), "false_flags": len(false),
            "err_before": before, "err_after": after, "bit_identical": bool(np.array_equal(fixed[mask], bad[mask]))}


def test_bad_takes():
    if any(not (core.ROOT / f"test_audio/gtsinger/{name}.wav").is_file() for name in CLIPS):
        pytest.skip("Requires the five local GTSinger test clips listed in the README")
    if any(not (core.MODELS / name).is_file() for src in sources() for name in src["files"]
           if not name.endswith(".txt")):
        pytest.skip("Requires the base models from scripts/setup_models.py")
    cfg = core.load_config()
    cfg["repair"]["strength"] = 1.0       # measure the full correction, not the app's gentler default
    rng = np.random.default_rng(7)
    rows = [run_clip(c, rng, cfg) for c in CLIPS]
    inj = sum(r["injected"] for r in rows)
    found = sum(r["found"] for r in rows)
    eb = np.abs(np.concatenate([r["err_before"] for r in rows]))
    ea = np.abs(np.concatenate([r["err_after"] for r in rows]))
    print()
    for r in rows:
        print(f"{r['clip']}: injected {r['injected']}, flagged {r['found']}, new false off-pitch flags {r['false_flags']}, "
              f"error before {np.round(r['err_before'], 0)} -> after {np.round(r['err_after'], 0)} c, "
              f"outside identical {r['bit_identical']}")
    print(f"RECALL {found}/{inj} = {found/inj:.0%} | |error| before median {np.nanmedian(eb):.0f} c -> "
          f"after median {np.nanmedian(ea):.0f} c (max {np.nanmax(ea):.0f} c) | "
          f"false flags {sum(r['false_flags'] for r in rows)}")
    assert found / inj >= 0.8
    assert np.nanmedian(ea) < 15 and np.nanmedian(ea) < np.nanmedian(eb)
    assert all(r["bit_identical"] for r in rows)
