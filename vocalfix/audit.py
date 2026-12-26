"""What a mixing engineer checks in a vocal, as numbers: level, S sounds, tone, space, and how it sits in its song.

read() measures one vocal, alone or over its backing. findings() turns that into advice, compared with vocals the singer
likes when there are any. Numbers find things to listen to. They can't say whether a vocal sounds good, so each finding
says how sure it is, and what is fine is listed too: work that isn't needed is the commonest way to spoil a vocal.
"""
import numpy as np
import pyloudnorm
from scipy.ndimage import maximum_filter1d, minimum_filter1d
from scipy.signal import butter, sosfiltfilt, stft

from vocalfix import measure

SR, HOP = 44100, 441                # 10 ms
BANDS = np.array([100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000])
REGIONS = {"low_mids_200_500": (200, 500), "mids_600_2k": (600, 2000), "presence_2k5_4k5": (2500, 4500), "bite_5k_10k": (5000, 10000), "air_10k_16k": (10000, 16000)}


def _db(power):
    return 10 * np.log10(np.maximum(power, 1e-14))


def _band(x, low, high):
    return sosfiltfilt(butter(4, [low, high] if low else high, "band" if low else "low", fs=SR, output="sos"), x, axis=0)


def _power(x, seconds=0.02):
    """Mean square around every 10 ms, over the channels."""
    square = x ** 2 if x.ndim == 1 else (x ** 2).mean(1)
    total, half = np.r_[0, np.cumsum(square)], int(seconds * SR / 2)
    at = np.arange(len(x) // HOP) * HOP
    a, b = np.maximum(at - half, 0), np.minimum(at + half, len(x))
    return (total[b] - total[a]) / (b - a)


def _runs(mask, least=1):
    edges = np.flatnonzero(np.diff(np.r_[0, mask.astype(int), 0]))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2]) if b - a >= least]


def _spectrum(x, mask, n=8192):
    """Average power spectrum of the marked 10 ms frames."""
    f, t, z = stft(x, SR, nperseg=n, noverlap=n - 1024, boundary=None, padded=False)
    at = np.minimum(np.round(t * 100).astype(int), len(mask) - 1)
    keep = mask[at]
    return f, (np.abs(z[:, keep]) ** 2).mean(1) if keep.any() else np.full(len(f), 1e-14)


def _between(f, p, low, high):
    return float(_db(p[(f >= low) & (f < high)].sum()))


def _thirds(f, p):
    return np.array([_between(f, p, c * 2 ** (-1 / 6), c * 2 ** (1 / 6)) for c in BANDS])


def _perceived(x):
    """K-weighted, the way loudness meters hear it."""
    for stage in pyloudnorm.Meter(SR)._filters.values():
        x = stage.apply_filter(x.T).T                   # it filters along the last axis, which has to be time
    return x


def clock(seconds):
    """87.4 as 1:27.4, the way a DAW shows it."""
    tenths = round(float(seconds) * 10)
    return f"{tenths // 600}:{tenths // 10 % 60:02d}.{tenths % 10}"


def _r(value, digits=1):
    return None if value is None or not np.isfinite(value) else round(float(value), digits)


