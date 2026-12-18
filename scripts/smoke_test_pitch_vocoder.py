"""Phase 0 smoke test: pitch trackers + PC-NSF-HiFiGAN round trip and pitch moves.

Run: .venv/bin/python scripts/smoke_test_pitch_vocoder.py [clip.wav]
Writes WAVs to outputs/smoke/ for listening and prints numbers.
"""
import sys
import time
import warnings
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from swift_f0 import SwiftF0  # noqa: E402

from vocalfix import core  # noqa: E402
from vocalfix.models.nsf_hifigan import NsfHifiGAN  # noqa: E402
from vocalfix.models.rmvpe import RMVPE  # noqa: E402

OUT = ROOT / "outputs" / "smoke"
OUT.mkdir(parents=True, exist_ok=True)
VOC = core.MODELS / "pc_nsf_hifigan/pc_nsf_hifigan_44.1k_hop512_128bin_2025.02/model.ckpt"


def cents(a, b):
    return 1200 * np.log2(a / b)


def to_grid(times_src, f0_src, times_dst):
    """Resample f0 to new frame times; interpolate through unvoiced gaps (vocoder needs f0 everywhere)."""
    voiced = f0_src > 0
    if voiced.sum() < 2:
        return np.zeros_like(times_dst)
    logf = np.interp(times_dst, times_src[voiced], np.log2(f0_src[voiced]))
    return 2 ** logf


def voiced_mask_on_grid(times_src, f0_src, times_dst):
    return np.interp(times_dst, times_src, (f0_src > 0).astype(float)) > 0.5


def main():
    clip = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "test_audio/gtsinger/tenor1/0003.wav"
    y, sr = sf.read(clip, always_2d=False)
    if y.ndim > 1:
        y = y.mean(1)
    dur = len(y) / sr
    y44 = librosa.resample(y, orig_sr=sr, target_sr=44100)
    y16 = librosa.resample(y, orig_sr=sr, target_sr=16000)
    print(f"clip: {clip.relative_to(ROOT)}  {dur:.2f}s  sr={sr}")

    # --- pitch trackers ---
    t = time.time()
    sw = SwiftF0().detect(y16, 16000)
    t_sw = time.time() - t
    sw_f0 = np.where(sw.confidence >= 0.5, sw.pitch_hz, 0.0)
    rm = RMVPE(core.MODELS / "rmvpe/rmvpe.pt")
    rm.track(y16[:16000])  # warm-up
    t = time.time()
    rm_f0, rm_conf, rm_t = rm.track(y16, threshold=0.6)
    t_rm = time.time() - t
    sw_on_rm = np.interp(rm_t, sw.timestamps, sw_f0, left=0, right=0)
    both = (rm_f0 > 0) & (sw_on_rm > 0)
    d = np.abs(cents(rm_f0[both], sw_on_rm[both]))
    print(f"SwiftF0: {t_sw*1000:.0f} ms ({dur/t_sw:.0f}x real time), voiced {np.mean(sw_f0>0):.0%}")
    print(f"RMVPE  : {t_rm*1000:.0f} ms ({dur/t_rm:.0f}x real time, CPU), voiced {np.mean(rm_f0>0):.0%}")
    print(f"Tracker agreement on frames both call voiced: median |diff| {np.median(d):.1f} c, "
          f"95th pct {np.percentile(d,95):.1f} c, >50 c on {np.mean(d>50):.1%} of frames")

    # --- vocoder round trip ---
    voc = NsfHifiGAN(VOC)
    mel = voc.mel(y44)
    n = mel.shape[0]
    vt = (np.arange(n) + 0.5) * voc.hop / voc.sr
    f0v = to_grid(rm_t, rm_f0, vt)
    vmask = voiced_mask_on_grid(rm_t, rm_f0, vt)
    voc.synth(mel[:20], f0v[:20])  # warm-up
    t = time.time()
    rt = voc.synth(mel, f0v)
    t_voc = time.time() - t
    print(f"Vocoder round trip: {t_voc*1000:.0f} ms ({dur/t_voc:.1f}x real time, CPU)")
    sf.write(OUT / "00_original_44k.wav", y44, 44100)
    sf.write(OUT / "01_vocoder_roundtrip.wav", rt, 44100)
    mel_rt = voc.mel(rt[: len(y44)])
    m = min(len(mel_rt), n)
    lsd = np.sqrt(np.mean(((mel[:m] - mel_rt[:m]) * 20 / np.log(10)) ** 2, axis=1))
    print(f"Round-trip log-mel distance: median {np.median(lsd):.2f} dB, voiced-only "
          f"{np.median(lsd[vmask[:m]]):.2f} dB  (lower = closer; ~1-3 dB is usually transparent-ish)")

    # --- pitch moves: keep mel, change f0 ---
    for shift in (50, 100, 300, -300):
        f0s = f0v * 2 ** (shift / 1200)
        out = voc.synth(mel, f0s)
        sf.write(OUT / f"02_shift_{shift:+d}c.wav", out, 44100)
        o16 = librosa.resample(out, orig_sr=44100, target_sr=16000)
        of0, _, ot = rm.track(o16, threshold=0.6)
        ref = np.interp(ot, rm_t, rm_f0, left=0, right=0)
        ok = (of0 > 0) & (ref > 0)
        achieved = np.median(cents(of0[ok], ref[ok]))
        print(f"Shift {shift:+5d} c -> measured {achieved:+7.1f} c (error {achieved-shift:+.1f} c)")

    # --- simulated repair: move one region only, splice back ---
    a, b = int(1.0 * 44100), int(1.6 * 44100)
    print(f"Outputs written to {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
