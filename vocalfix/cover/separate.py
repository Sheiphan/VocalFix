"""Optional local HTDemucs reference-vocal separation on Apple Silicon."""

from functools import lru_cache
from pathlib import Path
import threading

import librosa
import numpy as np
import soundfile as sf

_LOCK = threading.Lock()


def _position_code(d_model, height, width, max_period=10000.0):
    """Where each frequency and moment is, in the layout the model was trained with: sine and cosine take turns.
    mlx-audiogen 0.2.0 puts all sines before all cosines, which turns its output into noise."""
    import mlx.core as mx
    half = d_model // 2
    rate = np.exp(np.arange(0, half, 2) * -(np.log(max_period) / half))
    code = np.zeros((d_model, height, width), np.float32)
    across, up = np.arange(width)[None, :] * rate[:, None], np.arange(height)[None, :] * rate[:, None]
    code[0:half:2], code[1:half:2] = np.sin(across)[:, None, :], np.cos(across)[:, None, :]
    code[half::2], code[half + 1::2] = np.sin(up)[:, :, None], np.cos(up)[:, :, None]
    return mx.array(code)[None]


@lru_cache(maxsize=1)
def _pipeline():
    try:
        from huggingface_hub import snapshot_download
        from mlx_audiogen.models.demucs import transformer
        from mlx_audiogen.models.demucs.pipeline import DemucsPipeline
    except ImportError as exc:
        raise RuntimeError(
            "Song separation needs Apple Silicon and the optional separator. "
            "Run: uv sync --locked --extra separation"
        ) from exc
    transformer.create_2d_sin_embedding = _position_code
    path = snapshot_download(
        repo_id="jasonvassallo/demucs-htdemucs-mlx",
        revision="04f6ec458deb74e00180da5fa6856840edd648ec",
        allow_patterns=["config.json", "model.safetensors"],
    )
    return DemucsPipeline.from_pretrained(path)


def extract_vocals(source, destination):
    """Write a separated stereo vocal without changing the input recording."""
    audio, sr = librosa.load(Path(source), sr=44100, mono=False)
    if not audio.size:
        raise ValueError("The reference song is empty.")
    with _LOCK:
        vocals = _pipeline().separate(np.asarray(audio, dtype=np.float32), sample_rate=sr)["vocals"]
    sf.write(destination, np.asarray(vocals).T, sr, subtype="PCM_24")