class Parts:
    """Where a vocal sings, hisses and rests, on a 10 ms grid. Levels are against its own usual singing level."""
    def __init__(self, audio, f0):
        self.mono = np.asarray(audio, dtype=np.float64)
        self.mono = self.mono if self.mono.ndim == 1 else self.mono.mean(1)
        n = min(len(self.mono) // HOP, len(f0))
        level = _db(_power(self.mono)[:n])
        self.sung = np.asarray(f0[:n]) > 0
        if self.sung.sum() < 100:
            raise ValueError("There is less than a second of singing in that file.")
        self.usual = float(np.median(level[self.sung]))
        self.level = level - self.usual
        self.high = _db(_power(_band(self.mono, 4500, 12000))[:n]) - self.usual
        body = _db(_power(_band(self.mono, 80, 2000))[:n]) - self.usual
        self.vowels = minimum_filter1d(self.sung.astype(int), 7).astype(bool)           # well inside the sung parts
        self.hiss = ~self.sung & (self.high > -22) & (self.high > body)
        self.digital_silence = level < -110
        self.quiet = ~self.sung & (self.level < -30) & ~maximum_filter1d(self.digital_silence.astype(int), 5).astype(bool)
        self.phrases = []
        for a, b in _runs(self.sung):
            if self.phrases and a - self.phrases[-1][1] < 30:
                self.phrases[-1] = (self.phrases[-1][0], b)
            else:
                self.phrases.append((a, b))
        self.phrases = [part for a, b in self.phrases if b - a > 40 for part in self._lines(a, b)]

    def _lines(self, a, b):
        """A long stretch cut into lines of 8 s at most, at its longest rests."""
        rests = [(y - x, a + x, a + y) for x, y in _runs(~self.sung[a:b], 5) if x > 100 and b - a - y > 100]
        if b - a <= 800 or not rests:
            return [(a, b)]
        _, x, y = max(rests)
        return self._lines(a, x) + self._lines(y, b)


def _worst(rows, most=6):
    """The highest rows, in time order."""
    return [{"at": round(t, 2), "db": round(float(v), 1)} for t, v in sorted(sorted(rows, key=lambda r: -r[1])[:most])]


LONG = 800                          # it did not fall that far before the next phrase, or within 0.8 s


def _fall(p):
    """Milliseconds a phrase's end takes to fall 20 dB: short is dry, long is a room or reverb."""
    out, runs = [], _runs(p.sung, 15)
    for (a, b), (c, _) in zip(runs, runs[1:] + [(len(p.sung), 0)]):
        if c - b < 25 or p.hiss[b:b + 15].any():
            continue
        top, tail = np.median(p.level[max(a, b - 15):b - 4]), p.level[b - 4:min(b + 80, c - 2)]
        start, end = np.flatnonzero(tail < top - 5), np.flatnonzero(tail < top - 25)
        if len(start):
            out.append((end[0] - start[0]) * 10 if len(end) else LONG)
    return float(np.median(out)) if len(out) >= 3 else None


def _stereo(audio):
    """How wide it is, and what is lost on one speaker. None for mono."""
    if audio.ndim == 1 or np.abs(audio[:, 0] - audio[:, 1]).max(initial=0) < 1e-4:
        return None
    mid, side = audio.mean(1), (audio[:, 0] - audio[:, 1]) / 2
    both, m, s = (audio ** 2).mean(), (mid ** 2).mean(), (side ** 2).mean()
    return {"side_under_mid_db": _r(_db(m) - _db(s)), "lost_in_mono_db": _r(_db(both) - _db(m))}


def read(audio, f0, backing=None, song=None):
    """Everything about one vocal. backing starts with it, at the level it is mixed at. song is the finished mix, when
    the vocal was taken out of one."""
    audio = np.asarray(audio, dtype=np.float64)
    p = Parts(audio, f0)
    f, power = _spectrum(p.mono, p.vowels if p.vowels.sum() > 100 else p.sung)
    body = _between(f, power, 250, 4000)
    thirds = _thirds(f, power) - body
    hisses = [(a / 100, p.high[a:b].max()) for a, b in _runs(p.hiss, 4)]
    peaks = [v for _, v in hisses]
    hiss_bands = _thirds(*_spectrum(p.mono, p.hiss)) if len(peaks) >= 3 else None
    top = (BANDS >= 4000) & (BANDS <= 12500)
    sung = lambda a, b: _db(np.mean(10 ** (p.level[a:b][p.sung[a:b]] / 10)))              # noqa: E731
    phrases = np.array([sung(a, b) for a, b in p.phrases])
    middle = np.median(phrases) if len(phrases) else 0
    low = _db(_power(_band(p.mono, None, 90), 0.04)[:len(p.level)]) - p.usual
    note = np.asarray(f0[:len(low)])
    deep = maximum_filter1d(((note > 0) & (note < 120)).astype(int), 5).astype(bool)      # a low note is not a thump
    thumps = [(a / 100, low[a:b].max()) for a, b in _runs((low > -12) & ~deep, 2)]
    size = int(0.1 * SR)
    blocks = [p.mono[i * HOP:i * HOP + size] for i in range(0, len(p.sung) - 10, 10) if p.sung[i:i + 10].all()]
    crest = [np.abs(b).max() / np.sqrt((b ** 2).mean()) for b in blocks]
    gaps = np.concatenate([p.level[a + 15:b - 10] for a, b in _runs(~p.sung, 40)] or [np.zeros(0)])
    gaps = gaps[gaps > -70]
    floor = np.sort(p.level[p.quiet])[:max(1, int(p.quiet.sum() * 0.3))] if p.quiet.sum() >= 60 else None
    lowest = float(np.percentile(np.asarray(f0)[np.asarray(f0) > 0], 1))
    out = {
        "seconds_of_singing": round(int(p.sung.sum()) / 100), "lowest_note_hz": round(lowest),
        "loudness_lufs": measure.loudness(audio), "true_peak_db": measure.true_peak(audio),
        "clipped_samples": int((np.abs(audio) >= 0.999).sum()),
        "noise_under_voice_db": _r(-_db(np.mean(10 ** (floor / 10)))) if floor is not None else None,
        "between_phrases_db": _r(np.median(gaps)) if len(gaps) >= 50 else None,
        "phrases": len(phrases), "phrase_spread_db": _r(phrases.std()) if len(phrases) > 2 else None,
        "phrase_levels": [{"from": round(a / 100, 1), "to": round(b / 100, 1), "db": _r(v - middle)} for (a, b), v in zip(p.phrases, phrases)],
        "crest_db": _r(20 * np.log10(np.median(crest))) if crest else None,
        "s_usual_db": _r(np.median(peaks)) if len(peaks) >= 3 else None,
        "s_loudest_db": _r(np.percentile(peaks, 90)) if len(peaks) >= 3 else None,
        "s_centre_hz": int(BANDS[top][np.argmax(hiss_bands[top])]) if hiss_bands is not None else None,
        "s_worst": _worst(hisses), "thumps": _worst(thumps),
        "tone_db": {name: _r(_between(f, power, a, b) - body) for name, (a, b) in REGIONS.items()},
        "bands_db": {int(c): _r(v) for c, v in zip(BANDS, thirds)},
        "fall_after_phrases_ms": _r(_fall(p), 0), "stereo": _stereo(audio)}
    if backing is not None:
        out["in_the_mix"] = _seat(audio, np.asarray(backing, dtype=np.float64), p)
    whole = song if song is not None else _sum(audio, backing) if backing is not None else None
    if whole is not None:
        out["song"] = _whole(np.asarray(whole, dtype=np.float64))
    return out


def _sum(vocal, backing):
    backing = backing if backing.ndim == 2 else np.repeat(backing[:, None], 2, 1)
    vocal = vocal if vocal.ndim == 2 else np.repeat(vocal[:, None], 2, 1)
    out = np.zeros((max(len(vocal), len(backing)), 2))
    out[:len(vocal)] += vocal
    out[:len(backing)] += backing
    return out


def _seat(vocal, backing, p):
    """The vocal against the backing, only where it sings."""
    n = min(len(p.sung), len(backing) // HOP)
    sung = p.sung[:n]
    if sung.sum() < 100:
        raise ValueError("The backing has ended before the vocal starts. Both files have to start at the same moment.")
    v, b = (_power(_perceived(x))[:n] for x in (vocal, backing))
    over = lambda m: float(_db(v[m].mean()) - _db(b[m].mean()))                          # noqa: E731
    rows = []
    for a, e in p.phrases:
        m = np.zeros(n, bool)
        m[a:e] = sung[a:e]
        if m.sum() > 30:
            rows.append((a / 100, e / 100, over(m)))
    mono = backing if backing.ndim == 1 else backing.mean(1)
    seen = np.zeros(len(p.vowels), bool)
    seen[:n] = p.vowels[:n]
    bands = _thirds(*_spectrum(p.mono, seen)) - _thirds(*_spectrum(mono, seen))
    words = [_power(_band(x, 1000, 4000), 0.1)[:n] for x in (p.mono, mono)]
    phone = [_power(_band(x, 300, 3400))[:n][sung].mean() for x in (p.mono, mono)]
    return {"vocal_over_backing_db": _r(over(sung)), "phrases": [{"from": round(a, 1), "to": round(b, 1), "db": _r(d)} for a, b, d in rows],
            "by_band_db": {int(c): _r(d) for c, d in zip(BANDS, bands)},
            "on_a_phone_db": _r(_db(phone[0]) - _db(phone[1])), "words_covered": _r((words[0] < words[1])[sung].mean(), 2)}


def _whole(song):
    n = len(song) // HOP
    f, p = _spectrum(song if song.ndim == 1 else song.mean(1), np.ones(n, bool))
    levels = _thirds(f, p)
    use = (BANDS >= 100) & (BANDS <= 4000)
    loud, peak = measure.loudness(song), measure.true_peak(song)
    return {"loudness_lufs": loud, "true_peak_db": peak, "peak_over_loudness_db": _r(peak - loud) if loud is not None else None,
            "tilt_db_per_octave": _r(np.polyfit(np.log2(BANDS[use]), levels[use], 1)[0]), "stereo": _stereo(song)}


# ---------------------------------------------------------------- advice
# Without a reference, only things that stood out from 12 dry studio clips by two singers and one released vocal are
# reported, so the limits are wide. Good voices differ: a dip near 5 kHz or a strong 6 kHz is normal for some, so those
# are only judged against a reference. The vocal level comes from published measurements of released songs.
S_USUAL = -10.0
S_NOTICED = -8.5
SPREAD = 1.5
OVER = (1.5, 5.0)
STEPS = ("repair", "level", "s sounds", "tone", "space", "music", "balance", "master")


def _like(refs, key, sub=None):
    values = [(r[key] or {}).get(sub) if sub is not None else r.get(key) for r in refs]
    values = [v for v in values if v is not None]
    return float(np.median(values)) if values else None


def dips(bands, refs=()):
    """Holes and bumps in the vowels between 1.6 and 8 kHz: against the references, or else against the bands around."""
    c = [b for b in bands if 1600 <= b <= 8000]
    keys, out = list(bands), {}
    for b in c:
        i = keys.index(b)
        around = np.mean([bands[k] for k in (keys[i - 1], keys[i + 1])])
        out[b] = bands[b] - (np.median([r["bands_db"][b] for r in refs]) if refs else around)
    return out


def _no_top(r):
    """True for a file whose highs stop at a cliff, as extracted vocals and low-rate MP3s do."""
    return r["bands_db"][10000] - r["bands_db"][16000] > 18


def _stretches(phrases, side):
    """Times where neighbouring phrases stay 2 dB or more over (side 1) or under (-1) the usual level for 4 s or more."""
    out = []
    for q in phrases:
        if q["db"] * side < 2:
            continue
        if out and q["from"] - out[-1][1] < 2:
            out[-1] = (out[-1][0], q["to"], [*out[-1][2], q["db"]])
        else:
            out.append((q["from"], q["to"], [q["db"]]))
    return [(a, b, float(np.mean(v))) for a, b, v in out if b - a >= 4]


def findings(r, refs=(), separated=False, refs_separated=False):
    """(things to change in working order, what is fine, what could not be judged). r and refs come from read().
    separated: that vocal was taken out of a finished song, which blurs hiss, noise and tails."""
    out, fine, unknown = [], [], []
    refs_blurred = refs_separated or any(_no_top(x) for x in refs)

    def say(step, weight, what, seen, try_, sure="fair", at=None):
        out.append({"step": step, "matters": ("a little", "some", "a lot")[weight - 1], "what": what, "measured": seen, "try": try_, "sure": sure, **({"at_s": at} if at else {})})
    likes = lambda value: f"; {value:g} dB in your references" if value is not None else ""      # noqa: E731
    span = lambda a, b: f"{clock(a)}-{clock(b)}"                                         # noqa: E731

    if r["clipped_samples"] > 20:
        say("repair", 3, "The vocal file is clipped", f"{r['clipped_samples']} samples at full scale", "Export it again with a lower level, or use another take. EQ and compression make clipping plainer.", "strong")
    else:
        fine.append("no clipping")
    noise = r["noise_under_voice_db"]
    if separated:
        unknown.append("noise, thumps, breaths, tails and phrase levels: taking the vocal out of the song blurs them")
    elif noise is None:
        unknown.append("noise: there is too little quiet between the words")
    elif noise < 32:
        say("repair", 2, "Noise or room between the words", f"{noise} dB under the voice", "Light noise reduction, 6 dB at most, before anything else. Compression will bring this up by as much as it turns down.", "fair")
    else:
        fine.append(f"noise ({noise} dB under the voice)")
    if r["thumps"] and not separated:
        cut = min(100, round(r["lowest_note_hz"] / 1.2 / 5) * 5)
        say("repair", 1, "Low thumps, usually breath hitting the mic", f"{len(r['thumps'])}{' or more' if len(r['thumps']) > 5 else ''} below 90 Hz, up to {max(t['db'] for t in r['thumps']):g} dB against the voice",
            f"A low cut at about {cut} Hz, 24 dB per octave; the lowest note sung is near {r['lowest_note_hz']} Hz. For what is left, a higher cut on just those moments.", "strong", [t["at"] for t in r["thumps"]])

    spread = r["phrase_spread_db"]
    if not separated and (spread is None or r["phrases"] < 5):
        unknown.append("phrase levels: there are fewer than five phrases")
    elif not separated:
        loud, soft = (_stretches(r["phrase_levels"], side) for side in (1, -1))
        jumps = [q for q in r["phrase_levels"] if abs(q["db"]) >= 3]
        size = f"phrases run from {min(q['db'] for q in r['phrase_levels']):+g} to {max(q['db'] for q in r['phrase_levels']):+g} dB"
        if spread > SPREAD:
            say("level", 2 if spread < 2.5 else 3, "Phrases jump in level", size, "Ride the level by hand or with clip gain before any compressor, so the compressor only adds tone. "
                + " ".join(f"{'Down' if q['db'] > 0 else 'Up'} at {span(q['from'], q['to'])} ({q['db']:+g} dB)." for q in jumps[:6]) + " Leave a difference that belongs to the song, such as a soft verse.", "strong")
        elif loud or soft:
            say("level", 1, "A stretch stays louder or softer than the rest", "; ".join(f"{span(a, b)} by {d:+.1f} dB" for a, b, d in loud + soft), "Keep it if it is the big or the quiet moment. If not, move that stretch 1 to 2 dB before any compressor.", "strong")
        elif spread < 0.4:
            say("level", 2, "Phrases are all equally loud", size, "Ease off the levelling or the compressor: it can sound flat.")
        else:
            fine.append(f"phrase levels ({size})")

    s, like = r["s_usual_db"], _like(refs, "s_usual_db")
    if s is None:
        unknown.append("S sounds: there are fewer than three")
    else:
        aim = max(-14.0, min(S_USUAL, like + 2)) if like is not None else S_USUAL
        if s > max(aim + 1.5, S_NOTICED if like is None else -99):
            cut = min(8, max(2, round(s - aim)))
            sure = "fair" if separated or refs_blurred and s < S_NOTICED or len(r["s_worst"]) < 5 else "strong"
            say("s sounds", 3 if s > aim + 3 else 2, "S sounds are loud", f"usually {s:g} dB against the voice, the loudest tenth {r['s_loudest_db']:g} dB{likes(like)}; aim for {aim:g} or lower",
                f"Turn them down about {cut} dB. They are strongest near {r['s_centre_hz'] / 1000:g} kHz, so use a wide band there{', in two stages: one before the compressors and one last' if cut > 3 else ''}. Judge them against the voice, not a fixed level. Stop when it starts to lisp.", sure, [x["at"] for x in r["s_worst"]])
        else:
            fine.append(f"S sounds ({s:g} dB against the voice)")

    tone, alone = r["tone_db"], dips(r["bands_db"])
    off = dips(r["bands_db"], refs) if refs else alone
    name = lambda hz: f"{hz / 1000:g} kHz"                                               # noqa: E731
    hole = min((b for b in off if (2000 if refs else 2500) <= b <= (5000 if refs else 4000)), key=lambda b: off[b])
    both = refs and alone[hole] < -4                    # it is there with and without the reference
    if off[hole] < (-5 if refs else -6) and (refs or tone["presence_2k5_4k5"] < -18):         # don't ask for more of a lot
        lift = float(np.clip(round(-off[hole] * 0.4 * 2) / 2, 2, 4))
        say("tone", 3 if both or off[hole] < -9 else 2, f"A hole near {name(hole)} in the vowels: less presence, so words stand out less", f"{-off[hole]:.1f} dB below {'your references' if refs else 'the bands around it'}",
            f"Bell at {name(hole)}, Q about 1.3, start at +{lift:g} dB. Compare +2, +4 and +6 at the same loudness. Part of a hole can be the singer's character, so don't fill it all.", "strong" if both else "fair")
    if refs:
        bump = max((b for b in off if 2500 <= b <= 10000), key=lambda b: off[b])
        if off[bump] > 4:
            say("tone", 2, f"Strong around {name(bump)}: can sound sharp", f"{off[bump]:.1f} dB above your references", f"No extra brightness or air until the S sounds are smooth. If vowels sound sharp too, cut 1 to 3 dB near {name(bump)}, only when it jumps out (dynamic EQ).", "fair")
    else:
        unknown.append("low mids and overall tone: voices differ, so that takes a reference vocal. Only what stands out a lot is reported")
    for key, what, low, high, less, more in (
            ("low_mids_200_500", "low mids", None, None, "Lift 1 to 2 dB near 200 Hz if it sounds thin.", "Cut 1 to 3 dB where it booms, between 200 and 500 Hz."),
            ("bite_5k_10k", "brightness (5-10 kHz)", -36, -20, "Raise a gentle shelf from 8 kHz by 1 to 3 dB, after the de-esser.", "Leave the top alone or take off 1 to 2 dB. A stock airy preset would make this worse."),
            ("air_10k_16k", "air (10-16 kHz)", -52, -24, "A shelf from 12 kHz, 1 to 3 dB. If nothing is there, the file may have been an MP3: go back to the WAV.", "Don't add air here. For an airy sound use a bright, de-essed reverb.")):
        value, ref = tone[key], None if refs_blurred and key.startswith("air") else _like(refs, "tone_db", key)
        if separated and key.startswith("air") or ref is None and key.startswith("low"):
            continue                                    # separation blurs air, and low mids depend on how high someone sings
        a, b = (ref - 4, ref + 4) if ref is not None else (low, high)
        if value < a:
            say("tone", 2, f"Low on {what}", f"{value:g} dB against the voice's body{likes(ref)}", less, "fair" if refs else "weak")
        elif value > b:
            say("tone", 2, f"A lot of {what}", f"{value:g} dB against the voice's body{likes(ref)}", more, "fair" if refs else "weak")
        elif not any(x["what"].startswith("Strong around") for x in out) or key.startswith("low"):
            fine.append(what + ("" if ref is not None else ", nothing odd"))
    if separated or refs and refs_blurred:
        unknown.append("air above 12 kHz: vocals taken out of a song lose it")

    fall, ref = r["fall_after_phrases_ms"], _like(refs, "fall_after_phrases_ms")
    if not separated and fall is None:
        unknown.append("space: no phrase ends in a clear gap")
    elif not separated:
        seen = f"falls 20 dB in {fall:g} ms" if fall < LONG else "doesn't fall 20 dB before the next phrase"
        if ref is not None:
            seen += f"; {'over ' if ref >= LONG else ''}{ref:g} ms in your references" + (", though leftovers of the band can stretch that" if refs_blurred else "")
        if fall < 90:
            say("space", 2 if ref is not None and ref > 150 else 1, "Dry: phrases stop short", seen, "Add space on sends, not on the vocal itself: a mono slap delay (90 to 120 ms), then a short plate (1.2 to 1.8 s, 20 to 60 ms pre-delay). Raise each until you notice it, then back off a little. A dry voice up front can also be the right choice.", "fair")
        elif fall > 350:
            say("space", 2, "Long tails after phrases", seen, "Shorten the reverb, or duck it while the voice sings. Hard compression lifts tails too. If this is the recording's room, move closer to the mic and put something soft behind you.", "fair")
        else:
            fine.append(f"space ({seen})")
    if r["stereo"] and r["stereo"]["lost_in_mono_db"] > 1.5:
        say("space", 3, "The vocal loses level on one speaker", f"{r['stereo']['lost_in_mono_db']} dB lost in mono", "Take widening or short left-right delays off the lead. Use real doubles for width.", "strong")

    seat = r.get("in_the_mix")
    if seat:
        over, phone = seat["vocal_over_backing_db"], seat["on_a_phone_db"]
        ref = [x["in_the_mix"]["vocal_over_backing_db"] for x in refs if x.get("in_the_mix")]
        a, b = (np.median(ref) - 1.5, np.median(ref) + 1.5) if ref else OVER
        seen = f"{over:g} dB over the music while singing, {phone:g} dB on a phone{likes(float(np.median(ref)) if ref else None)}"
        usual = "" if ref else "; released pop averages about 2.7, solo singers more"
        empty = phone - over > 5 and np.median([seat["by_band_db"][c] for c in (1000, 1250, 1600, 2000, 2500, 3150, 4000)]) > 12
        if empty:
            say("music", 3, "The music leaves the middle and top almost empty, so the voice stands alone", f"{seen}. From 1 to 4 kHz the voice is {np.median([seat['by_band_db'][c] for c in (1000, 1250, 1600, 2000, 2500, 3150, 4000)]):.0f} dB over it",
                "Fix this before the vocal level: brighter hats or percussion, an open filter or a new layer in the chords, and some distortion on a copy of a deep bass so small speakers play it. Doubles and harmonies fill it too. A bare beat can also be the style.", "fair")
        if over < a:
            say("balance", 3, "The vocal sits low", seen + usual, f"Turn it up about {min(4, a + .75 - over):.1f} dB, after fixing tone and level.", "fair" if empty else "strong")
        elif over > b:
            say("balance", 2, "The vocal sits high", seen + usual, f"Turn it down about {min(4, over - b + .75):.1f} dB, or keep it if that is the style.", "fair")
        elif not empty:
            fine.append(f"vocal level ({seen})")
        buried = [q for q in seat["phrases"] if q["db"] < min(over - 3, 1.5)]
        if buried:
            say("balance", 3 if len(buried) > 2 else 2, "Some phrases sink into the music", ", ".join(f"{span(q['from'], q['to'])} ({q['db']:+g} dB)" for q in buried[:6]), "Raise the vocal in those phrases, or dip the music there. Set the level per section, not once for the song.", "strong", [q["from"] for q in buried[:6]])
        if seat["words_covered"] > 0.25:
            say("balance", 2, "The music covers the words", f"louder than the vocal at 1-4 kHz {seat['words_covered']:.0%} of the time", "Dip the music's middle at 1 to 4 kHz by 1 to 2.5 dB while the voice sings, nothing below 150 Hz.", "strong")
        else:
            fine.append("words are not covered by the music")
    else:
        unknown.append("the balance with the music: that takes the music as well")
    song = r.get("song")
    if song:
        if song["true_peak_db"] > -0.9:
            say("master", 2, "Peaks too high for streaming", f"true peak {song['true_peak_db']} dBTP", "Set the final limiter's ceiling to -1 dBTP, or -2 for a loud master.", "strong")
        if song["stereo"] and song["stereo"]["lost_in_mono_db"] > 3:
            say("master", 2, "The song loses a lot in mono", f"{song['stereo']['lost_in_mono_db']} dB", "Check what is widened, and listen on a phone.", "fair")
        if song["loudness_lufs"] is not None and song["peak_over_loudness_db"] < 7:
            say("master", 2, "Limited very hard", f"peaks {song['peak_over_loudness_db']} dB over the loudness", "Back the limiter off by 1 to 2 dB and compare at the same loudness.", "fair")
    if r["seconds_of_singing"] < 30:
        unknown.append(f"the whole song: this has only {r['seconds_of_singing']} s of singing")
    unknown.append("the arrangement, the performance, tuning and taste: this doesn't measure them")
    weight = ("a lot", "some", "a little")
    return sorted(out, key=lambda x: (STEPS.index(x["step"]), weight.index(x["matters"]))), fine, unknown


def _same(what):
    return what.split(" near ")[0].split(" around ")[0]


def since(found, before, worse=()):
    """Marks each finding as new, worse or already there, and names the ones that are gone. worse: steps known
    to have got worse."""
    old, weight = {_same(x["what"]): x for x in before}, ("a little", "some", "a lot")
    for x in found:
        was = old.get(_same(x["what"]))
        x["since_before"] = "new" if was is None else "worse" if x["step"] in worse or weight.index(x["matters"]) > weight.index(was["matters"]) else "already there"
    now = {_same(x["what"]) for x in found}
    return [x["what"] for x in before if _same(x["what"]) not in now]


def changes(before, after):
    """What a mix move did, and signs of too much of it. The causes come first."""
    rows = {"S sounds, usual": "s_usual_db", "S sounds, loudest tenth": "s_loudest_db", "between phrases, against the voice": "between_phrases_db", "phrase spread": "phrase_spread_db",
            "peaks over average": "crest_db", "loudness": "loudness_lufs", "fall after phrases, ms": "fall_after_phrases_ms"}
    table = [{"what": name, "before": before[key], "after": after[key]} for name, key in rows.items()]
    if before.get("in_the_mix") and after.get("in_the_mix"):
        table.append({"what": "vocal over the music", "before": before["in_the_mix"]["vocal_over_backing_db"], "after": after["in_the_mix"]["vocal_over_backing_db"]})
    old, new = before["bands_db"], after["bands_db"]
    level = np.median([new[c] - old[c] for c in (315, 400, 500, 630, 800, 1000)])
    moved = {c: new[c] - old[c] - level for c in old}
    table += [{"what": f"tone near {c / 1000:g} kHz" if c >= 1000 else f"tone near {c} Hz", "before": 0, "after": _r(moved[c])} for c in (200, 1600, 3150, 5000, 8000, 12500)]
    more = lambda key: after[key] - before[key] if None not in (before[key], after[key]) else 0        # noqa: E731
    warn = []
    heard = {c: d for c, d in moved.items() if 200 <= c <= 12500}
    most = max(heard, key=lambda c: abs(heard[c]))
    if abs(heard[most]) > 5:
        warn.append(f"Tone moved most near {most / 1000:g} kHz, by {heard[most]:+.0f} dB in the vowels. That is a lot: try half of that EQ move first.")
    if more("s_usual_db") > 1:
        bright = np.mean([moved[c] for c in (5000, 6300, 8000, 10000)])
        warn.append(f"S sounds got {more('s_usual_db'):.1f} dB louder against the voice. " + (f"The top went up by {bright:.0f} dB, so undo part of that before you de-ess what is left." if bright > 2 else "A compressor turns the voice down and lets them stand out: put a de-esser after it."))
    elif more("s_usual_db") < -9:
        warn.append("S sounds came down more than 9 dB. Listen for a lisp.")
    if more("between_phrases_db") > 6:
        warn.append(f"What lies between the phrases (breaths, room, tails) came up by {more('between_phrases_db'):.0f} dB against the voice. Use less compression, or turn the breaths down first.")
    if more("fall_after_phrases_ms") > 100:
        warn.append("Phrases ring longer. That is the reverb, or a compressor lifting the ends if you added none.")
    if more("crest_db") < -3:
        warn.append("Peaks shrank by more than 3 dB. Listen for pumping or a squashed voice.")
    if after["phrase_spread_db"] is not None and after["phrase_spread_db"] < 0.4 and (before["phrase_spread_db"] or 0) >= 0.4:
        flat = []
        for a, b, d in _stretches(before["phrase_levels"], 1):
            now = [q["db"] for q in after["phrase_levels"] if q["from"] < b and q["to"] > a]
            if now and np.mean(now) < d - 1.5:
                flat.append(f"{clock(a)}-{clock(b)}")
        warn.append("Phrases are now almost equally loud, so it may sound flat." + (f" {', '.join(flat)} used to stand out." if flat else ""))
    if after["stereo"] and after["stereo"]["lost_in_mono_db"] > 1.5:
        warn.append("The vocal now loses more than 1.5 dB in mono.")
    if abs(more("loudness_lufs")) > 0.5:
        warn.append(f"The new file is {abs(more('loudness_lufs')):.1f} dB {'louder' if more('loudness_lufs') > 0 else 'quieter'}. Match them before listening, or the louder one will seem better.")
    return table, warn


def picture(path, r, refs=(), before=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker
    seat = r.get("in_the_mix")
    fig, axes = plt.subplots(3 if seat else 2, 1, figsize=(13, 12 if seat else 8))

    def bands(ax, title, unit):
        ax.set_xscale("log")
        ax.set_xticks([100, 200, 500, 1000, 2000, 3150, 5000, 8000, 12500], ["100", "200", "500", "1k", "2k", "3.15k", "5k", "8k", "12.5k"])
        ax.minorticks_off()
        ax.set_title(title, loc="left")
        ax.set_ylabel(unit)
        ax.grid(alpha=0.3)
    for k, ref in enumerate(refs):
        axes[0].plot(list(ref["bands_db"]), list(ref["bands_db"].values()), color="#e0457b", alpha=0.6, lw=1.5, label="references" if k == 0 else None)
    if before:
        axes[0].plot(list(before["bands_db"]), list(before["bands_db"].values()), color="#999999", lw=1.5, label="before")
    axes[0].plot(list(r["bands_db"]), list(r["bands_db"].values()), color="#2a6fd9", marker="o", ms=4, lw=2, label="this vocal")
    bands(axes[0], "Tone of the vowels", "dB against 250 Hz-4 kHz")
    axes[0].legend(loc="lower left")
    ax = axes[1]
    for old, colour, label in ((before, "#999999", "before"), (r, "#2a6fd9", "phrases")):
        for k, q in enumerate(old["phrase_levels"] if old else []):
            ax.plot([q["from"], q["to"]], [q["db"]] * 2, color=colour, lw=4, solid_capstyle="butt", label=label if k == 0 else None)
    ax.scatter([x["at"] for x in r["s_worst"]], [x["db"] for x in r["s_worst"]], color="#e07b2a", zorder=3, label="loudest S sounds")
    ax.scatter([x["at"] for x in r["thumps"]], [x["db"] for x in r["thumps"]], color="#7a4ce2", marker="v", zorder=3, label="low thumps")
    ax.axhline(0, color="#999999", lw=1)
    ax.set_title("Level along the song", loc="left")
    ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(steps=[1, 1.5, 3, 6, 10]))
    ax.xaxis.set_major_formatter(lambda t, _: f"{int(t) // 60}:{int(t) % 60:02d}")
    ax.set_ylabel("dB against the usual level")
    ax.grid(alpha=0.3)
    ax.legend(loc="lower right", bbox_to_anchor=(1, 1), ncol=4, frameon=False)
    if seat:
        for k, ref in enumerate([x for x in refs if x.get("in_the_mix")]):
            axes[2].plot(list(ref["in_the_mix"]["by_band_db"]), list(ref["in_the_mix"]["by_band_db"].values()), color="#e0457b", alpha=0.6, lw=1.5, label="references" if k == 0 else None)
        axes[2].plot(list(seat["by_band_db"]), list(seat["by_band_db"].values()), color="#2a6fd9", marker="o", ms=4, lw=2, label="this vocal")
        axes[2].axhline(0, color="#999999", lw=1)
        bands(axes[2], "Vocal over the backing, while singing (under 0: the backing is louder)", "dB")
        axes[2].legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=80)
    plt.close(fig)
