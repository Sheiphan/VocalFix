"""Pitch-synchronous waveform renderer using Praat's TD-PSOLA."""

import numpy as np
import parselmouth
from parselmouth.praat import call

from vocalfix.render.splice import SR


def render_window(audio, times, f0_new, a, b):
    segment = audio[a:b]
    duration = len(segment) / SR
    local_times = times - a / SR
    voiced = (local_times >= 0) & (local_times < duration) & np.isfinite(f0_new) & (f0_new > 0)
    if duration < 0.04 or np.count_nonzero(voiced) < 2:
        return segment.copy()

    sound = parselmouth.Sound(segment, sampling_frequency=SR)
    manipulation = call(sound, "To Manipulation", 0.01, 75, 650)
    tier = call("Create PitchTier", "VocalFix target", 0, duration)
    for instant, hz in zip(local_times[voiced], f0_new[voiced]):
        call(tier, "Add point", float(instant), float(hz))
    call([manipulation, tier], "Replace pitch tier")
    rendered = call(manipulation, "Get resynthesis (overlap-add)").values[0]

    # Keep the exact source timeline even if Praat rounds the output by a sample.
    output = segment.copy()
    length = min(len(output), len(rendered))
    output[:length] = rendered[:length]
    return output
