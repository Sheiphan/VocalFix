"""Render with context and splice each selected region into the take."""

import numpy as np

SR = 44100


def _voiced_mask_samples(times, f0, n, smooth_ms=20):
    m = np.interp(np.arange(n) / SR, times, (f0 > 0).astype(float))
    k = max(1, int(smooth_ms / 1000 * SR))
    return np.convolve(m, np.ones(k) / k, mode="same")


def repair(audio, track, f0_new, regions, cfg):
    """Apply sorted (start, end, renderer) regions with a shared voiced splice."""
    rc = cfg["repair"]
    out = audio.copy()
    n = len(audio)
    ctx = int(rc["context_s"] * SR)
    xf = max(1, int(rc["crossfade_ms"] / 1000 * SR))
    vmask = _voiced_mask_samples(track.times, track.f0, n) if rc["keep_unvoiced"] else np.ones(n)
    report = []
    for rs, re_, render_window in regions:
        r0, r1 = max(0, int(rs * SR)), min(n, int(re_ * SR))
        a, b = max(0, r0 - ctx), min(n, r1 + ctx)
        y = render_window(audio, track.times, f0_new, a, b)
        orig = audio[a:b]
        # weight: 1 inside the region, linear crossfades at the edges (signals are highly correlated,
        # so equal-gain avoids a level bump), and 0 on unvoiced frames (consonants, breaths stay original)
        w = np.zeros(b - a)
        i0, i1 = r0 - a, r1 - a
        w[i0:i1] = 1.0
        L = min(xf, (i1 - i0) // 2)
        if L > 1:
            w[i0:i0 + L] = np.linspace(0, 1, L)
            w[i1 - L:i1] = np.linspace(1, 0, L)
        w *= vmask[a:b]
        # loudness match on the voiced part of the region
        sel = w > 0.5
        if sel.sum() > 100:
            g = np.sqrt(np.mean(orig[sel] ** 2) / max(np.mean(y[sel] ** 2), 1e-12))
            y = y * float(np.clip(g, 0.5, 2.0))
        else:
            g = 1.0
        out[a:b] = out[a:b] * (1 - w) + y * w      # onto what is there: the context may reach into the region before
        report.append({"start": rs, "end": re_, "gain_db": float(20 * np.log10(g))})
    return out, report
