"""Pitch tracking on a 10 ms grid: RMVPE (main) + SwiftF0 (second opinion)."""
from dataclasses import dataclass

import librosa
import numpy as np

from vocalfix import core


@dataclass
class PitchTrack:
    times: np.ndarray      # s, 10 ms grid
    f0: np.ndarray         # Hz, RMVPE, 0 = unvoiced
    conf: np.ndarray       # RMVPE salience peak
    f0_swift: np.ndarray   # Hz on the same grid, 0 = unvoiced
    uncertain: np.ndarray  # bool: trackers disagree (octave error, creak, breath)

    @property
    def cents(self):
        return core.hz_to_cents(self.f0)


def track(audio, sr, cfg=None):
    cfg = cfg or core.load_config()
    pc = cfg["pitch"]
    y16 = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=16000)
    f0, conf, times = core.rmvpe().track(y16, threshold=pc["rmvpe_threshold"])
    sw = core.swift().detect(y16, 16000)
    sw_f0 = np.where(sw.confidence >= pc["swift_confidence"], sw.pitch_hz, 0.0)
    sw_grid = np.interp(times, sw.timestamps, sw_f0, left=0, right=0)
    # interpolation across a voiced/unvoiced edge gives junk values; zero frames whose neighbours are unvoiced
    near = np.interp(times, sw.timestamps, (sw_f0 > 0).astype(float), left=0, right=0)
    sw_grid[near < 0.99] = 0
    both = (f0 > 0) & (sw_grid > 0)
    diff = np.zeros_like(f0)
    diff[both] = np.abs(1200 * np.log2(f0[both] / sw_grid[both]))
    uncertain = both & (diff > pc["disagree_cents"])
    return PitchTrack(times=times, f0=f0, conf=conf, f0_swift=sw_grid, uncertain=uncertain)
