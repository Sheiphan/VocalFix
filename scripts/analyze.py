"""Analyse a take: pitch, notes, key, flags -> JSON + PNG.

Run: .venv/bin/python scripts/analyze.py my_take.wav [--tuned tuned_take.wav] [--out outputs/analysis]
"""
import argparse
import json
import sys
import time
import warnings
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vocalfix import core  # noqa: E402
from vocalfix.analysis import analyze  # noqa: E402

COLORS = {"off_pitch": "#d62728", "shaky": "#ff7f0e", "drift": "#bcbd22", "late_landing": "#9467bd",
          "uncertain": "#7f7f7f", "large_correction": "#e377c2", "step_transition": "#17becf",
          "flattened": "#8c564b"}


def plot(an, path, title):
    fig, ax = plt.subplots(figsize=(14, 5))
    c = an.track.cents / 100
    ax.plot(an.track.times, c, color="#1f77b4", lw=1.2, label="my pitch")
    if an.track_tuned is not None:
        ax.plot(an.track_tuned.times, an.track_tuned.cents / 100, color="#2ca02c", lw=1, alpha=.8, label="tuned")
    for n in an.notes:
        if np.isfinite(n.target):
            ax.hlines(n.target / 100, n.start, n.end, color="k", lw=2, alpha=.35)
    seen = set()
    for f in an.flags:
        lab = f.kind if f.kind not in seen else None
        seen.add(f.kind)
        ax.axvspan(f.start, f.end, color=COLORS.get(f.kind, "r"), alpha=.18, label=lab)
    lo, hi = np.nanpercentile(c, 1) - 2, np.nanpercentile(c, 99) + 2
    ax.set_ylim(lo, hi)
    ax.set_yticks(range(int(lo), int(hi) + 1))
    ax.set_yticklabels([f"{['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'][m % 12]}{m // 12 - 1}"
                        for m in range(int(lo), int(hi) + 1)], fontsize=7)
    ax.grid(axis="y", alpha=.3)
    ax.set_xlabel("time (s)")
    ax.set_title(f"{title} | key {an.key['name']} | tuning offset {an.key['offset']:+.0f} c | {len(an.flags)} flags")
    ax.legend(loc="upper right", fontsize=8, ncol=3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("take")
    ap.add_argument("--tuned")
    ap.add_argument("--out", default=str(ROOT / "outputs/analysis"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    y = core.load_audio(a.take, 44100)
    tuned = core.load_audio(a.tuned, 44100) if a.tuned else None
    t = time.time()
    an = analyze(y, 44100, tuned=tuned)
    el = time.time() - t
    stem = Path(a.take).stem if not a.take.endswith("0003.wav") else Path(a.take).parent.name + "_" + Path(a.take).stem
    (out / f"{stem}.json").write_text(json.dumps(an.to_dict(), indent=1))
    plot(an, out / f"{stem}.png", Path(a.take).name)
    print(f"{a.take}: {an.duration:.1f}s analysed in {el:.1f}s | key {an.key['name']} (offset {an.key['offset']:+.0f} c) "
          f"| {len(an.notes)} notes | {len(an.flags)} flags")
    for f in an.flags:
        print(f"  {f.id} {f.start:6.2f}-{f.end:5.2f}s  {f.kind:16s} {f.severity:6s} {f.reason}")
    print(f"-> {out / (stem + '.png')}")


if __name__ == "__main__":
    main()
