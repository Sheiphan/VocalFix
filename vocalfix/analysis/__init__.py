"""analyze(): one call that runs pitch, notes, key and flags on a take."""
from dataclasses import dataclass, field

import numpy as np

from vocalfix import core
from vocalfix.analysis import flags as flagmod
from vocalfix.analysis import key as keymod
from vocalfix.analysis import notes as notemod
from vocalfix.analysis import pitch as pitchmod


@dataclass
class Analysis:
    sr: int
    duration: float
    track: object
    notes: list
    key: dict
    flags: list
    track_tuned: object = None
    extra: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "duration": self.duration,
            "key": self.key,
            "notes": [n.to_dict() for n in self.notes],
            "flags": [f.to_dict() for f in self.flags],
            "pitch": {"times": self.track.times.round(3).tolist(),
                      "f0": self.track.f0.round(2).tolist()},
        }


def analyze(audio, sr, tuned=None, cfg=None, language="en"):
    """audio: my take. tuned: optional Auto-Tune/Melodyne version of the same take (same timing)."""
    cfg = cfg or core.load_config()
    track = pitchmod.track(audio, sr, cfg)
    notes = notemod.extract(audio, sr, track, cfg, language)
    key_info = keymod.detect(notes, cfg["key"]["mode"])
    flags = flagmod.flag_take(notes, track, key_info, cfg)
    track_tuned = None
    if tuned is not None:
        track_tuned = pitchmod.track(tuned, sr, cfg)
        flags += flagmod.flag_tuned_pair(notes, track, track_tuned, cfg)
    return Analysis(sr=sr, duration=len(audio) / sr, track=track, notes=notes, key=key_info,
                    flags=flagmod.number(flags), track_tuned=track_tuned)
