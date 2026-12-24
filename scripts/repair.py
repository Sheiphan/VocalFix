"""Analyse a take, repair the chosen flags with Engine B (HiFiGAN), write before/after audio + plot.

Run:
  .venv/bin/python scripts/repair.py take.wav                       # repair all flags except 'uncertain'
  .venv/bin/python scripts/repair.py take.wav --flags f000,f003     # only these flags
  .venv/bin/python scripts/repair.py take.wav --region 1.7-2.4      # a hand-selected region
  options: --strength 0.8 --humanize 1 --transition-ms 60 --no-landing-fix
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
from vocalfix.analysis import analyze  # noqa: E402
from vocalfix.analysis import pitch as pitchmod  # noqa: E402
from vocalfix.curve import target as targetmod  # noqa: E402
from vocalfix.render import hifigan_engine  # noqa: E402


def merge(regions, gap=0.02):
    out = []
    for a, b in sorted(regions):
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--flags", help="comma-separated flag ids; default: all except uncertain")
    ap.add_argument("--region", action="append", default=[], help="start-end seconds, repeatable")
    ap.add_argument("--strength", type=float)
    ap.add_argument("--humanize", type=float)
    ap.add_argument("--transition-ms", type=float)
    landing = ap.add_mutually_exclusive_group()
    landing.add_argument("--fix-landing", action="store_true", help="shorten slow scoops into notes")
    landing.add_argument("--no-landing-fix", dest="fix_landing", action="store_false", help=argparse.SUPPRESS)
    ap.set_defaults(fix_landing=False)
    ap.add_argument("--out", default=str(ROOT / "outputs/repair"))
    ap.add_argument("--tag", default="fixed", help="output name suffix")
    a = ap.parse_args()
    cfg = core.load_config()
    for k, attr in (("strength", "strength"), ("humanize", "humanize"), ("transition_ms", "transition_ms")):
        v = getattr(a, attr)
        if v is not None:
            cfg["repair"][k] = v
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.take).stem

    y = core.load_audio(a.take, 44100)
    t0 = time.time()
    an = analyze(y, 44100, cfg=cfg)
    if a.region:
        regions = [tuple(float(x) for x in r.split("-")) for r in a.region]
        chosen = []
    else:
        ids = set(a.flags.split(",")) if a.flags else None
        chosen = [f for f in an.flags if (f.id in ids if ids else f.kind != "uncertain")]
        regions = [(f.start, f.end) for f in chosen]
    regions = merge(regions)
    f0_new = targetmod.build(an.track, an.notes, regions, cfg, fix_landing=a.fix_landing)
    t1 = time.time()
    fixed, rep = hifigan_engine.repair(y, an.track, f0_new, regions, cfg)
    t2 = time.time()
    sf.write(out / f"{stem}_before.wav", y, 44100)
    sf.write(out / f"{stem}_{a.tag}.wav", fixed, 44100)

    # verify: measured pitch of the result vs the planned line, and untouched audio outside regions
    tr2 = pitchmod.track(fixed, 44100, cfg)
    fs = 1 / core.FRAME_S
    inside = np.zeros(len(tr2.f0), bool)
    for r0, r1 in regions:
        inside[int(r0 * fs):int(r1 * fs)] = True
    m = min(len(tr2.f0), len(f0_new))
    ok = inside[:m] & (tr2.f0[:m] > 0) & (f0_new[:m] > 0)
    err = np.abs(1200 * np.log2(tr2.f0[:m][ok] / f0_new[:m][ok]))
    mask = np.ones(len(y), bool)
    for r0, r1 in regions:
        ctx = int(cfg["repair"]["context_s"] * 44100)
        mask[max(0, int(r0 * 44100)):int(r1 * 44100)] = False
    identical = np.array_equal(fixed[mask], y[mask])

    print(f"{a.take}: key {an.key['name']} (offset {an.key['offset']:+.0f} c), {len(an.flags)} flags")
    for f in chosen:
        print(f"  repairing {f.id} {f.start:.2f}-{f.end:.2f}s {f.kind}: {f.reason}")
    print(f"  regions: {[(round(r0, 2), round(r1, 2)) for r0, r1 in regions]}")
    print(f"  analysis {t1-t0:.1f}s, render {t2-t1:.1f}s | result pitch vs plan: median {np.median(err):.1f} c, "
          f"95th pct {np.percentile(err, 95):.1f} c | audio outside regions bit-identical: {identical}")
    print(f"  per-region gain: {[round(r['gain_db'], 2) for r in rep]} dB")

    # plot before / plan / after
    fig, ax = plt.subplots(figsize=(14, 5))
    ax.plot(an.track.times, an.track.cents / 100, color="#999", lw=2.5, label="before")
    ax.plot(an.track.times, core.hz_to_cents(f0_new) / 100, color="#1f77b4", lw=1, ls="--", label="planned")
    ax.plot(tr2.times, tr2.cents / 100, color="#d62728", lw=1, label="after (measured)")
    for n in an.notes:
        if np.isfinite(n.target):
            ax.hlines(n.target / 100, n.start, n.end, color="k", lw=2, alpha=.25)
    for r0, r1 in regions:
        ax.axvspan(r0, r1, color="orange", alpha=.15)
    c = an.track.cents / 100
    lo, hi = np.nanpercentile(c, 1) - 2, np.nanpercentile(c, 99) + 2
    ax.set_ylim(lo, hi)
    names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    ax.set_yticks(range(int(lo), int(hi) + 1))
    ax.set_yticklabels([f"{names[m % 12]}{m // 12 - 1}" for m in range(int(lo), int(hi) + 1)], fontsize=7)
    ax.grid(axis="y", alpha=.3)
    voiced = np.where(np.isfinite(c))[0]
    if len(voiced):
        ax.set_xlim(an.track.times[voiced[0]] - 0.2, an.track.times[voiced[-1]] + 0.2)
    ax.legend(loc="upper right")
    ax.set_title(f"{Path(a.take).name}: repaired regions shaded")
    fig.tight_layout()
    fig.savefig(out / f"{stem}_{a.tag}.png", dpi=110)
    (out / f"{stem}_{a.tag}.json").write_text(json.dumps({
        "regions": regions, "flags": [f.to_dict() for f in chosen], "key": an.key,
        "settings": cfg["repair"], "pitch_error_median_c": float(np.median(err)),
        "outside_bit_identical": bool(identical)}, indent=1))
    print(f"-> {out}/{stem}_{a.tag}.wav, {stem}_{a.tag}.png")


if __name__ == "__main__":
    main()
