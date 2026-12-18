"""Phase 0 smoke test: SoulX-Singer SVC (ONNX) with custom pitch.

1. Vocos round trip (checks mel normalisation + vocoder)
2. Re-sing a phrase from its own pitch, using ANOTHER phrase of the same singer as the voice sample
3. Same, with the pitch raised +100 c in one region only (the core "repair" move)
Run: .venv/bin/python scripts/smoke_test_soulx.py [cpu|coreml]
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
from vocalfix import core  # noqa: E402
from vocalfix.models.rmvpe import RMVPE  # noqa: E402
from vocalfix.models.soulx_svc import SR, SoulXSVC  # noqa: E402

OUT = ROOT / "outputs" / "smoke"
OUT.mkdir(parents=True, exist_ok=True)


def load24(p):
    y, sr = sf.read(p)
    return librosa.resample(y.astype(np.float32), orig_sr=sr, target_sr=SR)


def f0_50hz(rm, y24):
    f0, _, t = rm.track(librosa.resample(y24, orig_sr=SR, target_sr=16000), threshold=0.6)
    n = int(np.ceil(len(y24) / 480))
    tt = np.arange(n) * 0.02
    idx = np.clip(np.round(tt / 0.01).astype(int), 0, len(f0) - 1)
    return f0[idx]


def lsd_db(svc, a, b):
    ma, mb = svc.mel(a), svc.mel(b)
    m = min(len(ma), len(mb))
    d = (ma[:m] - mb[:m]) * np.sqrt(8.14) * 20 / np.log(10)
    return float(np.median(np.sqrt(np.mean(d ** 2, axis=1))))


def measured_cents(rm, out24, ref_f0_50, region=None):
    o = f0_50hz(rm, out24)
    n = min(len(o), len(ref_f0_50))
    o, r = o[:n], ref_f0_50[:n]
    ok = (o > 0) & (r > 0)
    if region is not None:
        mask = np.zeros(n, bool)
        mask[int(region[0] / 0.02):int(region[1] / 0.02)] = True
        ok &= mask
    return float(np.median(1200 * np.log2(o[ok] / r[ok])))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "cpu"
    providers = ("CoreMLExecutionProvider", "CPUExecutionProvider") if mode == "coreml" else ("CPUExecutionProvider",)
    t = time.time()
    svc = SoulXSVC(core.MODELS, providers=providers)
    print(f"[{mode}] models loaded in {time.time()-t:.1f}s")
    rm = RMVPE(core.MODELS / "rmvpe/rmvpe.pt")

    target = load24(ROOT / "test_audio/gtsinger/tenor1/0003.wav")
    prompt = load24(ROOT / "test_audio/gtsinger/tenor1/0004.wav")
    dur = len(target) / SR

    # 1. vocoder round trip
    rt = svc.vocode(svc.mel(target))[: len(target)]
    sf.write(OUT / "10_soulx_vocos_roundtrip.wav", rt, SR)
    print(f"Vocos round trip log-mel distance: {lsd_db(svc, target, rt):.2f} dB")

    # 2. re-sing with own pitch, voice sample = another phrase
    tf0, pf0 = f0_50hz(rm, target), f0_50hz(rm, prompt)
    t = time.time()
    out = svc.convert(prompt, pf0, target, tf0, n_steps=16)
    el = time.time() - t
    sf.write(OUT / "11_soulx_resing_same_pitch.wav", out, SR)
    print(f"Re-sing {dur:.1f}s: {el:.1f}s total ({svc.timings['diffusion']:.1f}s diffusion) -> "
          f"{dur/el:.2f}x real time | log-mel distance to original {lsd_db(svc, target, out):.2f} dB | "
          f"pitch offset {measured_cents(rm, out, tf0):+.1f} c")

    # 3. region pitch edit: +100 c between 2.5 and 4.0 s only
    reg = (2.5, 4.0)
    f0_edit = tf0.copy()
    sl = slice(int(reg[0] / 0.02), int(reg[1] / 0.02))
    f0_edit[sl] = np.where(f0_edit[sl] > 0, f0_edit[sl] * 2 ** (100 / 1200), 0)
    out2 = svc.convert(prompt, pf0, target, f0_edit, n_steps=16)
    sf.write(OUT / "12_soulx_region_plus100c.wav", out2, SR)
    inside = measured_cents(rm, out2, tf0, reg)
    outside = measured_cents(rm, out2, tf0, (0.3, 2.3))
    print(f"Region edit +100 c (2.5-4.0 s): measured inside {inside:+.1f} c, outside {outside:+.1f} c")
    sf.write(OUT / "10_original_24k.wav", target, SR)


if __name__ == "__main__":
    main()
