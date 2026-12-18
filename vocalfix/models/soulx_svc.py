"""SoulX-Singer SVC (zero-shot singing voice conversion) via ONNX, with a custom pitch line.

Follows soulxsinger/models/soulxsinger_svc.py (Apache-2.0):
  - prompt = a few seconds of the singer (their voice sample), target = audio whose words/timing to keep
  - content = Whisper-base encoder states (50 Hz), pitch = 20-cent bins (361), mel = 24 kHz hop 480, normalised
  - flow matching: Euler steps, classifier-free guidance 3 rescaled 0.75, prompt mel as prefix
  - Vocos vocoder -> complex spectrum -> ISTFT ("same" padding)

    svc = SoulXSVC(ROOT / "models")
    audio_24k = svc.convert(prompt_24k, prompt_f0_50hz, target_24k, target_f0_50hz)
"""
import time
from pathlib import Path

import librosa
import numpy as np
import onnxruntime as ort
import torch
import torch.nn.functional as F

SR = 24000
HOP = 480  # 50 Hz frames
N_FFT = 1920
MEL_MEAN, MEL_VAR = -4.92, 8.14
F0_MIN, F0_BINS = 32.7031956625, 361


def f0_to_coarse(f0):
    f0 = np.asarray(f0, dtype=np.float64)
    uv = f0 <= 0
    cents = 1200 * np.log2(np.maximum(f0, F0_MIN) / F0_MIN)
    c = np.clip(np.rint(cents / 20 + 1).astype(np.int64), 1, F0_BINS - 1)
    c[uv] = 0
    return c


