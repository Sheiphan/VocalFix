"""Optional local HTDemucs reference-vocal separation on Apple Silicon."""

from functools import lru_cache
from pathlib import Path
import threading

import librosa
import numpy as np
import soundfile as sf

_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _pipeline():
    try:
        from huggingface_hub import snapshot_download
        from mlx_audiogen.models.demucs.pipeline import DemucsPipeline
    except ImportError as exc:
        raise RuntimeError(
            "Song separation needs Apple Silicon and the optional separator. "
            "Run: uv sync --locked --extra separation"
        ) from exc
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
