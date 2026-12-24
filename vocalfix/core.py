"""Shared basics: config, audio loading, pitch units, model cache."""
import os
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
import yaml

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.environ.get("VOCALFIX_MODELS_DIR", ROOT / "models")).expanduser()
DATA_DIR = Path(os.environ.get("VOCALFIX_DATA_DIR", ROOT / "outputs")).expanduser()
CACHE_DIR = Path(os.environ.get("VOCALFIX_CACHE_DIR", DATA_DIR / "cache")).expanduser()
FRAME_S = 0.01  # analysis grid: 10 ms (RMVPE hop)


@lru_cache(maxsize=1)
def _default_config():
    return yaml.safe_load((ROOT / "config/defaults.yaml").read_text())


def load_config(path=None):
    cfg = deepcopy(_default_config())   # callers mutate the result, so each gets its own copy
    if path:
        user = yaml.safe_load(Path(path).read_text()) or {}
        for k, v in user.items():
            cfg.setdefault(k, {}).update(v)
    return cfg


def load_audio(path, sr=44100):
    y, file_sr = sf.read(str(path), always_2d=True)
    y = y.mean(axis=1).astype(np.float32)
    if file_sr != sr:
        y = librosa.resample(y, orig_sr=file_sr, target_sr=sr)
    return y.astype(np.float32)


def load_stereo(path, sr=44100):
    """Both channels as (samples, 2), or None when the file is mono or its channels are the same."""
    y, file_sr = sf.read(str(path), always_2d=True, dtype="float32")
    if y.shape[1] != 2 or np.abs(y[:, 0] - y[:, 1]).max(initial=0) < 1e-4:
        return None
    if file_sr != sr:
        y = librosa.resample(y, orig_sr=file_sr, target_sr=sr, axis=0)
    return y.astype(np.float32)


def mono(audio):
    return audio if audio.ndim == 1 else audio.mean(axis=1)


def across(gain, audio):
    """A gain per sample, shaped to multiply audio with one or two channels."""
    return gain if audio.ndim == 1 else gain[:, None]


def hz_to_cents(f0):
    """MIDI cents (A4 = 6900). Unvoiced (<=0) -> nan."""
    f0 = np.asarray(f0, dtype=np.float64)
    out = np.full(f0.shape, np.nan)
    v = f0 > 0
    out[v] = 1200 * np.log2(f0[v] / 440.0) + 6900
    return out


def cents_to_hz(c):
    c = np.asarray(c, dtype=np.float64)
    out = np.zeros(c.shape)
    v = np.isfinite(c)
    out[v] = 440.0 * 2 ** ((c[v] - 6900) / 1200)
    return out


@lru_cache(maxsize=1)
def torch_device():
    """Apple GPU (MPS) when available, else CPU. Override with VOCALFIX_DEVICE=cpu|mps|cuda."""
    forced = os.environ.get("VOCALFIX_DEVICE")
    if forced:
        return forced
    import torch
    return "mps" if torch.backends.mps.is_available() else "cpu"


@lru_cache(maxsize=1)
def rmvpe():
    from vocalfix.models.rmvpe import RMVPE
    return RMVPE(MODELS / "rmvpe/rmvpe.pt", device=torch_device())


@lru_cache(maxsize=1)
def swift():
    from swift_f0 import SwiftF0
    return SwiftF0()


@lru_cache(maxsize=1)
def game():
    from vocalfix.models.game_notes import GameNotes
    return GameNotes(MODELS / "game/GAME-1.0.3-small-onnx")


@lru_cache(maxsize=1)
def hifigan():
    from vocalfix.models.nsf_hifigan import NsfHifiGAN
    return NsfHifiGAN(MODELS / "pc_nsf_hifigan/pc_nsf_hifigan_44.1k_hop512_128bin_2025.02/model.ckpt",
                      device=torch_device())
