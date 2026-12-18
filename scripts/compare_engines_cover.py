"""A/B test of the two neural repair engines on cover mode (notes), with the SAME target pitch line.

  Engine B  PC-NSF-HiFiGAN   keeps the take's own mel spectrum, re-vocodes it with the new pitch
  Engine C  SoulX-Singer SVC re-sings the take (Whisper content + pitch line + voice prompt from the take)

Both get the same f0_new (built exactly as scripts/cover.py, notes mode, whole take) and both are spliced
into the take the same way (hifigan_engine.repair's logic: voiced mask, 30 ms edge fades, loudness match).
Also renders each engine with the take's OWN pitch (same-pitch control = what the engine alone does).

Run:
  .venv/bin/python scripts/compare_engines_cover.py test_audio/cover/mine.wav test_audio/cover/original.wav
"""
import argparse
import json
import sys
import time
import warnings
from pathlib import Path

import librosa
import matplotlib
import numpy as np
import pyloudnorm
import soundfile as sf
import torch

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
from vocalfix.models.soulx_svc import SR as SR24, SoulXSVC  # noqa: E402
from vocalfix.render import hifigan_engine  # noqa: E402
from vocalfix.render.soulx_engine import to_50hz  # noqa: E402

SR = 44100
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']


# ---------------------------------------------------------------- copied from scripts/cover.py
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


