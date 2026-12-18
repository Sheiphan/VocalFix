"""Phase 0 smoke test: GAME note extraction vs GTSinger annotations (all 12 test clips).

Run: .venv/bin/python scripts/smoke_test_notes.py
Metrics: onset F1 (50 ms tolerance), median |pitch error| of matched notes (cents).
"""
import json
import sys
import time
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vocalfix import core  # noqa: E402


def gt_notes(path):
    out = []
    for w in json.loads(Path(path).read_text()):
        for n, s, e in zip(w["note"], w["note_start"], w["note_end"]):
            if n and n > 0:
                out.append((s, e, float(n)))
    return out


def evaluate(pred, ref, tol=0.05):
    used, matched = set(), []
    for ps, pe, pm in pred:
        best = None
        for j, (rs, re_, rm) in enumerate(ref):
            if j in used or abs(ps - rs) > tol:
                continue
            if best is None or abs(ps - rs) < abs(ps - ref[best][0]):
                best = j
        if best is not None:
            used.add(best)
            matched.append((pm, ref[best][2]))
    p = len(matched) / max(len(pred), 1)
    r = len(matched) / max(len(ref), 1)
    f1 = 2 * p * r / max(p + r, 1e-9)
    perr = [abs(a - b) * 100 for a, b in matched]
    return f1, perr, len(pred), len(ref)


def main():
    clips = sorted((ROOT / "test_audio/gtsinger").glob("*/*.wav"))
    if not clips:
        raise SystemExit("Add local GTSinger WAVs and matching JSON annotations in test_audio/gtsinger/<singer>/")
    game = core.game()
    f1s, perrs, total_t, total_d = [], [], 0.0, 0.0
    for wav in clips:
        y, sr = sf.read(wav)
        y = librosa.resample(y, orig_sr=sr, target_sr=game.sr)
        t = time.time()
        pred = game.extract(y)
        total_t += time.time() - t
        total_d += len(y) / game.sr
        f1, perr, npred, nref = evaluate(pred, gt_notes(wav.with_suffix(".json")))
        f1s.append(f1)
        perrs += perr
        print(f"{wav.parent.name}/{wav.name}: notes pred {npred:2d} / ref {nref:2d}  onset F1 {f1:.2f}  "
              f"median pitch err {np.median(perr) if perr else float('nan'):.0f} c")
    print(f"\nMEAN onset F1 {np.mean(f1s):.2f} | median pitch error {np.median(perrs):.0f} c | "
          f"pitch within 50 c: {np.mean(np.array(perrs) < 50):.0%} | speed {total_d/total_t:.0f}x real time (CPU)")


if __name__ == "__main__":
    main()
