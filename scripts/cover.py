"""Cover mode: put the original vocal's pitch onto my vocal, in my voice (Engine B, HiFiGAN).

Run:
  .venv/bin/python scripts/cover.py mine.wav original.wav                 # notes mode (default; user's choice)
  options: --mode notes|curve|both  --transpose 0  --region 2.0-5.5  --humanize 1  --strength 1
Both files should be dry vocals (separate the original first if it is a full mix).
"""
import argparse
import json
import sys
import time
import warnings
from pathlib import Path

import matplotlib
import numpy as np
import soundfile as sf

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vocalfix import core  # noqa: E402
from vocalfix.analysis import notes as notesmod  # noqa: E402
from vocalfix.analysis import pitch as pitchmod  # noqa: E402
from vocalfix.cover import align as alignmod  # noqa: E402
from vocalfix.cover import transfer  # noqa: E402
from vocalfix.render import hifigan_engine  # noqa: E402

SR = 44100
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']


def pitch_match(track, orig_w):
    """Share of frames (both voiced) within 50 c of the original, and median |difference| in cents."""
    c = track.cents[:len(orig_w)]
    m = np.isfinite(c) & np.isfinite(orig_w[:len(c)])
    d = np.abs(c[m] - orig_w[:len(c)][m])
    d = np.minimum(d, np.abs(((d + 600) % 1200) - 600))  # tracker octave slips aren't pitch errors
    return float(np.mean(d < 50)), float(np.median(d))


