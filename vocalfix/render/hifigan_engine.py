"""Engine B (default): PC-NSF-HiFiGAN. Keeps the take's own spectrum (tone, mic, room, vowels),
re-renders it with a new pitch line, and splices only the repaired regions back in.

    out = repair(audio_44k, track, f0_new, regions, cfg)   # untouched outside regions (bit-identical)
"""
import numpy as np

from vocalfix import core
from vocalfix.render.splice import SR, _voiced_mask_samples as _voiced_mask_samples, repair as splice_repairs


def _f0_on_vocoder_grid(times, f0, n_frames, hop):
    vt = (np.arange(n_frames) + 0.5) * hop / SR
    v = f0 > 0
    if v.sum() < 2:
        return np.full(n_frames, 100.0)
    return 2 ** np.interp(vt, times[v], np.log2(f0[v]))   # vocoder needs f0 through unvoiced gaps too


def render_window(audio, times, f0_new, a, b):
    """Vocode audio[a:b] (samples) with the new pitch. Returns len b-a."""
    voc = core.hifigan()
    seg = audio[a:b]
    mel = voc.mel(seg)
    t_local = times - a / SR
    f0v = _f0_on_vocoder_grid(t_local, f0_new, mel.shape[0], voc.hop)
    y = voc.synth(mel, f0v)
    if len(y) < len(seg):
        y = np.pad(y, (0, len(seg) - len(y)))
    return y[: len(seg)]


def repair(audio, track, f0_new, regions, cfg):
    return splice_repairs(audio, track, f0_new, [(a, b, render_window) for a, b in sorted(regions)], cfg)
