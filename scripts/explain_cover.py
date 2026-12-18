"""Step-by-step walkthrough of cover mode on real files: one plot (and some audio) per stage.

Run: .venv/bin/python scripts/explain_cover.py mine.wav original.wav [--zoom 1.8-3.4]
Writes outputs/explain/ (PNGs, WAVs, steps.json) for the walkthrough page.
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
from scipy.signal import medfilt

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vocalfix import core  # noqa: E402
from vocalfix.analysis import notes as notesmod  # noqa: E402
from vocalfix.analysis import pitch as pitchmod  # noqa: E402
from vocalfix.analysis.notes import _dwell_centre  # noqa: E402
from vocalfix.cover import align as alignmod  # noqa: E402
from vocalfix.cover import transfer  # noqa: E402
from vocalfix.render import hifigan_engine  # noqa: E402

SR = 44100
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
MINE, ORIG, PLAN, AFTER, GREY = "#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#888888"


def note_axis(ax, lo, hi):
    lo, hi = int(np.floor(lo)), int(np.ceil(hi))
    ax.set_ylim(lo - 0.5, hi + 0.5)
    ax.set_yticks(range(lo, hi + 1))
    ax.set_yticklabels([f"{NAMES[k % 12]}{k // 12 - 1}" for k in range(lo, hi + 1)], fontsize=8)
    ax.grid(alpha=.3)


def save(fig, out, name):
    fig.tight_layout()
    fig.savefig(out / name, dpi=100)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mine")
    ap.add_argument("original")
    ap.add_argument("--zoom", default="1.8-3.4")
    ap.add_argument("--out", default=str(ROOT / "outputs/explain"))
    a = ap.parse_args()
    z0, z1 = (float(x) for x in a.zoom.split("-"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = core.load_config()
    rc = cfg["repair"]
    T = {}

    # ---- step 1: load
    my, orig = core.load_audio(a.mine, SR), core.load_audio(a.original, SR)
    t = np.arange(len(my)) / SR
    fig, axs = plt.subplots(2, 1, figsize=(16, 4), sharex=True)
    axs[0].plot(np.arange(len(orig)) / SR, orig, color=ORIG, lw=.4)
    axs[0].set_ylabel("original")
    axs[1].plot(t, my, color=MINE, lw=.4)
    axs[1].set_ylabel("mine")
    axs[1].set_xlabel("time (s)")
    for ax in axs:
        ax.axvspan(z0, z1, color="orange", alpha=.15)
    save(fig, out, "01_load.png")

    # ---- step 2: pitch tracking (AI: RMVPE + SwiftF0)
    t0 = time.time()
    tr_my = pitchmod.track(my, SR, cfg)
    tr_or = pitchmod.track(orig, SR, cfg)
    T["pitch_s"] = time.time() - t0
    c_my, c_or = tr_my.cents / 100, tr_or.cents / 100
    sw = core.hz_to_cents(tr_my.f0_swift) / 100
    fig, axs = plt.subplots(1, 2, figsize=(16, 4.2), gridspec_kw={"width_ratios": [2.2, 1]})
    axs[0].plot(tr_or.times, c_or, color=ORIG, lw=1, label="original")
    axs[0].plot(tr_my.times, c_my, color=MINE, lw=1, label="mine")
    axs[0].axvspan(z0, z1, color="orange", alpha=.15)
    note_axis(axs[0], np.nanpercentile(np.r_[c_my, c_or], 1) - 1, np.nanpercentile(np.r_[c_my, c_or], 99) + 1)
    axs[0].legend(fontsize=8, loc="upper right")
    axs[0].set_title("pitch every 10 ms (RMVPE)")
    zm = (tr_my.times >= z0) & (tr_my.times <= z1)
    axs[1].plot(tr_my.times[zm], c_my[zm], color=MINE, lw=2.5, alpha=.5, label="RMVPE")
    axs[1].plot(tr_my.times[zm], sw[zm], color="k", lw=.8, ls="--", label="SwiftF0 (cross-check)")
    unc = zm & tr_my.uncertain
    axs[1].scatter(tr_my.times[unc], c_my[unc], color="red", s=8, label="trackers disagree", zorder=5)
    note_axis(axs[1], np.nanmin(c_my[zm]) - .5, np.nanmax(c_my[zm]) + .5)
    axs[1].legend(fontsize=7, loc="lower right")
    axs[1].set_title(f"zoom {z0}-{z1}s: two trackers agree")
    save(fig, out, "02_pitch.png")
    v = np.isfinite(tr_my.cents) & np.isfinite(core.hz_to_cents(tr_my.f0_swift))
    T["tracker_agreement_c"] = float(np.median(np.abs(tr_my.cents[v] - core.hz_to_cents(tr_my.f0_swift)[v])))

    # ---- step 3: notes of the original (AI: GAME) + dwell centre (code)
    t0 = time.time()
    orig_notes = notesmod.extract(orig, SR, tr_or, cfg)
    T["notes_s"] = time.time() - t0
    fig, ax = plt.subplots(figsize=(16, 4))
    ax.plot(tr_or.times, c_or, color=ORIG, lw=1, label="original pitch")
    for i, n in enumerate(orig_notes):
        ax.hlines(n.centre / 100, n.start, n.end, color="k", lw=4, alpha=.55, label="note (GAME boundary + dwell pitch)" if i == 0 else None)
        ax.axvline(n.start, color="k", lw=.4, alpha=.3)
    note_axis(ax, np.nanpercentile(c_or, 1) - 1, np.nanpercentile(c_or, 99) + 1)
    ax.legend(fontsize=8, loc="upper right")
    ax.set_title(f"the original turned into {len(orig_notes)} notes")
    ax.set_xlabel("time (s)")
    save(fig, out, "03_notes.png")

    # ---- step 4: alignment (code: DTW)
    t0 = time.time()
    mapping, lag0 = alignmod.align(my, tr_my, orig, tr_or, SR)
    T["align_s"] = time.time() - t0
    orig_w = alignmod.warp(tr_or.cents, mapping) / 100
    warp_ms = (mapping - np.arange(len(mapping))) * 10
    fig, axs = plt.subplots(2, 1, figsize=(16, 5.5), sharex=True, gridspec_kw={"height_ratios": [1, 2]})
    axs[0].plot(tr_my.times, warp_ms, color="k", lw=1)
    axs[0].axhline(0, color=GREY, lw=.5)
    axs[0].set_ylabel("original is\nlater by (ms)")
    axs[0].set_title("time warp: how far the original's timing is from mine, moment by moment")
    axs[1].plot(tr_or.times, c_or, color=ORIG, lw=1, alpha=.35, ls="--", label="original, as recorded")
    axs[1].plot(tr_my.times, orig_w, color=ORIG, lw=1.6, label="original, warped onto my timing")
    axs[1].plot(tr_my.times, c_my, color=MINE, lw=1, label="mine")
    note_axis(axs[1], np.nanpercentile(c_my, 1) - 1, np.nanpercentile(c_my, 99) + 1)
    axs[1].legend(fontsize=8, loc="upper right")
    axs[1].set_xlabel("time (s)")
    save(fig, out, "04_align.png")
    T["lag_ms"] = int(lag0 * 10)
    T["warp_median_ms"] = float(np.median(np.abs(warp_ms)))
    T["warp_max_ms"] = float(np.max(np.abs(warp_ms)))

    # ---- step 5: target pitch line (code)
    f0_new, tgt, info = transfer.build(tr_my, tr_or, orig_notes, mapping, cfg, mode="notes")
    my_c = tr_my.cents
    idx = np.arange(len(my_c))
    vv = np.isfinite(my_c)
    slow = medfilt(np.where(vv, my_c, np.interp(idx, idx[vv], my_c[vv])), 2 * int(0.10 / core.FRAME_S) + 1)
    dev = np.clip(np.where(vv, my_c - slow, 0), -40, 40)
    note_w = alignmod.warp(transfer._note_line(orig_notes, len(tr_or.cents)), mapping)
    plan = core.hz_to_cents(f0_new) / 100
    zm = (tr_my.times >= z0) & (tr_my.times <= z1)
    tz = tr_my.times[zm]
    fig, axs = plt.subplots(3, 1, figsize=(16, 9), sharex=True, gridspec_kw={"height_ratios": [2, 1, 2]})
    axs[0].plot(tz, c_my[zm], color=MINE, lw=1.4, label="mine (sung)")
    axs[0].plot(tz, slow[zm] / 100, color=MINE, lw=3, alpha=.3, label="my slow line (median filter)")
    axs[0].step(tz, note_w[zm] / 100, color=ORIG, lw=2, where="mid", alpha=.6, label="original's notes (warped)")
    axs[0].plot(tz, tgt[zm] / 100, color=ORIG, lw=1, ls="--", label=f"note target, glides over {rc['transition_ms']:.0f} ms")
    lo, hi = np.nanmin(np.r_[c_my[zm], plan[zm]]) - .5, np.nanmax(np.r_[c_my[zm], plan[zm]]) + .5
    note_axis(axs[0], lo, hi)
    axs[0].legend(fontsize=8, loc="upper left")
    axs[0].set_title("A. where I am vs where the original's notes are")
    axs[1].plot(tz, np.where(vv[zm], dev[zm], np.nan), color=MINE, lw=1)
    axs[1].axhline(0, color=GREY, lw=.5)
    axs[1].set_ylabel("cents")
    axs[1].set_title("B. my own movement = mine minus my slow line (vibrato, small wobble), kept, max ±40 c")
    axs[2].plot(tz, c_my[zm], color=MINE, lw=1, alpha=.5, label="mine (sung)")
    axs[2].plot(tz, plan[zm], color=PLAN, lw=1.8, label=f"PLAN = note target + {rc['humanize']:g} × my movement")
    axs[2].step(tz, note_w[zm] / 100, color=ORIG, lw=2, where="mid", alpha=.35)
    note_axis(axs[2], lo, hi)
    axs[2].legend(fontsize=8, loc="upper left")
    axs[2].set_title("C. the new pitch line I hand to the renderer")
    axs[2].set_xlabel("time (s)")
    save(fig, out, "05_target.png")

    # ---- step 6: render (AI: PC-NSF-HiFiGAN) — show mel spectrogram with harmonics moved
    voc = core.hifigan()
    a0, a1 = int(z0 * SR), int(z1 * SR)
    t0 = time.time()
    y_rt = hifigan_engine.render_window(my, tr_my.times, tr_my.f0, 0, len(my))      # same pitch: vocoder alone
    y_new = hifigan_engine.render_window(my, tr_my.times, f0_new, 0, len(my))       # new pitch, before splicing
    T["render_s"] = (time.time() - t0) / 2
    mel_in = voc.mel(my[a0:a1]).T
    mel_out = voc.mel(y_new[a0:a1]).T
    fig, axs = plt.subplots(1, 2, figsize=(16, 4.5), sharey=True)
    ext = [z0, z1, 0, mel_in.shape[0]]
    for ax, m, title in ((axs[0], mel_in, "input: my recording (its mel spectrogram is kept)"),
                         (axs[1], mel_out, "output: same mel envelope, harmonics follow the new pitch")):
        ax.imshow(m, origin="lower", aspect="auto", extent=ext, cmap="magma", vmin=-9, vmax=np.max(mel_in))
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("time (s)")
        ax.set_ylim(0, 70)
    axs[0].set_ylabel("mel band (low → high)")
    save(fig, out, "06_render.png")

    # ---- step 7: splice (code)
    fixed, rep = hifigan_engine.repair(my, tr_my, f0_new, [(0.0, len(my) / SR)], cfg)
    vmask = hifigan_engine._voiced_mask_samples(tr_my.times, tr_my.f0, len(my))
    fig, axs = plt.subplots(2, 1, figsize=(16, 4.5), sharex=True)
    axs[0].plot(t[a0:a1], my[a0:a1], color=GREY, lw=.4, label="my recording")
    axs[0].set_title("where the new audio is used: 1 = rendered, 0 = my original audio (breaths, consonants, silence)")
    axs[0].legend(fontsize=8, loc="upper right")
    axs[1].fill_between(t[a0:a1], 0, vmask[a0:a1], color=PLAN, alpha=.4)
    axs[1].set_ylim(0, 1.1)
    axs[1].set_ylabel("rendered share")
    axs[1].set_xlabel("time (s)")
    save(fig, out, "07_splice.png")
    T["gain_db"] = rep[0]["gain_db"]
    T["unvoiced_share"] = float(np.mean(vmask < 0.5))

    # ---- step 8: check (AI pitch tracker again + code)
    tr_f = pitchmod.track(fixed, SR, cfg)
    rows = []
    for n in orig_notes:
        if n.end - n.start < 0.12 or not np.isfinite(n.centre):
            continue
        fr = np.where((mapping >= n.start * 100 + 4) & (mapping < n.end * 100 - 3))[0]
        b, af = my_c[fr], tr_f.cents[fr[fr < len(tr_f.cents)]]
        b, af = b[np.isfinite(b)], af[np.isfinite(af)]
        if len(b) < 5 or len(af) < 5:
            continue
        fold = lambda d: float(np.sign(d) * min(abs(d), abs(((d + 600) % 1200) - 600)))  # noqa: E731
        rows.append((n.start, fold(_dwell_centre(b) - n.centre), fold(_dwell_centre(af) - n.centre)))
    rows = np.array(rows)
    fig, axs = plt.subplots(2, 1, figsize=(16, 7))
    axs[0].plot(tr_my.times, orig_w, color=ORIG, lw=3, alpha=.3, label="original (warped)")
    axs[0].plot(tr_my.times, c_my, color=GREY, lw=1, label="mine, before")
    axs[0].plot(tr_f.times, tr_f.cents / 100, color=AFTER, lw=1.2, label="mine, after (measured from the new audio)")
    note_axis(axs[0], np.nanpercentile(c_my, 1) - 1, np.nanpercentile(c_my, 99) + 1)
    axs[0].legend(fontsize=8, loc="upper right")
    x = np.arange(len(rows))
    axs[1].bar(x - .2, rows[:, 1], .4, color=GREY, label="before")
    axs[1].bar(x + .2, rows[:, 2], .4, color=AFTER, label="after")
    axs[1].axhspan(-30, 30, color=PLAN, alpha=.1, label="±30 c")
    axs[1].set_xticks(x)
    axs[1].set_xticklabels([f"{s:.1f}s" for s in rows[:, 0]], fontsize=7, rotation=90)
    axs[1].set_ylabel("cents off the original's note")
    axs[1].legend(fontsize=8)
    axs[1].set_title("every note of the original: how far off I was, before and after")
    save(fig, out, "08_check.png")
    T["notes_ok_before"] = float(np.mean(np.abs(rows[:, 1]) < 30))
    T["notes_ok_after"] = float(np.mean(np.abs(rows[:, 2]) < 30))
    T["n_notes_scored"] = int(len(rows))
    m = np.isfinite(plan) & np.isfinite(tr_f.cents[:len(plan)])
    T["follows_plan_c"] = float(np.median(np.abs(tr_f.cents[:len(plan)][m] / 100 - plan[m]) * 100))
    mask = vmask < 1e-9
    T["untouched_identical"] = bool(np.array_equal(fixed[mask], my[mask]))

    # ---- demo audio
    sf.write(out / "a_mine.wav", my, SR)
    sf.write(out / "b_vocoder_only.wav", y_rt, SR)
    cfg0 = core.load_config()
    cfg0["repair"]["humanize"] = 0.0
    f0_flat, _, _ = transfer.build(tr_my, tr_or, orig_notes, mapping, cfg0, mode="notes")
    sf.write(out / "c_notes_no_movement.wav", hifigan_engine.repair(my, tr_my, f0_flat, [(0.0, len(my) / SR)], cfg0)[0], SR)
    sf.write(out / "d_final.wav", fixed, SR)
    sf.write(out / "e_original.wav", orig, SR)
    T["n_orig_notes"] = len(orig_notes)
    (out / "steps.json").write_text(json.dumps(T, indent=1))
    print(json.dumps(T, indent=1))


if __name__ == "__main__":
    main()