def note_match(track, orig_track, orig_notes, mapping):
    """Per original note (>= 120 ms): my dwell pitch over the matching frames vs the original note centre.
    Returns share of notes within 30 c and the median |difference|."""
    from vocalfix.analysis.notes import _dwell_centre
    errs = []
    for nt in orig_notes:
        if nt.end - nt.start < 0.12 or not np.isfinite(nt.centre):
            continue
        a, b = nt.start * 100 + 4, nt.end * 100 - 3          # skip the edges (transitions)
        mine = np.where((mapping >= a) & (mapping < b))[0]
        c = track.cents[mine[mine < len(track.cents)]]
        c = c[np.isfinite(c)]
        if len(c) < 5:
            continue
        d = _dwell_centre(c) - nt.centre
        errs.append(min(abs(d), abs(((d + 600) % 1200) - 600)))
    errs = np.array(errs)
    return float(np.mean(errs < 30)), float(np.median(errs)), len(errs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mine")
    ap.add_argument("original")
    ap.add_argument("--mode", default="notes", choices=["notes", "curve", "both"])
    ap.add_argument("--transpose", type=int, default=0)
    ap.add_argument("--region", help="start-end seconds of my take; default whole take")
    ap.add_argument("--humanize", type=float)
    ap.add_argument("--strength", type=float)
    ap.add_argument("--out", default=str(ROOT / "outputs/cover"))
    a = ap.parse_args()
    cfg = core.load_config()
    for k in ("humanize", "strength"):
        if getattr(a, k) is not None:
            cfg["repair"][k] = getattr(a, k)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.mine).stem

    t0 = time.time()
    my = core.load_audio(a.mine, SR)
    orig = core.load_audio(a.original, SR)
    tr_my = pitchmod.track(my, SR, cfg)
    tr_or = pitchmod.track(orig, SR, cfg)
    orig_notes = notesmod.extract(orig, SR, tr_or, cfg)
    mapping, lag0 = alignmod.align(my, tr_my, orig, tr_or, SR)
    orig_w = alignmod.warp(tr_or.cents, mapping)
    t1 = time.time()
    warp_ms = (mapping - np.arange(len(mapping))) * 10
    print(f"analysis + alignment {t1-t0:.1f}s | global offset {lag0*10:+d} ms | "
          f"timing differences: median {np.median(np.abs(warp_ms)):.0f} ms, max {np.max(np.abs(warp_ms)):.0f} ms | "
          f"{len(orig_notes)} notes in the original")
    before = pitch_match(tr_my, orig_w)
    nb = note_match(tr_my, tr_or, orig_notes, mapping)
    print(f"BEFORE: {before[0]:.0%} of my sung frames within 50 c of the original (median diff {before[1]:.0f} c) | "
          f"notes within 30 c: {nb[0]:.0%} of {nb[2]} (median {nb[1]:.0f} c)")

    region = tuple(float(x) for x in a.region.split("-")) if a.region else (0.0, len(my) / SR)
    modes = ["notes", "curve"] if a.mode == "both" else [a.mode]
    results = {}
    sf.write(out / f"{stem}_before.wav", my, SR)
    sf.write(out / f"{stem}_original.wav", orig, SR)
    for mode in modes:
        f0_new, tgt, info = transfer.build(tr_my, tr_or, orig_notes, mapping, cfg, mode=mode, transpose=a.transpose)
        # outside the chosen region keep my pitch
        fr = np.arange(len(f0_new)) * core.FRAME_S
        f0_new = np.where((fr >= region[0]) & (fr < region[1]), f0_new, tr_my.f0)
        t2 = time.time()
        fixed, rep = hifigan_engine.repair(my, tr_my, f0_new, [region], cfg)
        t3 = time.time()
        sf.write(out / f"{stem}_cover_{mode}.wav", fixed, SR)
        tr_f = pitchmod.track(fixed, SR, cfg)
        after = pitch_match(tr_f, orig_w)
        na = note_match(tr_f, tr_or, orig_notes, mapping)
        plan = core.hz_to_cents(f0_new)
        m = np.isfinite(plan) & np.isfinite(tr_f.cents[:len(plan)])
        plan_err = float(np.median(np.abs(tr_f.cents[:len(plan)][m] - plan[m])))
        print(f"{mode.upper():5s}: render {t3-t2:.1f}s | AFTER {after[0]:.0%} within 50 c of the original "
              f"(median diff {after[1]:.0f} c) | notes within 30 c: {na[0]:.0%} (median {na[1]:.0f} c) | result follows plan to {plan_err:.1f} c | "
              f"octave shift {info['octave_shift_c']:+d} c | level change {rep[0]['gain_db']:+.2f} dB")
        results[mode] = {"before": before, "after": after, "notes_before": nb, "notes_after": na, "plan_err_c": plan_err, **info}

        fig, ax = plt.subplots(figsize=(18, 5.5))
        ax.plot(tr_my.times, orig_w / 100, color="#d62728", lw=3, alpha=.35, label="original (aligned to my timing)")
        ax.plot(tr_my.times, tr_my.cents / 100, color="#888", lw=1, label="me, before")
        ax.plot(tr_f.times, tr_f.cents / 100, color="#1f77b4", lw=1.3, label=f"me, after ({mode})")
        c = np.concatenate([orig_w[np.isfinite(orig_w)], tr_my.cents[np.isfinite(tr_my.cents)]]) / 100
        lo, hi = np.percentile(c, 1) - 1.5, np.percentile(c, 99) + 1.5
        ax.set_ylim(lo, hi)
        ax.set_yticks(range(int(lo), int(hi) + 1))
        ax.set_yticklabels([f"{NAMES[k % 12]}{k // 12 - 1}" for k in range(int(lo), int(hi) + 1)], fontsize=8)
        ax.grid(alpha=.3)
        ax.legend(loc="upper right", fontsize=8)
        ax.set_title(f"cover mode ({mode}): within 50 c of original {before[0]:.0%} -> {after[0]:.0%}")
        ax.set_xlabel("time (s)")
        fig.tight_layout()
        fig.savefig(out / f"{stem}_cover_{mode}.png", dpi=100)
    (out / f"{stem}_cover.json").write_text(json.dumps({"lag_ms": lag0 * 10, "results": results,
                                                         "settings": cfg["repair"]}, indent=1))
    print(f"-> {out}")


if __name__ == "__main__":
    main()