# ---------------------------------------------------------------- splice (same logic as hifigan_engine.repair)
def splice(audio, y, track, region, cfg):
    """hifigan_engine.repair's splice, for an already-rendered full-length signal y (same length as audio)."""
    rc = cfg["repair"]
    n = len(audio)
    xf = max(1, int(rc["crossfade_ms"] / 1000 * SR))
    vmask = hifigan_engine._voiced_mask_samples(track.times, track.f0, n) if rc["keep_unvoiced"] else np.ones(n)
    ctx = int(rc["context_s"] * SR)
    r0, r1 = max(0, int(region[0] * SR)), min(n, int(region[1] * SR))
    a, b = max(0, r0 - ctx), min(n, r1 + ctx)
    y = y[a:b].copy()
    orig = audio[a:b]
    w = np.zeros(b - a)
    i0, i1 = r0 - a, r1 - a
    w[i0:i1] = 1.0
    L = min(xf, (i1 - i0) // 2)
    if L > 1:
        w[i0:i0 + L] = np.linspace(0, 1, L)
        w[i1 - L:i1] = np.linspace(1, 0, L)
    w *= vmask[a:b]
    sel = w > 0.5
    g = np.sqrt(np.mean(orig[sel] ** 2) / max(np.mean(y[sel] ** 2), 1e-12)) if sel.sum() > 100 else 1.0
    y = y * float(np.clip(g, 0.5, 2.0))
    out = audio.copy()
    out[a:b] = orig * (1 - w) + y * w
    wfull = np.zeros(n)
    wfull[a:b] = w
    return out, float(20 * np.log10(np.clip(g, 0.5, 2.0))), wfull


def splice_weight(audio, track, region, cfg):
    return splice(audio, np.zeros_like(audio), track, region, cfg)[2]


# ---------------------------------------------------------------- SoulX helpers
def best_prompt_window(track, dur_s, prompt_s):
    """Start time of the prompt_s window with the most voiced frames (the voice sample for SoulX)."""
    v = (track.f0 > 0).astype(float)
    k = int(prompt_s / core.FRAME_S)
    if len(v) <= k:
        return 0.0
    c = np.convolve(v, np.ones(k), mode="valid")
    return float(np.argmax(c) * core.FRAME_S)


def soulx_render(svc, my, track, f0_target, prompt_start, prompt_s, n_steps, seed=0):
    my24 = librosa.resample(my, orig_sr=SR, target_sr=SR24).astype(np.float32)
    n50 = int(np.ceil(len(my24) / 480))
    f0_all = to_50hz(track.times, track.f0, n50)
    tgt50 = to_50hz(track.times, f0_target, n50)
    p0, p1 = int(prompt_start * SR24), int((prompt_start + prompt_s) * SR24)
    prompt = my24[p0:p1]
    pf0 = f0_all[int(prompt_start / 0.02):][: int(np.ceil(len(prompt) / 480))]
    t = time.time()
    y24 = svc.convert(prompt, pf0, my24, tgt50, n_steps=n_steps, seed=seed)
    y = librosa.resample(y24.astype(np.float32), orig_sr=SR24, target_sr=SR).astype(np.float32)
    el = time.time() - t
    y = y[:len(my)] if len(y) >= len(my) else np.pad(y, (0, len(my) - len(y)))
    return y, el, dict(svc.timings)


# ---------------------------------------------------------------- metrics
def lsd_and_mfcc(ref, out, voiced10):
    """log-mel distance (dB, HiFiGAN's 128-bin mel, hop 512) and MFCC 2-13 cosine distance, voiced frames only."""
    voc = core.hifigan()
    mr, mo = voc.mel(ref), voc.mel(out)
    m = min(len(mr), len(mo))
    ft = (np.arange(m) + 0.5) * voc.hop / SR
    vf = voiced10[np.clip(np.round(ft / 0.01).astype(int), 0, len(voiced10) - 1)]
    d = (mo[:m] - mr[:m]) * 20 / np.log(10)          # natural log magnitude -> dB
    lsd = float(np.median(np.sqrt(np.mean(d[vf] ** 2, axis=1))))
    fc = librosa.mel_frequencies(n_mels=voc.h.num_mels, fmin=voc.h.fmin, fmax=voc.h.fmax)
    lo = fc < 11000                                  # SoulX is 24 kHz: compare it fairly below its band edge too
    lsd_lo = float(np.median(np.sqrt(np.mean(d[vf][:, lo] ** 2, axis=1))))
    cr = librosa.feature.mfcc(y=ref, sr=SR, n_mfcc=13, n_fft=2048, hop_length=512)[1:13]
    co = librosa.feature.mfcc(y=out, sr=SR, n_mfcc=13, n_fft=2048, hop_length=512)[1:13]
    k = min(cr.shape[1], co.shape[1])
    ftm = np.arange(k) * 512 / SR
    vm = voiced10[np.clip(np.round(ftm / 0.01).astype(int), 0, len(voiced10) - 1)]
    a, b = cr[:, :k][:, vm], co[:, :k][:, vm]
    cos = np.sum(a * b, 0) / (np.linalg.norm(a, axis=0) * np.linalg.norm(b, axis=0) + 1e-9)
    return lsd, lsd_lo, float(np.mean(1 - cos))


def hf_change_db(ref, out, voiced10, f_lo=12000):
    """Energy above f_lo on voiced frames, output vs take (dB). SoulX works at 24 kHz -> nothing above 12 kHz."""
    S = lambda x: np.abs(librosa.stft(x, n_fft=2048, hop_length=512)) ** 2  # noqa: E731
    sr_, so = S(ref), S(out)
    k = min(sr_.shape[1], so.shape[1])
    f = librosa.fft_frequencies(sr=SR, n_fft=2048)
    vm = voiced10[np.clip(np.round(np.arange(k) * 512 / SR / 0.01).astype(int), 0, len(voiced10) - 1)]
    er = sr_[f >= f_lo][:, :k][:, vm].sum()
    eo = so[f >= f_lo][:, :k][:, vm].sum()
    return float(10 * np.log10(max(eo, 1e-20) / max(er, 1e-20)))


def env_lag_ms(ref, out, max_ms=50):
    """Lag (ms) maximising correlation of 1 ms RMS envelopes; + = output is late."""
    h = SR // 1000
    def env(x):
        n = len(x) // h
        return np.sqrt(np.mean(x[:n * h].reshape(n, h) ** 2, axis=1))
    a, b = env(ref), env(out)
    a, b = a - a.mean(), b - b.mean()
    best, bl = -np.inf, 0
    for l in range(-max_ms, max_ms + 1):
        x, y = (a[:len(a) - l], b[l:]) if l >= 0 else (a[-l:], b[:len(b) + l])
        s = float(np.dot(x, y) / (np.linalg.norm(x) * np.linalg.norm(y) + 1e-12))
        if s > best:
            best, bl = s, l
    return bl, best


def seam_stats(ref, out, w, win_ms=5):
    """Max |sample-to-sample jump| near every place the splice weight leaves/enters 0 (and region ends),
    for the output and for the take itself at the same places."""
    on = (w > 0).astype(np.int8)
    edges = np.where(np.diff(on) != 0)[0]
    edges = np.concatenate([[0], edges, [len(ref) - 2]])
    k = int(win_ms / 1000 * SR)
    jo, jr, worst, wex = 0.0, 0.0, None, -np.inf
    for e in edges:
        a, b = max(0, e - k), min(len(ref) - 1, e + k)
        do = float(np.max(np.abs(np.diff(out[a:b + 1]))))
        dr = float(np.max(np.abs(np.diff(ref[a:b + 1]))))
        if do - dr > wex:
            wex, worst = do - dr, e / SR
        jo, jr = max(jo, do), max(jr, dr)
    return {"n_edges": int(len(edges)), "max_jump_out": jo, "max_jump_take": jr,
            "worst_edge_s": worst, "worst_edge_excess": float(wex)}


def edge_transients(ref, out, w, half_ms=1.5, side_ms=(5, 25)):
    """Click detector at every splice edge: RMS of the 2nd difference (a high-pass that a click lights up)
    in +-half_ms around the edge, relative to the same signal 5-25 ms either side (dB).
    Returns the worst value for the output, the take's value at that edge, and how many edges the output
    exceeds the take by > 6 dB."""
    on = (w > 0).astype(np.int8)
    edges = np.where(np.diff(on) != 0)[0]
    h, s0, s1 = int(half_ms / 1000 * SR), int(side_ms[0] / 1000 * SR), int(side_ms[1] / 1000 * SR)
    d2o, d2r = np.diff(out, 2), np.diff(ref, 2)
    def ratio(d2, e):
        c = d2[max(0, e - h):e + h]
        side = np.concatenate([d2[max(0, e - s1):max(0, e - s0)], d2[e + s0:e + s1]])
        return 20 * np.log10((np.sqrt(np.mean(c ** 2)) + 1e-9) / (np.sqrt(np.mean(side ** 2)) + 1e-9))
    ro = np.array([ratio(d2o, e) for e in edges])
    rr = np.array([ratio(d2r, e) for e in edges])
    i = int(np.argmax(ro))
    return {"edge_tr_out_db": float(ro[i]), "edge_tr_take_db": float(rr[i]), "edge_tr_at_s": float(edges[i] / SR),
            "edges_over_take_6db": int(np.sum(ro - rr > 6)), "n_splice_edges": int(len(edges))}


def unvoiced_lag_ms(ref, raw, vmask, max_ms=20, res_ms=0.25):
    """Timing check that ignores the pitch change: envelope cross-correlation on UNVOICED parts only
    (consonants/breaths are re-synthesised by both engines but not re-pitched). + = output late."""
    h = max(1, int(res_ms / 1000 * SR))
    def env(x):
        n = len(x) // h
        return np.sqrt(np.mean(x[:n * h].reshape(n, h) ** 2, axis=1))
    u = 1 - vmask[: (len(ref) // h) * h].reshape(-1, h).mean(1)
    a, b = env(ref) * u, env(raw) * u
    a, b = a - a.mean(), b - b.mean()
    L = int(max_ms / res_ms)
    best, bl = -np.inf, 0
    for l in range(-L, L + 1):
        x, y = (a[:len(a) - l], b[l:]) if l >= 0 else (a[-l:], b[:len(b) + l])
        c = float(np.dot(x, y) / (np.linalg.norm(x) * np.linalg.norm(y) + 1e-12))
        if c > best:
            best, bl = c, l
    return bl * res_ms, best


def click_check(ref, out):
    """Largest jump in the residual (out - take) relative to the take's own largest jump, anywhere."""
    r = out - ref
    return float(np.max(np.abs(np.diff(r)))), float(np.max(np.abs(np.diff(ref))))


def measure(name, out, my, tr_my, tr_or, orig_notes, mapping, f0_new, w, cfg, meter):
    tr = pitchmod.track(out, SR, cfg)
    plan = core.hz_to_cents(f0_new)
    got = tr.cents[:len(plan)]
    m = np.isfinite(plan) & np.isfinite(got)
    d = np.abs(got[m] - plan[m])
    plan_err = float(np.median(d))
    p90 = float(np.percentile(d, 90))
    nm = note_match(tr, tr_or, orig_notes, mapping)
    voiced10 = tr_my.f0 > 0
    lsd, lsd_lo, mfcc = lsd_and_mfcc(my, out, voiced10)
    hf = hf_change_db(my, out, voiced10)
    outside = w == 0
    ident = bool(np.array_equal(out[outside], my[outside]))
    n_diff_outside = int(np.sum(out[outside] != my[outside]))
    seams = seam_stats(my, out, w)
    rj, tj = click_check(my, out)
    et = edge_transients(my, out, w)
    lufs_out, lufs_my = meter.integrated_loudness(out.astype(np.float64)), meter.integrated_loudness(my.astype(np.float64))
    lag, corr = env_lag_ms(my, out)
    return {"name": name, "plan_err_c": plan_err, "plan_err_p90_c": p90, "notes_hit": nm[0], "notes_med_c": nm[1],
            "notes_n": nm[2], "lsd_db": lsd, "lsd_lt11k_db": lsd_lo, "mfcc_cos": mfcc, "hf12k_db": hf, "outside_identical": ident,
            "outside_samples": int(outside.sum()), "outside_changed": n_diff_outside,
            "touched_pct": float(100 * np.mean(w > 0)), **seams, **et, "residual_max_jump": rj, "take_max_jump": tj,
            "lufs_diff": float(lufs_out - lufs_my), "lag_ms": lag, "env_corr": corr,
            "peak": float(np.max(np.abs(out))), "_track": tr}


# ---------------------------------------------------------------- plots
def pitch_plot(path, tr_my, orig_w_shifted, f0_new, results):
    fig, ax = plt.subplots(figsize=(18, 6))
    ax.plot(tr_my.times, orig_w_shifted / 100, color="#d62728", lw=4, alpha=.30, label="original, warped to my timing (octave-matched)")
    ax.plot(tr_my.times, tr_my.cents / 100, color="#999", lw=1, label="my take, before")
    ax.plot(tr_my.times, core.hz_to_cents(f0_new) / 100, color="k", lw=1, ls="--", label="target f0_new (both engines)")
    cols = {"hifigan_notes": "#1f77b4", "soulx16_notes": "#2ca02c", "soulx8_notes": "#ff7f0e"}
    for k, col in cols.items():
        r = results[k]
        ax.plot(r["_track"].times, r["_track"].cents / 100, color=col, lw=1.2,
                label=f"{k} measured (plan err {r['plan_err_c']:.1f} c, notes {r['notes_hit']:.0%})")
    c = tr_my.cents[np.isfinite(tr_my.cents)] / 100
    lo, hi = np.percentile(c, 1) - 2, np.percentile(c, 99) + 2
    ax.set_ylim(lo, hi)
    ax.set_yticks(range(int(lo), int(hi) + 1))
    ax.set_yticklabels([f"{NAMES[k % 12]}{k // 12 - 1}" for k in range(int(lo), int(hi) + 1)], fontsize=8)
    ax.grid(alpha=.3)
    ax.legend(loc="upper right", fontsize=8)
    ax.set_xlabel("time (s)")
    ax.set_title("Cover notes mode: target pitch vs what each engine actually sang")
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def spec_plot(path, sigs, t0, t1):
    fig, axs = plt.subplots(len(sigs), 1, figsize=(14, 3.2 * len(sigs)), sharex=True)
    a, b = int(t0 * SR), int(t1 * SR)
    for ax, (lab, x) in zip(axs, sigs):
        S = librosa.amplitude_to_db(np.abs(librosa.stft(x[a:b], n_fft=2048, hop_length=256)), ref=1.0)
        librosa.display.specshow(S, sr=SR, hop_length=256, x_axis="time", y_axis="linear", ax=ax,
                                 vmin=-90, vmax=10, cmap="magma")
        ax.set_ylim(0, 16000)
        ax.set_title(lab, fontsize=10)
        ax.axhline(12000, color="w", lw=.6, ls=":")
    axs[-1].set_xlabel(f"time from {t0:.2f} s")
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


# ---------------------------------------------------------------- main
def main():
    import librosa.display  # noqa: F401
    ap = argparse.ArgumentParser()
    ap.add_argument("mine")
    ap.add_argument("original")
    ap.add_argument("--out", default=str(ROOT / "outputs/compare_cover"))
    ap.add_argument("--prompt-s", type=float, default=4.0, help="length of the SoulX voice sample from the take")
    ap.add_argument("--threads", type=int, default=0, help="onnxruntime/torch threads (0 = default)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = core.load_config()
    if a.threads:
        torch.set_num_threads(a.threads)

    # ---- analysis + target exactly as scripts/cover.py (notes mode, whole take)
    t0 = time.time()
    my = core.load_audio(a.mine, SR)
    orig = core.load_audio(a.original, SR)
    tr_my = pitchmod.track(my, SR, cfg)
    tr_or = pitchmod.track(orig, SR, cfg)
    orig_notes = notesmod.extract(orig, SR, tr_or, cfg)
    mapping, lag0 = alignmod.align(my, tr_my, orig, tr_or, SR)
    f0_new, tgt, info = transfer.build(tr_my, tr_or, orig_notes, mapping, cfg, mode="notes")
    dur = len(my) / SR
    region = (0.0, dur)
    fr = np.arange(len(f0_new)) * core.FRAME_S
    f0_new = np.where((fr >= region[0]) & (fr < region[1]), f0_new, tr_my.f0)
    orig_w = alignmod.warp(tr_or.cents, mapping) + info["octave_shift_c"]
    print(f"analysis {time.time()-t0:.1f}s | {dur:.2f}s take | {len(orig_notes)} original notes | "
          f"octave shift {info['octave_shift_c']:+d} c | global offset {lag0*10:+d} ms")
    nb = note_match(tr_my, tr_or, orig_notes, mapping)
    print(f"BEFORE: notes within 30 c {nb[0]:.0%} of {nb[2]} (median {nb[1]:.0f} c)")

    meter = pyloudnorm.Meter(SR)
    w = splice_weight(my, tr_my, region, cfg)
    sf.write(out / "mine_before.wav", my, SR)
    sf.write(out / "original.wav", orig, SR)
    renders, timings, gains, raws = {}, {}, {}, {}

    # ---- Engine B: HiFiGAN (warm the model first so render time excludes loading)
    t = time.time()
    core.hifigan()
    hifi_load = time.time() - t
    hifigan_engine.render_window(my, tr_my.times, tr_my.f0, 0, SR)
    for key, f0 in (("hifigan_notes", f0_new), ("hifigan_samepitch", tr_my.f0)):
        torch.manual_seed(0)
        t = time.time()
        y, rep = hifigan_engine.repair(my, tr_my, f0, [region], cfg)
        timings[key] = time.time() - t
        renders[key], gains[key] = y, rep[0]["gain_db"]
        print(f"{key}: {timings[key]:.2f}s, level change {gains[key]:+.2f} dB")
    # sanity: my splice() reproduces repair() exactly when fed HiFiGAN's own raw render
    torch.manual_seed(0)
    n = len(my)
    ctx = int(cfg["repair"]["context_s"] * SR)
    raw = hifigan_engine.render_window(my, tr_my.times, f0_new, 0, min(n, int(dur * SR) + ctx))
    raw = np.pad(raw, (0, n - len(raw)))
    raws["hifigan_notes"] = raw
    torch.manual_seed(0)
    raws["hifigan_samepitch"] = np.pad(hifigan_engine.render_window(my, tr_my.times, tr_my.f0, 0, n), (0, 0))
    chk, _, _ = splice(my, raw, tr_my, region, cfg)
    splice_check = float(np.max(np.abs(chk - renders["hifigan_notes"])))
    print(f"splice() vs hifigan_engine.repair(): max |diff| = {splice_check:.2e} (0 = identical splice logic)")

    # ---- Engine C: SoulX-Singer (CPU provider: faster than CoreML in phase 0)
    t = time.time()
    svc = SoulXSVC(ROOT / "models", providers=("CPUExecutionProvider",))
    soulx_load = time.time() - t
    ps = best_prompt_window(tr_my, dur, a.prompt_s)
    print(f"SoulX loaded in {soulx_load:.1f}s | voice prompt = take {ps:.2f}-{ps+a.prompt_s:.2f} s")
    soulx_render(svc, my[: SR * 2], tr_my, tr_my.f0, 0.0, 1.0, 1)          # warm-up (first-run overhead)
    soulx_detail = {}
    for key, f0, steps in (("soulx16_notes", f0_new, 16), ("soulx8_notes", f0_new, 8),
                           ("soulx_samepitch", tr_my.f0, 16)):
        y, el, tm = soulx_render(svc, my, tr_my, f0, ps, a.prompt_s, steps)
        raws[key] = y
        fixed, g, _ = splice(my, y, tr_my, region, cfg)
        renders[key], gains[key] = fixed, g
        timings[key] = el
        soulx_detail[key] = tm
        print(f"{key}: {el:.2f}s ({tm}), level change {g:+.2f} dB")

    # ---- measure
    results = {}
    for key, y in renders.items():
        f0_ref = tr_my.f0 if "samepitch" in key else f0_new
        r = measure(key, y, my, tr_my, tr_or, orig_notes, mapping, f0_ref, w, cfg, meter)
        r["render_s"], r["gain_db"] = timings[key], gains[key]
        if key in raws:
            r["raw_lag_ms"], r["raw_env_corr"] = env_lag_ms(my, raws[key])
            vm = hifigan_engine._voiced_mask_samples(tr_my.times, tr_my.f0, len(my))
            r["raw_unv_lag_ms"], r["raw_unv_corr"] = unvoiced_lag_ms(my, raws[key], vm)
        results[key] = r
        sf.write(out / f"{key}.wav", y, SR)
    # before (reference row)
    rb = measure("before", my, my, tr_my, tr_or, orig_notes, mapping, f0_new, w, cfg, meter)

    # ---- plots
    pitch_plot(out / "pitch_compare.png", tr_my, orig_w, f0_new, results)
    # 1.5 s zoom: the window where the plan moves my pitch the most (voiced frames)
    dc = np.abs(core.hz_to_cents(f0_new) - tr_my.cents)
    dc = np.where(np.isfinite(dc), dc, 0)
    k = 150
    s = np.convolve(dc, np.ones(k), mode="valid")
    z0 = float(np.argmax(s) * core.FRAME_S)
    z0 = min(max(0.0, z0), dur - 1.5)
    spec_plot(out / "spectrogram_zoom.png",
              [("my take (before)", my), ("HiFiGAN notes", renders["hifigan_notes"]),
               ("SoulX 16 steps notes", renders["soulx16_notes"])], z0, z0 + 1.5)

    # ---- table
    cols = ["render_s", "plan_err_c", "plan_err_p90_c", "notes_hit", "notes_n", "notes_med_c", "lsd_db", "lsd_lt11k_db",
            "mfcc_cos", "hf12k_db", "outside_identical", "outside_changed", "max_jump_out", "max_jump_take",
            "edge_tr_out_db", "edge_tr_take_db", "edges_over_take_6db", "lufs_diff", "gain_db", "lag_ms",
            "raw_lag_ms", "raw_unv_lag_ms"]
    print("\n" + "version".ljust(20) + " ".join(c[:10].rjust(11) for c in cols))
    rows = {"before": rb, **results}
    for k_, r in rows.items():
        cells = []
        for c in cols:
            v = r.get(c, "")
            cells.append((f"{v:.3f}" if isinstance(v, float) else str(v)).rjust(11))
        print(k_.ljust(20) + " ".join(cells))
    dump = {k_: {c: v for c, v in r.items() if not c.startswith("_")} for k_, r in rows.items()}
    meta = {"dur_s": dur, "n_orig_notes": len(orig_notes), "octave_shift_c": info["octave_shift_c"],
            "prompt": [ps, ps + a.prompt_s], "load_s": {"hifigan": hifi_load, "soulx": soulx_load},
            "soulx_stage_s": soulx_detail, "splice_check_max_abs": splice_check, "zoom": [z0, z0 + 1.5],
            "before_notes": nb, "touched_pct": float(100 * np.mean(w > 0)),
            "torch_threads": torch.get_num_threads()}
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": dump}, indent=1, default=str))
    print(json.dumps(meta, indent=1, default=str))
    print(f"-> {out}")


if __name__ == "__main__":
    main()
