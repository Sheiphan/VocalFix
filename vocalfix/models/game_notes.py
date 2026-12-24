"""GAME note extractor (openvpi/GAME, ONNX export), following the repo's ONNX.md workflow.

    game = GameNotes("models/game/GAME-1.0.3-small-onnx")
    notes = game.extract(audio_44k)   # list of (start_s, end_s, midi_float) for voiced notes
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime as ort


PIECE_S = (8.0, 16.0)               # a long recording is read in pieces about this long
WHOLE_S = 30.0                      # up to this, in one go


def cut_points(audio, sr, shortest=PIECE_S[0], longest=PIECE_S[1], whole=WHOLE_S):
    """Sample positions that split a long recording, each at the quietest moment around. The model compares every
    moment with every other, so a whole song at once would take minutes and more memory than most computers have."""
    n, at, out = len(audio), 0, []
    if n <= whole * sr:
        return out
    hop = max(1, int(0.02 * sr))
    power = np.add.reduceat(np.asarray(audio, dtype=np.float64) ** 2, np.arange(0, n, hop))
    power = np.convolve(power, np.ones(11), mode="same")            # quiet for about 0.2 s, not just between two waves
    while n - at > longest * sr:
        a, b = int((at + shortest * sr) / hop), int((at + longest * sr) / hop)
        b = max(a + 1, min(b, int((n - 0.25 * shortest * sr) / hop)))
        near = power[a:b]
        quiet = np.flatnonzero(near <= near.min() * 1.01 + 1e-12)
        at = (a + int(quiet[len(quiet) // 2])) * hop                # the middle of a silence
        out.append(at)
    return out


class GameNotes:
    def __init__(self, model_dir, providers=("CPUExecutionProvider",)):
        model_dir = Path(model_dir)
        self.cfg = json.loads((model_dir / "config.json").read_text())
        self.sr = self.cfg["samplerate"]
        opts = ort.SessionOptions()
        opts.log_severity_level = 3

        # The segmenter runs 56 small calls per take; they scale better across independent runs
        # (threads below) than across ORT's intra-op threads.
        seg_opts = ort.SessionOptions()
        seg_opts.log_severity_level = 3
        seg_opts.intra_op_num_threads = 2

        def load(name):
            return ort.InferenceSession(str(model_dir / name), seg_opts if name == "segmenter.onnx" else opts,
                                        providers=list(providers))

        self.encoder = load("encoder.onnx")
        self.segmenter = load("segmenter.onnx")
        self.estimator = load("estimator.onnx")
        self.dur2bd = load("dur2bd.onnx")
        self.bd2dur = load("bd2dur.onnx")

    def _sample_boundaries(self, x_seg, known, lang, mask_t, seg_threshold, seg_radius_frames, t0, nsteps):
        boundaries = known
        step = (1 - t0) / nsteps
        for i in range(nsteps):
            t = np.array([t0 + i * step], dtype=np.float32)
            boundaries = self.segmenter.run(None, {
                "x_seg": x_seg, "language": lang, "known_boundaries": known,
                "prev_boundaries": boundaries, "t": t, "maskT": mask_t,
                "threshold": np.array(seg_threshold, dtype=np.float32),
                "radius": np.array(seg_radius_frames, dtype=np.int64),
            })[0]
        return boundaries

    @staticmethod
    def _vote(samples, tol=2):
        """Majority vote over sampled boundary sets (D3PM sampling is random): a boundary survives if
        more than half the runs put one within +-tol frames; it lands on the most common frame."""
        stack = np.stack([s[0] for s in samples]).astype(np.int32)   # [runs, T]
        k, T = stack.shape
        hits = np.zeros(T)
        for s in stack:
            dil = np.convolve(s, np.ones(2 * tol + 1), mode="same") > 0
            hits += dil
        exact = stack.sum(0)
        out = np.zeros(T, bool)
        i = 0
        while i < T:
            if hits[i] > k / 2:
                j = i
                while j < T and hits[j] > k / 2:
                    j += 1
                seg = exact[i:j]
                out[i + int(np.argmax(seg))] = True
                i = j
            else:
                i += 1
        return out[None]

    def extract(self, audio, language="en", seg_threshold=0.2, seg_radius_frames=2,
                est_threshold=0.2, t0=0.0, nsteps=8, runs=7):
        cuts = cut_points(audio, self.sr)
        if cuts:
            notes, how = [], (language, seg_threshold, seg_radius_frames, est_threshold, t0, nsteps, runs)
            for a, b in zip([0, *cuts], [*cuts, len(audio)]):
                piece = [(s + a / self.sr, e + a / self.sr, m) for s, e, m in self.extract(audio[a:b], *how)]
                if notes and piece and piece[0][0] - notes[-1][1] < 0.02 and abs(piece[0][2] - notes[-1][2]) < 0.5:
                    s, _, m = notes.pop()                           # a held note that was cut in two
                    piece[0] = (s, piece[0][1], m)
                notes += piece
            return notes
        wav = np.asarray(audio, dtype=np.float32)[None]
        duration = np.array([wav.shape[1] / self.sr], dtype=np.float32)
        x_seg, x_est, mask_t = self.encoder.run(None, {"waveform": wav, "duration": duration})
        known = self.dur2bd.run(None, {"durations": duration[None], "maskT": mask_t})[0]
        lang = np.array([self.cfg.get("languages", {}).get(language, 0)], dtype=np.int64)
        runs = max(1, runs)

        def sample(_):
            return self._sample_boundaries(x_seg, known, lang, mask_t, seg_threshold, seg_radius_frames, t0, nsteps)

        if runs == 1:
            samples = [sample(0)]
        else:
            with ThreadPoolExecutor(min(runs, 8)) as pool:   # ORT sessions release the GIL and are thread-safe
                samples = list(pool.map(sample, range(runs)))
        boundaries = samples[0] if runs <= 1 else (self._vote(samples) | known.astype(bool))
        durations, mask_n = self.bd2dur.run(None, {"boundaries": boundaries, "maskT": mask_t})
        presence, scores = self.estimator.run(None, {
            "x_est": x_est, "boundaries": boundaries, "maskT": mask_t, "maskN": mask_n,
            "threshold": np.array(est_threshold, dtype=np.float32),
        })
        notes, t = [], 0.0
        for d, p, s, m in zip(durations[0], presence[0], scores[0], mask_n[0]):
            if not m:
                continue
            if p:
                notes.append((t, t + float(d), float(s)))
            t += float(d)
        return notes