class SoulXSVC:
    def __init__(self, models_dir, providers=("CPUExecutionProvider",)):
        d = Path(models_dir)
        so = ort.SessionOptions()
        so.log_severity_level = 3
        p = list(providers)
        self.frontend = ort.InferenceSession(str(d / "soulx/svc-frontend.onnx"), so, providers=p)
        self.dit = ort.InferenceSession(str(d / "soulx/svc-dit.onnx"), so, providers=p)
        self.vocos = ort.InferenceSession(str(d / "soulx/vocos.onnx"), so, providers=p)
        self.whisper = ort.InferenceSession(str(d / "whisper_base/encoder_model.onnx"), so, providers=p)
        self.mel_basis = torch.from_numpy(
            librosa.filters.mel(sr=SR, n_fft=N_FFT, n_mels=128, fmin=0, fmax=12000)).float()
        self.whisper_basis = librosa.filters.mel(sr=16000, n_fft=400, n_mels=80, fmin=0, fmax=8000,
                                                 htk=False, norm="slaney").astype(np.float32)
        self.timings = {}

    # ---------- features ----------
    def mel(self, audio_24k):
        """Normalised log-mel [frames, 128] (MelSpectrogramEncoder)."""
        y = torch.from_numpy(np.asarray(audio_24k, dtype=np.float32))[None, None]
        pad = (N_FFT - HOP) // 2
        y = F.pad(y, (pad, pad), mode="reflect")[:, 0]
        spec = torch.stft(y, N_FFT, hop_length=HOP, win_length=N_FFT, window=torch.hann_window(N_FFT),
                          center=False, return_complex=True)
        mag = torch.sqrt(spec.real ** 2 + spec.imag ** 2 + 1e-9)
        m = torch.log(torch.clamp(torch.matmul(self.mel_basis, mag), min=1e-5))[0].T.numpy()
        return (m - MEL_MEAN) / np.sqrt(MEL_VAR)

    def content(self, audio_24k):
        """Whisper-base encoder states at 50 Hz [frames, 512] (WhisperFeatureExtractor + encoder)."""
        y = librosa.resample(np.asarray(audio_24k, dtype=np.float32), orig_sr=SR, target_sr=16000)
        stft = librosa.stft(y, n_fft=400, hop_length=160, window="hann", center=True, pad_mode="reflect")
        power = np.abs(stft[:, :-1]) ** 2
        log_spec = np.log10(np.maximum(self.whisper_basis @ power, 1e-10))
        log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
        feats = ((log_spec + 4.0) / 4.0).astype(np.float32)
        n = feats.shape[1]
        if n > 3000:
            raise ValueError("SoulX content encoder handles at most 30 s per call")
        feats = np.pad(feats, ((0, 0), (0, 3000 - n)))
        out = self.whisper.run(None, {"input_features": feats[None]})[0][0]
        return out[: (n + 1) // 2]

    @staticmethod
    def _fit(x, n):
        if len(x) >= n:
            return x[:n]
        return np.pad(x, ((0, n - len(x)),) + ((0, 0),) * (x.ndim - 1))

    # ---------- synthesis ----------
    def vocode(self, mel_norm):
        real, imag = self.vocos.run(None, {"mel": mel_norm.T[None].astype(np.float32)})
        spec = torch.complex(torch.from_numpy(real), torch.from_numpy(imag))
        n_frames = spec.shape[-1]
        win = torch.hann_window(N_FFT)
        ifft = torch.fft.irfft(spec, N_FFT, dim=1, norm="backward") * win[None, :, None]
        out_size = (n_frames - 1) * HOP + N_FFT
        pad = (N_FFT - HOP) // 2
        y = F.fold(ifft, output_size=(1, out_size), kernel_size=(1, N_FFT), stride=(1, HOP))[:, 0, 0, pad:-pad]
        env = F.fold(win.square().expand(1, n_frames, -1).transpose(1, 2), output_size=(1, out_size),
                     kernel_size=(1, N_FFT), stride=(1, HOP)).squeeze()[pad:-pad]
        return (y / env)[0].numpy()

    def convert(self, prompt_24k, prompt_f0, target_24k, target_f0, n_steps=16, cfg=3.0, rescale=0.75, seed=0):
        """prompt_f0 / target_f0: Hz at 50 Hz frames (0 = unvoiced). Returns audio at 24 kHz, len(target)."""
        t0 = time.time()
        pt_mel = self.mel(prompt_24k)
        n_pt = pt_mel.shape[0]
        n_gt = int(np.ceil(len(target_24k) / HOP))
        pt_content = self._fit(self.content(prompt_24k), n_pt)
        gt_content = self._fit(self.content(target_24k), n_gt)
        f0 = np.concatenate([f0_to_coarse(self._fit(np.asarray(prompt_f0), n_pt)),
                             f0_to_coarse(self._fit(np.asarray(target_f0), n_gt))])
        content = np.concatenate([pt_content, gt_content])[None].astype(np.float32)
        cond = self.frontend.run(None, {"content": content, "f0": f0[None]})[0]
        t1 = time.time()
        rng = np.random.default_rng(seed)
        xt = rng.standard_normal((1, n_gt, 128)).astype(np.float32)
        uncond = np.zeros((1, n_gt, cond.shape[-1]), dtype=np.float32)
        h = 1.0 / n_steps
        for i in range(n_steps):
            t = np.array([(i + 0.5) * h], dtype=np.float32)
            x_in = np.concatenate([pt_mel[None].astype(np.float32), xt], axis=1)
            flow = self.dit.run(None, {"x": x_in, "t": t, "cond": cond})[0][:, n_pt:]
            if cfg > 0:
                flow_u = self.dit.run(None, {"x": xt, "t": t, "cond": uncond})[0]
                std_pos = flow.std()
                flow_cfg = flow + cfg * (flow - flow_u)
                flow = rescale * (flow_cfg * std_pos / flow_cfg.std()) + (1 - rescale) * flow_cfg
            xt = xt + flow * h
        t2 = time.time()
        audio = self.vocode(xt[0])
        t3 = time.time()
        self.timings = {"features": t1 - t0, "diffusion": t2 - t1, "vocoder": t3 - t2}
        return self._fit(audio, len(target_24k))
