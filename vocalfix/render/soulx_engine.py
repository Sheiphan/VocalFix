"""Render a region with SoulX using the source take as its voice prompt."""

from functools import lru_cache, partial
from threading import Lock

import librosa
import numpy as np

from vocalfix import core
from vocalfix.models.soulx_svc import HOP, SR as MODEL_SR, SoulXSVC
from vocalfix.render.splice import SR

MODEL_FILES = (
    "soulx/svc-frontend.onnx",
    "soulx/svc-dit.onnx",
    "soulx/vocos.onnx",
    "whisper_base/encoder_model.onnx",
)
PROMPT_SECONDS = 4
CHUNK_SAMPLES = 24 * SR  # the Whisper encoder accepts up to 30 seconds per call
OVERLAP_SAMPLES = SR // 5
INFERENCE_STEPS = 8
_inference_lock = Lock()


def available():
    return all((core.MODELS / name).is_file() for name in MODEL_FILES)


@lru_cache(maxsize=1)
def _load_model(model_dir):
    return SoulXSVC(model_dir, providers=("CPUExecutionProvider",))


def to_50hz(times, f0, count, *, start=0.0):
    """Interpolate voiced pitch while preserving gaps on the original timeline."""
    target_times = start + np.arange(count) * (HOP / MODEL_SR)
    voiced = (f0 > 0) & np.isfinite(f0)
    if not voiced.any():
        return np.zeros(count)

    upper = np.clip(np.searchsorted(times, target_times), 0, len(times) - 1)
    lower = np.maximum(upper - 1, 0)
    nearest = np.where(target_times - times[lower] <= times[upper] - target_times, lower, upper)
    values = 2 ** np.interp(target_times, times[voiced], np.log2(f0[voiced]))
    return np.where(voiced[nearest], values, 0.0)


def _at_model_rate(audio):
    converted = librosa.resample(audio, orig_sr=SR, target_sr=MODEL_SR).astype(np.float32)
    # SoulX reflects 720 samples at each edge when building its mel spectrogram.
    return np.pad(converted, (0, max(0, MODEL_SR // 25 - len(converted))))


def prepare(audio, track):
    """Choose one voiced excerpt from this singer's input take for a render request."""
    window = min(len(track.f0), int(PROMPT_SECONDS / core.FRAME_S))
    if not window or not np.any(track.f0 > 0):
        return _unchanged

    counts = np.convolve((track.f0 > 0).astype(float), np.ones(window), mode="valid")
    first = int(np.argmax(counts))
    start = max(0, min(round(track.times[first] * SR), len(audio) - 1))
    end = min(len(audio), start + PROMPT_SECONDS * SR)
    prompt = _at_model_rate(audio[start:end])
    frames = (len(prompt) + HOP - 1) // HOP
    prompt_f0 = to_50hz(track.times, track.f0, frames, start=start / SR)
    return partial(_render_window, prompt=prompt, prompt_f0=prompt_f0)


def _unchanged(audio, times, f0_new, a, b):
    return audio[a:b].copy()


def _convert_chunk(audio, times, f0_new, start, prompt, prompt_f0):
    target = _at_model_rate(audio)
    frames = (len(target) + HOP - 1) // HOP
    target_f0 = to_50hz(times, f0_new, frames, start=start / SR)
    if not np.any(target_f0 > 0):
        return audio.copy()

    with _inference_lock:
        model = _load_model(core.MODELS)
        rendered = model.convert(prompt, prompt_f0, target, target_f0, n_steps=INFERENCE_STEPS)
    rendered = librosa.resample(rendered, orig_sr=MODEL_SR, target_sr=SR)
    if not np.all(np.isfinite(rendered)):
        raise ValueError("SoulX produced invalid audio for this selection.")

    output = audio.copy()
    length = min(len(output), len(rendered))
    output[:length] = rendered[:length]
    return output


def _render_window(audio, times, f0_new, a, b, *, prompt, prompt_f0):
    output = audio[a:b].copy()
    start = a
    while start < b:
        end = min(start + CHUNK_SAMPLES, b)
        chunk = _convert_chunk(audio[start:end], times, f0_new, start, prompt, prompt_f0)
        local = start - a
        if start > a:
            fade = np.linspace(0, 1, OVERLAP_SAMPLES)
            chunk[:OVERLAP_SAMPLES] = output[local:local + OVERLAP_SAMPLES] * (1 - fade) + chunk[:OVERLAP_SAMPLES] * fade
        output[local:end - a] = chunk
        if end == b:
            break
        start = end - OVERLAP_SAMPLES
    return output
