"""Align supplied lyrics to each recording with Whisper cross-attention."""
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain
import math
import re
from threading import Lock
import unicodedata

import librosa
import numpy as np
from text_unidecode import unidecode

from vocalfix import core
from vocalfix.analysis.lyric_timing import refine_word_boundaries, suggest_word_timing

CHECKPOINT = "whisper_lyrics/small.pt"
MIN_CONFIDENCE = 0.45
MAX_LYRIC_WORDS = 1500
_INFERENCE_LOCK = Lock()
_WORD = re.compile(r"[^\W_](?:[^\W_]|[\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963]|['’](?=[^\W_]))*")
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")
_INHERENT_A = re.compile(r"([\u0915-\u0939]\u093c?)(?!\u093c)(?![\u093a-\u094d\u094e\u094f\u0955-\u0957\u0962\u0963])")


@dataclass(frozen=True)
class RecognizedWord:
    text: str
    start: float
    end: float
    confidence: float

    def timing(self, status):
        return {"heard": self.text, "start": round(self.start, 3), "end": round(self.end, 3),
                "confidence": round(self.confidence, 3), "status": status}


def tokenize(text):
    normalized = unicodedata.normalize("NFC", text).replace("\u200c", "").replace("\u200d", "")
    return _WORD.findall(normalized)


def _key(word):
    return word.casefold().replace("'", "").replace("’", "")


def _latin(word):
    return re.sub(r"([aeiou])\1+", r"\1", _key(word))


def _hindi_pattern(word):
    # Transliteration tables omit inherent vowels. In Roman Hindi those schwas
    # may be written or dropped, e.g. namaste/nmste. Keep written matras required.
    word = _INHERENT_A.sub(r"\1~", word)
    for devanagari, latin in (("ज़", "z"), ("फ़", "f"), ("छ", "chh"), ("च", "ch")):
        word = word.replace(devanagari, latin)
    transliterated = _latin(unidecode(word))
    return re.compile("a?".join(re.escape(part) for part in transliterated.split("~")))


def _match_scores(lyrics, recognized, language):
    scores = {}
    keys = [_key(w.text) for w in recognized]
    unique = set(keys)
    hindi = {word: _hindi_pattern(word) for word in unique if _DEVANAGARI.search(word)} if language != "en" else {}
    for key in set(map(_key, lyrics)):
        aliases = set()
        if language != "en":
            if _DEVANAGARI.search(key):
                pattern = _hindi_pattern(key)
                aliases = {word for word in unique if word.isascii() and pattern.fullmatch(_latin(word))}
            elif key.isascii():
                roman = _latin(key)
                aliases = {word for word, pattern in hindi.items() if pattern.fullmatch(roman)}
        scores[key] = np.array([2 if word == key else int(word in aliases) for word in keys], dtype=np.int8)
    return np.array([scores[_key(word)] for word in lyrics])


def _prefix_scores(scores):
    """Best score for each pair of prefixes, with free skips on either side."""
    n, m = scores.shape
    best = np.zeros((n + 1, m + 1), dtype=np.int32)
    for i, row in enumerate(scores):
        previous = best[i]
        diagonal = np.where(row, previous[:-1] + row, 0)
        np.maximum.accumulate(np.maximum(previous[1:], diagonal), out=best[i + 1, 1:])
    return best


def align_words(lyrics, recognized, language):
    """Return a time only where all optimal ordered matches agree on the occurrence."""
    scores = _match_scores(lyrics, recognized, language)
    prefix = _prefix_scores(scores)
    suffix = _prefix_scores(scores[::-1, ::-1])[::-1, ::-1]
    optimum = prefix[-1, -1]
    used = np.zeros(len(recognized), dtype=bool)
    matches = []
    for i, row in enumerate(scores):
        candidates = np.flatnonzero((row > 0) & (prefix[i, :-1] + row + suffix[i + 1, 1:] == optimum))
        used[candidates] = True
        if not len(candidates):
            matches.append({"status": "unmatched"})
        elif len(candidates) > 1 or np.any(prefix[i] + suffix[i + 1] == optimum):
            matches.append({"status": "ambiguous"})
        else:
            j = candidates[0]
            word = recognized[j]
            matches.append(word.timing("matched" if word.confidence >= MIN_CONFIDENCE else "low_confidence"))
    return matches, [word.timing("unmatched") for word, matched in zip(recognized, used) if not matched]


@lru_cache(maxsize=1)
def _model():
    import whisper

    path = core.MODELS / CHECKPOINT
    # The named checkpoint uses Whisper's selected word-alignment attention heads.
    return whisper.load_model(path.stem, device="cpu", download_root=str(path.parent))


def recognize(audio, sr, language):
    """Use Whisper word timestamps without prompting it to repeat the pasted lyrics."""
    import whisper

    if not (core.MODELS / CHECKPOINT).is_file():
        raise FileNotFoundError(CHECKPOINT)
    duration = len(audio) / sr
    if not duration or not np.any(audio):
        return []
    samples = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=whisper.audio.SAMPLE_RATE)
    with _INFERENCE_LOCK:
        result = _model().transcribe(samples, language=None if language == "auto" else language,
                                     task="transcribe", word_timestamps=True, fp16=False,
                                     condition_on_previous_text=False, verbose=None)
    words = []
    for raw in chain.from_iterable(segment.get("words", []) for segment in result["segments"]):
        tokens = tokenize(raw["word"])
        start, end, probability = raw["start"], raw["end"], raw["probability"]
        if len(tokens) != 1 or not all(map(math.isfinite, (start, end, probability))):
            continue
        start, end = max(0, start), min(duration, end)
        if round(end, 3) > round(start, 3):
            words.append(RecognizedWord(tokens[0], start, end, min(1, max(0, probability))))
    return words


