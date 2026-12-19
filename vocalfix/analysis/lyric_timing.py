"""Refine Whisper word boundaries using quiet gaps in the recording."""

import numpy as np
from scipy.ndimage import binary_closing, uniform_filter1d

FRAME_SECONDS = 0.01
QUIET_DB_BELOW_VOCAL = 27
MIN_QUIET_FRAMES = 17
EDGE_CONTEXT = 0.025
MAX_GAP_DISTANCE = 0.32
MIN_WORD_SPAN = 0.06
# Two Whisper alignment frames. Annotated English singing showed a systematic
# early bias in transitions between words that are sung without a pause.
ENGLISH_BOUNDARY_DELAY = 0.04


def _quiet_gaps(samples, sample_rate):
    hop = round(sample_rate * FRAME_SECONDS)
    frames = len(samples) // hop
    if frames < MIN_QUIET_FRAMES:
        return []
    chunks = samples[:frames * hop].reshape(frames, hop)
    energy = uniform_filter1d(np.mean(chunks**2, axis=1), size=3)
    db = 10 * np.log10(energy + 1e-12)
    quiet = db < np.percentile(db, 90) - QUIET_DB_BELOW_VOCAL
    # Close very short breaks in a quiet interval, such as mouth clicks.
    quiet = binary_closing(np.pad(quiet, 2, mode="edge"), structure=np.ones(5))[2:-2]
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    return [(start * FRAME_SECONDS, end * FRAME_SECONDS)
            for start, end in edges.reshape(-1, 2) if end - start >= MIN_QUIET_FRAMES]


def refine_word_boundaries(timings, samples, sample_rate, language):
    """Move adjacent word edges out of well-defined pauses on the same clock."""
    if not timings:
        return
    duration = len(samples) / sample_rate
    spans = np.array([(word.get("start", np.nan), word.get("end", np.nan)) for word in timings])
    model_edges = (spans[:-1, 1] + spans[1:, 0]) / 2
    anchored = np.zeros(spans.shape, dtype=bool)
    anchored[0, 0] = anchored[-1, 1] = True

    for left, right in _quiet_gaps(samples, sample_rate):
        if left <= 2 * FRAME_SECONDS:
            if right + MIN_WORD_SPAN <= spans[0, 1]:
                spans[0, 0] = max(spans[0, 0], right - EDGE_CONTEXT)
            continue
        if duration - right <= 2 * FRAME_SECONDS:
            if left - MIN_WORD_SPAN >= spans[-1, 0]:
                spans[-1, 1] = min(spans[-1, 1], left + EDGE_CONTEXT)
            continue

        distance = np.maximum(np.maximum(left - model_edges, model_edges - right), 0)
        # Prefer the center of the gap when there are multiple candidate edges.
        distance += 0.01 * np.abs(model_edges - (left + right) / 2)
        candidates = np.flatnonzero(np.isfinite(distance) & ~anchored[:-1, 1])
        if not len(candidates):
            continue
        ordered = candidates[np.argsort(distance[candidates])]
        i = ordered[0]
        if distance[i] > MAX_GAP_DISTANCE or (len(ordered) > 1 and distance[ordered[1]] - distance[i] < 0.035):
            continue
        if left - spans[i, 0] < MIN_WORD_SPAN or spans[i + 1, 1] - right < MIN_WORD_SPAN:
            continue
        spans[i, 1] = min(spans[i, 1], left + EDGE_CONTEXT)
        spans[i + 1, 0] = right - EDGE_CONTEXT
        anchored[i, 1] = anchored[i + 1, 0] = True

    if language == "en":
        for i in range(len(spans) - 1):
            end, start = spans[i, 1], spans[i + 1, 0]
            if anchored[i, 1] or not np.isfinite(start - end) or abs(start - end) > FRAME_SECONDS:
                continue
            shift = min(ENGLISH_BOUNDARY_DELAY, spans[i + 1, 1] - start - MIN_WORD_SPAN)
            if shift > 0:
                spans[i, 1] += shift
                spans[i + 1, 0] += shift

    for word, (start, end) in zip(timings, spans):
        if "start" in word:
            word["start"] = round(float(start), 3)
            word["end"] = round(float(end), 3)


def suggest_word_timing(words, duration):
    """Suggest relative word shifts against a reference with a shared clock offset."""
    paired = [i for i, row in enumerate(words)
              if row["take"]["status"] == row["reference"]["status"] == "matched"]
    if len(paired) < 3:
        return []
    # An overall recording offset is common. A single robust offset keeps local
    # timing differences visible, unlike the pitch editor's elastic cover map.
    offset = np.median([words[i]["take"]["start"] - words[i]["reference"]["start"] for i in paired])
    suggestions = []
    for i in paired:
        row = words[i]
        source = row["take"]["start"]
        target = round(float(row["reference"]["start"] + offset), 3)
        delta_ms = round((target - source) * 1000)
        if not 100 <= abs(delta_ms) <= 250:
            continue
        previous = words[i - 1]["take"] if i else {"status": "matched", "start": 0.0}
        following = words[i + 1]["take"] if i + 1 < len(words) else {"status": "matched", "start": duration}
        if previous["status"] != "matched" or following["status"] != "matched":
            continue
        start, end = previous["start"], following["start"]
        # Keep the adjacent onsets fixed. Leave room on both sides and avoid
        # suggesting a large stretch or squeeze of either interval.
        if min(source - start, end - source, target - start, end - target) < 0.05:
            continue
        if not (0.5 <= (target - start) / (source - start) <= 2
                and 0.5 <= (end - target) / (end - source) <= 2):
            continue
        suggestions.append({"index": i, "word": row["word"], "start": start, "end": end,
                            "source": source, "target": target, "delta_ms": delta_ms})
    return suggestions