def _force_window(words, samples, language):
    """Teacher-force the lyrics and align their tokens to the audio frames."""
    from whisper.audio import HOP_LENGTH, N_SAMPLES, SAMPLE_RATE, log_mel_spectrogram, pad_or_trim
    from whisper.timing import find_alignment
    from whisper.tokenizer import get_tokenizer

    if len(samples) > N_SAMPLES or len(samples) < HOP_LENGTH * 4 or not np.any(samples):
        return [{"status": "unmatched"} for _ in words]
    with _INFERENCE_LOCK:
        model = _model()
        tokenizer = get_tokenizer(model.is_multilingual, num_languages=model.num_languages,
                                  language=language, task="transcribe")
        tokens = tokenizer.encode(" " + " ".join(words))
        if len(tokens) + len(tokenizer.sot_sequence) + 2 > model.dims.n_text_ctx:
            return None
        mel = log_mel_spectrogram(pad_or_trim(samples), n_mels=model.dims.n_mels)
        alignment = find_alignment(model, tokenizer, tokens, mel, len(samples) // HOP_LENGTH)

    # Whisper can split punctuation and contractions differently from our lyric
    # tokenizer. Map its token groups back to the supplied word positions.
    groups = [tokenizer.encode(" " + word) for word in words]
    if list(chain.from_iterable(groups)) != tokens:
        return None
    word_ends = np.cumsum([len(group) for group in groups])
    token_ends = np.cumsum([len(word.tokens) for word in alignment])
    if not len(token_ends) or token_ends[-1] != len(tokens):
        return None
    timings = []
    word_start = 0
    for text, word_end in zip(words, word_ends):
        first = int(np.searchsorted(token_ends, word_start, side="right"))
        last = int(np.searchsorted(token_ends, word_end))
        start, end = alignment[first].start, min(alignment[last].end, len(samples) / SAMPLE_RATE)
        confidence = float(np.average(
            [word.probability for word in alignment[first:last + 1]],
            weights=[len(word.tokens) for word in alignment[first:last + 1]],
        ))
        if not all(map(math.isfinite, (start, end, confidence))) or end <= start:
            timings.append({"status": "unmatched"})
        else:
            status = "matched" if confidence >= MIN_CONFIDENCE and end - start >= 0.06 else "low_confidence"
            timing = RecognizedWord(text, start, end, confidence).timing(status)
            timing["forced"] = True
            timings.append(timing)
        word_start = word_end
    refine_word_boundaries(timings, samples, SAMPLE_RATE, language)
    return timings


def _align_recording(words, audio, sr, language):
    from whisper.audio import N_SAMPLES, SAMPLE_RATE

    samples = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=SAMPLE_RATE)
    if language == "auto":
        language = "hi" if any(_DEVANAGARI.search(word) for word in words) else "en"
    if len(samples) <= N_SAMPLES and (language != "hi" or all(_DEVANAGARI.search(w) for w in words)):
        result = _force_window(words, samples, language)
        if result is not None:
            return result, []

    # For full songs, use recognized words to place the cuts between Whisper's
    # 30-second windows. For Roman Hindi they also supply decoded spellings.
    matches, extras = align_words(words, recognize(audio, sr, language), language)
    spellings = [match.get("heard", word) if language == "hi" and word.isascii() else word
                 for word, match in zip(words, matches)]
    boundaries = [(0, 0)]
    for i, match in enumerate(matches[1:], start=1):
        if match["status"] != "matched":
            continue
        current = round(match["start"] * SAMPLE_RATE)
        if len(samples) - boundaries[-1][1] > N_SAMPLES and current - boundaries[-1][1] >= 20 * SAMPLE_RATE:
            boundaries.append((i, current))
    boundaries.append((len(words), len(samples)))

    for (first, start), (last, end) in zip(boundaries, boundaries[1:]):
        if end - start > N_SAMPLES:
            continue
        forced = _force_window(spellings[first:last], samples[start:end], language)
        if forced is None:
            continue
        for i, timing in enumerate(forced, start=first):
            if "start" not in timing:
                continue
            for field in ("start", "end"):
                timing[field] = round(timing[field] + start / SAMPLE_RATE, 3)
            matches[i] = timing
    return matches, extras


def align(lyrics, take, reference, sr, language):
    take_words, take_extras = _align_recording(lyrics, take, sr, language)
    result = {"words": [{"word": word, "take": timing} for word, timing in zip(lyrics, take_words)],
              "extra_take": take_extras}
    if reference is not None:
        ref_words, ref_extras = _align_recording(lyrics, reference, sr, language)
        for row, timing in zip(result["words"], ref_words):
            row["reference"] = timing
        result["extra_reference"] = ref_extras
        result["suggestions"] = suggest_word_timing(result["words"], len(take) / sr)
    return result
