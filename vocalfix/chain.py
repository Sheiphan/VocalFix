"""The vocal chain: a fixed row of steps from a tuned vocal to a finished one, with settings a singer can read and change.

suggest() starts from a vibe and bends it to what audit.read() measured in this voice. render() applies a chain and gives
the parts apart: prepared (mono, repairs only), dry (the whole chain without space), space and moments. dry + space +
moments is the finished vocal, sample for sample, so the parts can be put back together in a DAW.

Every number is a starting point from engineering judgement (see the vocal-mix skill), not a rule, and has to be heard.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import numpy as np
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, minimum_filter1d, uniform_filter1d
from scipy.signal import butter, fftconvolve, lfilter, resample_poly, sosfilt, sosfiltfilt

from vocalfix import audit, measure

SR, HOP = audit.SR, audit.HOP
VERSION = 1                                             # raise it when the same settings would sound different
CEILING_DB = -1.0
NOTES = {"free": None, "1/16": .25, "1/8": .5, "1/8 dotted": .75, "1/4": 1.0, "1/4 dotted": 1.5, "1/2": 2.0}      # in beats

# step -> setting -> (lowest, highest, unit, what it is). The order is the order of the work.
STEPS = {
    "lowcut": {"hz": (30, 300, "Hz", "Removes everything below")},
    "level": {"amount": (0, 1, "%", "How far phrases move to the same level"), "breaths_db": (-12, 0, "dB", "Breaths")},
    "sibilants": {"db": (0, 10, "dB down", "Turns S sounds down by about")},
    "presence": {"db": (-4, 6, "dB", "Lift in the vowels"), "hz": (2000, 5000, "Hz", "Around")},
    "tone": {"body_db": (-4, 4, "dB", "Body, 200 Hz"), "bite_db": (-4, 3, "dB", "Bite, 7 kHz"), "air_db": (-3, 4, "dB", "Air, from 11 kHz")},
    "compress": {"db": (0, 9, "dB down", "Turns loud moments down by about")},
    "colour": {"amount": (0, .6, "%", "How much warm distortion")},
    "band": {"low_hz": (80, 600, "Hz", "From"), "high_hz": (2000, 12000, "Hz", "To")},
    "echo": {"db": (-40, -6, "dB", "Loudness against the voice"), "note": (tuple(NOTES), None, "", "Time"), "ms": (40, 900, "ms", "Free time"), "repeats": (1, 6, "", "Repeats")},
    "room": {"db": (-40, -6, "dB", "Loudness against the voice"), "seconds": (.3, 6, "s", "Length"), "bright_hz": (2000, 14000, "Hz", "Brightness")},
    "duck": {"db": (0, 12, "dB down", "Turns echo and reverb down while you sing")},
    "forward": {"db": (-8, 3, "dB", "Louder or softer than before")},
}
TITLES = {"lowcut": "Low cut", "level": "Even level", "sibilants": "S sounds", "presence": "Presence", "tone": "Tone", "compress": "Compression", "colour": "Colour",
          "band": "Narrow sound", "echo": "Echo", "room": "Reverb", "duck": "Space between lines", "forward": "Level in the song"}
REPAIRS = ("lowcut", "level", "sibilants", "presence")   # what the prepared vocal has
MOMENTS = {
    "echo": {"title": "Echo throw", "at": "end", "db": -9, "does": "The last word echoes into the gap"},
    "bloom": {"title": "Reverb throw", "at": "end", "db": -8, "does": "The last note opens into a long reverb"},
    "reverse": {"title": "Reverse swell", "at": "start", "db": -10, "does": "A swell that leads into the first word"},
    "telephone": {"title": "Telephone line", "at": "line", "db": 0, "does": "The line sounds like a small speaker"},
    "dry": {"title": "Dry line", "at": "line", "db": 0, "does": "Echo and reverb stop for this line"},
}
MOST_MOMENTS = 40

# What each feeling adds on top of the repairs, at an amount of 60%.
VIBES = {
    "clean": {"title": "Clean", "says": "Finished, but still you", "compress": 3, "echo": (-24, "free", 105, 1), "room": (-23, 1.3, 7000), "duck": 3},
    "airy": {"title": "Airy", "says": "Light and open", "compress": 2.5, "air": 2, "body": -.5, "level": .1, "breaths": 0, "s": 1, "echo": None, "room": (-18, 1.8, 12000), "duck": 3},
    "warm": {"title": "Warm", "says": "Round and close", "compress": 3, "body": 1.5, "bite": -1.5, "colour": .15, "echo": (-26, "free", 95, 1), "room": (-20, 1.4, 4500), "duck": 3},
    "intimate": {"title": "Intimate", "says": "Right at your ear", "compress": 4, "body": 1, "presence": .5, "breaths": -1, "echo": None, "room": (-26, .5, 6000), "duck": 0},
    "melancholy": {"title": "Melancholy", "says": "Dark, with long echoes", "compress": 3, "body": 1, "bite": -1.5, "echo": (-19, "1/4 dotted", 560, 3), "room": (-16, 2.8, 4000), "duck": 6, "forward": -.5},
    "dreamy": {"title": "Dreamy", "says": "Far away and floating", "compress": 4, "body": -1, "bite": -1, "echo": (-18, "1/4", 480, 4), "room": (-13, 4.5, 6000), "duck": 7},
    "energetic": {"title": "Energetic", "says": "Bright and driving", "compress": 5, "presence": 1.2, "colour": .15, "echo": (-21, "1/8", 230, 2), "room": (-22, .7, 8000), "duck": 3, "forward": .5},
    "in your face": {"title": "In your face", "says": "Loud, dense, nearly dry", "compress": 7, "presence": 1, "colour": .4, "level": .05, "echo": (-24, "free", 100, 1), "room": None, "duck": 0, "forward": 1.2},
    "background": {"title": "Background", "says": "Sits behind the lead", "compress": 6, "level": .2, "presence": -2, "bite": -2, "cut": 180, "echo": (-20, "1/8", 230, 2), "room": (-14, 2, 5000), "duck": 0, "forward": -6},
    "lo-fi": {"title": "Lo-fi", "says": "An old small speaker", "compress": 6, "colour": .45, "band": (300, 3600), "echo": (-22, "free", 120, 1), "room": None, "duck": 0},
}
USUAL = .6                                              # the amount at which a vibe is as it is written above


# ---------------------------------------------------------------- settings
def tidy(chain):
    """A chain with every step and setting there and inside its limits, whoever sent it."""
    given, out = chain.get("steps") or {}, {}
    if unknown := set(given) - set(STEPS):
        raise ValueError(f"There is no step called {sorted(unknown)[0]}. Steps: {', '.join(STEPS)}.")
    for name, settings in STEPS.items():
        step = given.get(name) or {}
        if unknown := set(step) - set(settings) - {"on", "why"}:
            raise ValueError(f"{name} has no setting {sorted(unknown)[0]}. It has: {', '.join(settings)}.")
        out[name] = {"on": bool(step.get("on", False)), "why": str(step.get("why") or "")[:300]}
        for key, (low, high, *_) in settings.items():
            if isinstance(low, tuple):
                value = step.get(key, low[0])
                if value not in low:
                    raise ValueError(f"{name}.{key} can be: {', '.join(low)}.")
            else:
                value = step.get(key)
                value = PLAIN[name][key] if value is None else float(value)
                if not np.isfinite(value):
                    raise ValueError(f"{name}.{key} has to be a number.")
                value = round(float(np.clip(value, low, high)), 3)
                value = int(round(value)) if key in ("repeats", "hz", "ms", "low_hz", "high_hz", "bright_hz") else value
            out[name][key] = value
    moments = []
    for m in (chain.get("moments") or [])[:MOST_MOMENTS]:
        if m.get("kind") not in MOMENTS:
            raise ValueError(f"A moment can be: {', '.join(MOMENTS)}.")
        start, end = float(m["start"]), float(m["end"])
        if not (np.isfinite(start) and np.isfinite(end) and 0 <= start < end):
            raise ValueError("A moment needs a start and a later end, in seconds.")
        moments.append({"kind": m["kind"], "start": round(start, 2), "end": round(end, 2), "on": bool(m.get("on", True)),
                        "db": round(float(np.clip(float(m.get("db", MOMENTS[m["kind"]]["db"])), -30, 0)), 1), "why": str(m.get("why") or "")[:200]})
    vibe = chain.get("vibe")
    return {"schema": f"vocalfix.chain/{VERSION}", "vibe": vibe if vibe in VIBES else None, "amount": round(float(np.clip(chain.get("amount", USUAL), 0, 1)), 2),
            "steps": out, "moments": sorted(moments, key=lambda m: (m["start"], m["kind"]))}


PLAIN = {"lowcut": {"hz": 80}, "level": {"amount": .5, "breaths_db": -3}, "sibilants": {"db": 3}, "presence": {"db": 2, "hz": 3150}, "tone": {"body_db": 0, "bite_db": 0, "air_db": 0},
         "compress": {"db": 3}, "colour": {"amount": .15}, "band": {"low_hz": 300, "high_hz": 3600}, "echo": {"db": -22, "ms": 105, "repeats": 1}, "room": {"db": -20, "seconds": 1.4, "bright_hz": 6000},
         "duck": {"db": 3}, "forward": {"db": 0}}


def seconds_of(step, tempo):
    """The time of one echo. Without a tempo, a note length falls back to its free time."""
    beats = NOTES[step["note"]]
    return 60 / tempo * beats if beats and tempo else step["ms"] / 1000


# ---------------------------------------------------------------- a chain for this voice
def suggest(reading, vibe="clean", amount=USUAL, refs=()):
    """A chain for a vibe, bent to what was measured. Repairs come from the measurements alone. The vibe's own moves grow
    with amount, and are left out where the voice already has what they add."""
    if vibe not in VIBES:
        raise ValueError(f"There is no vibe called {vibe}. Vibes: {', '.join(VIBES)}.")
    v, by = VIBES[vibe], float(np.clip(amount, 0, 1)) / USUAL
    steps = {name: {"on": False} for name in STEPS}

    def use(name, why, **settings):
        steps[name] = {"on": True, "why": why, **settings}

    lowest = reading["lowest_note_hz"]
    cut = int(np.clip(lowest / 1.25, 50, 110))
    thumps = len(reading["thumps"])
    if v.get("cut"):
        use("lowcut", "Leaves the low end to the lead vocal.", hz=int(cut + (max(cut, v["cut"]) - cut) * min(1, by)))
    else:
        use("lowcut", f"Your lowest note is near {lowest} Hz." + (f" Also softens {thumps} low thump{'s' if thumps > 1 else ''}, usually breath on the mic." if thumps else " Nothing you sing is below this."), hz=cut)

    spread = reading["phrase_spread_db"]
    share = .5 if spread is None or spread > 1 else .3
    use("level", "There are too few lines to compare, so this stays gentle." if spread is None else f"Your lines differ by about {spread:g} dB. This brings them closer and leaves some of the difference.",
        amount=round(min(.7, share + v.get("level", 0) * by), 2), breaths_db=v.get("breaths", -3))

    s = reading["s_usual_db"]
    if s is not None:
        aim = audit.S_USUAL - .5 - v.get("s", 0) * min(1, by)
        need = round(float(np.clip(s - aim, 0, 7)) * 2) / 2
        if need >= 1:
            use("sibilants", f"They are {-s:g} dB under your voice; about {round(-aim, 1):g} is usual." if s <= 0 else "They are louder than your voice.", db=need)
        else:
            use("sibilants", "They are fine. This only keeps later steps from bringing them up.", db=0)

    hole = _hole(reading, refs)
    lift = min(4.0, max(2.0, round(hole[1] * .4 * 2) / 2)) if hole else 0
    colour = v.get("presence", 0) * by
    if vibe == "background":
        use("presence", "Softer here, so it stays behind the lead." if not hole else "Your voice is already soft here, which helps it stay behind the lead. Left as it is.", db=0 if hole else round(max(-3, colour), 1), hz=3150)
    elif hole and vibe in ("melancholy", "dreamy"):
        use("presence", f"Your vowels dip {hole[1]:.0f} dB near {hole[0] / 1000:g} kHz. Only part of it is filled, to keep the sound soft.", db=2, hz=hole[0])
    elif hole:
        use("presence", f"Your vowels dip {hole[1]:.0f} dB near {hole[0] / 1000:g} kHz{', against the reference' if refs else ''}. This fills less than half: some of it is your own sound.", db=round(min(4.5, lift + colour), 1), hz=hole[0])
    elif colour:
        use("presence", "Brings the words forward.", db=round(min(2.5, colour), 1), hz=3150)

    tone, notes = reading["tone_db"], []
    top = tone["bite_5k_10k"] > -20 or _more(reading, refs, "bite_5k_10k", 3)
    body, bite, air = (v.get(k, 0) * by for k in ("body", "bite", "air"))
    if air and (top or s is not None and s > audit.S_NOTICED or tone["air_10k_16k"] > -28):
        air = 0
        notes.append("No extra top: your voice or its S sounds already have plenty, so the air comes from the bright reverb.")
    if bite < 0 and top:
        bite *= 1.3
        notes.append("Your top is strong, so it is softened a little more.")
    if body > 0 and _more(reading, refs, "low_mids_200_500", 3):
        body = 0
        notes.append("No extra body: you already have more than the reference.")
    body, bite, air = (round(float(np.clip(x, -2.5, 2.5)), 1) for x in (body, bite, air))
    if body or bite or air or notes:
        words = [w for x, w in ((body, "more body" if body > 0 else "less low weight"), (bite, "a softer top" if bite < 0 else "more bite"), (air, "some air")) if x]
        use("tone", " ".join([*([", ".join(words).capitalize() + "."] if words else []), *notes]), body_db=body, bite_db=bite, air_db=air)
        steps["tone"]["on"] = bool(words)

    use("compress", "Two gentle stages: a quick one for peaks, a slow one for body.", db=round(min(8.5, v["compress"] * (.5 + .5 * by)), 1))
    if v.get("colour"):
        use("colour", "Warm distortion under 6 kHz, so S sounds stay clean." + (" It is what makes a vocal sound aggressive." if vibe == "in your face" else ""), amount=round(min(.6, v["colour"] * by), 2))
    if v.get("band"):
        use("band", "Only the middle of the sound, like a small speaker.", low_hz=v["band"][0], high_hz=v["band"][1])
    wet = 20 * np.log10(max(by, 1e-3))
    fall = reading["fall_after_phrases_ms"]
    roomy = fall is not None and fall > 350             # the recording rings by itself
    if v["echo"]:
        db, note, ms, repeats = v["echo"]
        use("echo", "One short, dark repeat. You should miss it when it is off, not hear it." if repeats == 1 else "Follows the tempo when the song has one.", db=round(max(-40, db + wet), 1), note=note, ms=ms, repeats=repeats)
    if v["room"]:
        db, length, bright = v["room"]
        use("room", "Your recording already rings after the lines, so this is kept lower." if roomy else "Your lines stop short, so there is room for it." if fall is not None and fall < 90 else "Space around the voice.",
            db=round(max(-40, db + wet - (4 if roomy else 0)), 1), seconds=length, bright_hz=bright)
    if v["duck"] and (v["echo"] or v["room"]):
        use("duck", "The space opens up between lines and keeps out of the way of the words.", db=v["duck"])
    if v.get("forward"):
        use("forward", "Part of the feeling is how near it sits. The song's balance is yours to set.", db=round(v["forward"] * min(1.3, by), 1))
    if amount <= 0:                                     # only the repairs
        for name in STEPS:
            steps[name]["on"] = steps[name]["on"] and name in REPAIRS
    return tidy({"vibe": vibe, "amount": amount, "steps": steps, "moments": []})


def _hole(reading, refs):
    """(Hz, dB) of missing presence in the vowels, by the same rule as the audit, or None."""
    off = audit.dips(reading["bands_db"], refs)
    at = min((b for b in off if (2000 if refs else 2500) <= b <= (5000 if refs else 4000)), key=lambda b: off[b])
    return (at, -off[at]) if off[at] < (-5 if refs else -6) and (refs or reading["tone_db"]["presence_2k5_4k5"] < -18) else None


def _more(reading, refs, key, db):
    theirs = [r["tone_db"][key] for r in refs]
    return bool(theirs) and reading["tone_db"][key] > np.median(theirs) + db


def ideas(phrases, tempo=None, vibe=None):
    """Moments that would fit: throws into the longest gaps, a swell into a new section, a dry line before it. Few on
    purpose, and none in the first two lines."""
    beat, out = 60 / tempo if tempo else .5, []
    gaps = [(b[0] - a[1], i) for i, (a, b) in enumerate(zip(phrases, phrases[1:]))]
    use = sorted((g for g in gaps if g[0] >= 1.5 * beat and g[1] >= 1), reverse=True)
    big = [i for size, i in use if size >= 4 * beat][:3]
    for i in big:
        a, b = phrases[i], phrases[i + 1]
        out.append(moment("bloom", *a, why="A long gap follows."))
        out.append(moment("reverse", *b, why="Leads into the line after the gap."))
    room = max(1, round(len(gaps) * .3))
    for size, i in use:
        if i not in big and sum(m["kind"] == "echo" for m in out) < min(6, room):
            out.append(moment("echo", *phrases[i], why=f"A gap of {size / beat:.1f} beats follows." if tempo else f"A gap of {size:.1f} s follows."))
    if big and vibe in ("energetic", "in your face", "lo-fi") and len(phrases) > 4:
        i = min(big)
        if i >= 2:
            out.append(moment("dry", *phrases[i], why="Goes dry just before the gap, so what follows feels bigger."))
            out = [m for m in out if not (m["kind"] == "bloom" and m["end"] == round(phrases[i][1], 2))]
    return sorted(out, key=lambda m: m["start"])


def moment(kind, start, end, why="", db=None):
    return {"kind": kind, "start": round(start, 2), "end": round(end, 2), "on": True, "db": MOMENTS[kind]["db"] if db is None else db, "why": why}


# ---------------------------------------------------------------- sound
def _wave(gain_db, n):
    """A line of dB values on the 10 ms grid as a factor for every sample."""
    at = np.arange(len(gain_db)) * HOP + HOP / 2
    return 10 ** (np.interp(np.arange(n), at, gain_db) / 20)


def _sos(x, hz, kind, order=2, both=False):
    return (sosfiltfilt if both else sosfilt)(butter(order, hz, kind, fs=SR, output="sos"), x, axis=0)


def _eq(x, hz, db, q=.7, shelf=None):
    """A bell, or a low or high shelf (the usual cookbook filters)."""
    a, w = 10 ** (db / 40), 2 * np.pi * hz / SR
    c, s = np.cos(w), np.sin(w) / (2 * q)
    if shelf is None:
        num, den = [1 + s * a, -2 * c, 1 - s * a], [1 + s / a, -2 * c, 1 - s / a]
    else:
        k, r = (c if shelf == "low" else -c), 2 * np.sqrt(a) * s
        num = [a * (a + 1 - (a - 1) * k + r), (2 if shelf == "low" else -2) * a * (a - 1 - (a + 1) * k), a * (a + 1 - (a - 1) * k - r)]
        den = [a + 1 + (a - 1) * k + r, (-2 if shelf == "low" else 2) * (a - 1 + (a + 1) * k), a + 1 + (a - 1) * k - r]
    return lfilter(np.array(num) / den[0], np.array(den) / den[0], x)


def _rms_sung(x, sung):
    p = audit._power(x)[:len(sung)]
    return float(np.sqrt(p[sung[:len(p)]].mean() + 1e-20))


def _same_level(x, before, sung):
    return x * (_rms_sung(before, sung) / max(_rms_sung(x, sung), 1e-9))


def _slow(level, sung, width):
    """The level of the singing over time (dB), smoothed over width frames and carried across the gaps."""
    around = lambda y: gaussian_filter1d(y, width, mode="constant")                     # noqa: E731
    share = around(sung.astype(float))
    known, at = share > .02, np.arange(len(sung))
    line = 10 * np.log10(np.maximum(around(np.where(sung, 10 ** (level / 10), 0))[known] / share[known], 1e-12))
    return np.interp(at, at[known], line)


def _keep_shape(x, before, sung, share=.9):
    """Compression works on words. This gives back most of the slower rise and fall it took from the song."""
    a, b = (_slow(audit._db(audit._power(y)[:len(sung)]), sung, 70) for y in (before, x))
    lost = a - b
    return x * _wave(np.clip(share * (lost - np.median(lost[sung])), -5, 5), len(x))


def _ride(p, amount, breaths_db):
    """Slow level moves in dB: loud stretches down, soft ones up, and breaths on their own."""
    gain = np.clip(-amount * _slow(p.level, p.sung, 35), -6, 6)
    breath = ~p.sung & ~p.hiss & (p.level > -45) & ~maximum_filter1d(p.sung.astype(int), 5).astype(bool)
    return gain + gaussian_filter1d(np.where(breath, breaths_db, 0.0), 2)


def _hiss_runs(p):
    return [(max(0, a - 1), min(len(p.hiss), b + 1)) for a, b in audit._runs(p.hiss, 3)]


def _hiss_levels(x, p, runs):
    """How loud each S sound is against the voice of the same recording."""
    high = audit._db(audit._power(_sos(x, [4500, 12000], "band", 4, True)))
    sung = audit._db(np.maximum(_rms_sung(x, p.sung) ** 2, 1e-14))
    return np.array([high[a:b].max() - sung for a, b in runs])


def _turn_down(x, runs, cuts, n):
    """Only the top of S sounds is turned down, so what is under them stays."""
    if not len(runs) or not np.any(cuts > .1):
        return x
    line = np.zeros(n)
    for (a, b), cut in zip(runs, cuts):
        line[a:b] = np.maximum(line[a:b], cut)
    hiss = _sos(x, 3800, "high", 2, True)
    return x - hiss * (1 - _wave(-uniform_filter1d(line, 3), len(x)))


def _thumps(x, p, f0):
    low = audit._db(audit._power(_sos(x, 90, "low", 4, True), .04)[:len(p.level)]) - p.usual
    deep = maximum_filter1d(((f0[:len(low)] > 0) & (f0[:len(low)] < 120)).astype(int), 5).astype(bool)
    hit = maximum_filter1d(((low > -14) & ~deep).astype(int), 5).astype(bool)
    if not hit.any():
        return x
    mask = 1 - _wave(np.where(gaussian_filter1d(hit.astype(float), 2) > .3, -60.0, 0.0), len(x))
    return x + (_sos(x, 160, "high", 4, True) - x) * mask


def _squeeze(x, sung, db, ratio, attack, release, at, step=44):
    """A compressor whose threshold is set by the wanted effect: it turns the singing down by about db at the loudness
    that `at` percent of it stays under."""
    level = 10 * np.log10(np.maximum(uniform_filter1d(x ** 2, 441), 0) + 1e-12)[::step]
    of = sung[np.minimum(np.arange(len(level)) * step // HOP, len(sung) - 1)]
    slope, knee = 1 - 1 / ratio, 6.0
    over = level - (np.percentile(level[of], at) - db / slope)
    bent = np.where(over < -knee / 2, 0, np.where(over > knee / 2, over, (over + knee / 2) ** 2 / (2 * knee)))
    want, gain, now = -slope * bent, np.empty(len(level)), 0.0
    down, up = np.exp(-step / (attack * SR)), np.exp(-step / (release * SR))
    for i, w in enumerate(want.tolist()):
        keep = down if w < now else up
        now = keep * now + (1 - keep) * w
        gain[i] = now
    return x * 10 ** (np.interp(np.arange(len(x)), np.arange(len(gain)) * step, gain) / 20)


def _catch(x, sung):
    """Holds back single peaks, such as a hard consonant that starts before the compressor has hold of it."""
    size = np.abs(x)
    top = 1.12 * np.percentile(size[:len(sung) * HOP].reshape(-1, HOP).max(1)[sung], 98)
    return x * uniform_filter1d(minimum_filter1d(np.minimum(1, top / np.maximum(size, 1e-9)), 265), 265)


def _warm(x, sung, amount):
    """Soft distortion of what lies under 6 kHz, worked out at four times the rate so it adds no false tones."""
    low = _sos(x, 6000, "low", 2, True)
    drive, lean = 1 + 6 * amount, .12
    hot = resample_poly(low / max(_rms_sung(low, sung), 1e-9) * .35 * drive, 4, 1)
    bent = resample_poly(np.tanh(hot + lean) - np.tanh(lean), 1, 4)[:len(x)]
    bent = _same_level(_sos(bent, 40, "high"), low, sung)
    return x + (bent - low) * min(1, .25 + 1.2 * amount)


def _rest(p, n, db):
    """1 between the lines, lower while the voice sings: for echo and reverb that make way."""
    sung, line, now = maximum_filter1d(p.sung.astype(int), 9), np.empty(len(p.sung)), 0.0
    for i, on in enumerate(sung.tolist()):
        now += (on - now) * (.35 if on else .06)
        line[i] = now
    return _wave(-db * np.r_[line, np.full(max(0, n // HOP + 1 - len(line)), 0.0)], n)


def _delays(x, seconds, repeats, n, dark=4500, back=.5, wide=0.0):
    """Repeats that get softer and darker, moving from side to side by wide."""
    out, tap, gap = np.zeros((n, 2)), _sos(x, 180, "high"), int(seconds * SR)
    for k in range(1, repeats + 1):
        tap = _sos(tap, max(1500, dark * .8 ** (k - 1)), "low")
        at = gap * k
        if at >= n:
            break
        size, angle = min(len(tap), n - at), (1 + wide * (-1) ** k) * np.pi / 4
        out[at:at + size] += (back ** (k - 1) * tap[:size])[:, None] * np.array([np.cos(angle), np.sin(angle)])
    return out


@lru_cache(8)
def _hall(seconds, bright, wait=.02, seed=7):
    """The sound of a room: noise that fades, the top sooner than the bottom, different on each side."""
    n = int(min(8, seconds * 1.25) * SR)
    rng, t = np.random.default_rng(seed), np.arange(n) / SR
    tail = np.zeros((n, 2))
    for low, high, share in ((200, 700, 1.1), (700, 2500, 1.0), (2500, 6000, .75), (6000, 15000, .5)):
        band = _sos(rng.standard_normal((n, 2)), [low, high], "band")
        tail += band * np.exp(-6.9 * t / (seconds * share))[:, None]
    tail = _sos(tail, min(bright, 18000), "low") * np.minimum(1, t / (.004 + .012 * min(1, seconds / 2)))[:, None]
    return np.vstack([np.zeros((int(wait * SR), 2)), tail / np.sqrt((tail ** 2).sum(0))])


def _in_room(x, room, n):
    with ThreadPoolExecutor(2) as pool:
        wet = np.stack(list(pool.map(lambda c: fftconvolve(x, room[:, c]), (0, 1))), 1)[:n]
    return np.pad(wet, ((0, n - len(wet)), (0, 0)))


def _set_loudness(wet, dry_rms, sung, db):
    """Loudness of an effect against the voice, over the time the voice sings."""
    level = np.sqrt((audit._power(wet)[:len(sung)][sung[:len(wet) // HOP]]).mean() + 1e-20)
    return wet * (dry_rms * 10 ** (db / 20) / max(level, 1e-9)) if level > 1e-8 else wet


def _fade(x, seconds=.02):
    m = min(len(x) // 2, int(seconds * SR))
    if m:
        ramp = np.linspace(0, 1, m)
        x = x.copy()
        x[:m] *= ramp
        x[-m:] *= ramp[::-1]
    return x


def _between(n, start, end, fade=.06):
    """1 inside a range, with soft edges."""
    at = np.arange(n) / SR
    return np.clip(np.minimum((at - start) / fade + 1, (end - at) / fade + 1), 0, 1)


def _throws(voice, moments, tempo, n):
    """Echo throws, reverb throws and reverse swells, on their own."""
    out, beat = np.zeros((n, 2)), 60 / tempo if tempo else .5
    for m in moments:
        if not m["on"] or m["kind"] not in ("echo", "bloom", "reverse"):
            continue
        a, b = int(m["start"] * SR), min(int(m["end"] * SR), len(voice))
        if b - a < SR // 20:
            continue
        g = 10 ** (m["db"] / 20)
        if m["kind"] == "echo":
            word = _fade(voice[max(a, b - int(max(.35, min(.8, beat)) * SR)):b])
            start, gap = b - len(word), max(beat * (.75 if beat > .4 else 1.5), .2)
            made = _delays(word, gap, 4, min(n - start, int((gap * 4 + 1) * SR)), 3800, .55, .5) * np.sqrt(2)
        elif m["kind"] == "bloom":
            word = _fade(voice[max(a, b - int(.6 * SR)):b])
            start = b - len(word)
            made = _in_room(word, _hall(3.5, 7000, .03, 11), min(n - start, int(4.5 * SR)))
            made *= np.sqrt((word ** 2).mean()) / max(np.sqrt((made[:SR] ** 2).mean() * 2), 1e-9) * np.sqrt(2)
        else:
            first, reach = _fade(voice[a:min(b, a + int(.5 * SR))]), int(np.clip(2 * beat, .6, 2) * SR)
            made = _in_room(first[::-1], _hall(2.2, 8000, 0, 13), reach + len(first))[len(first):][::-1]      # the tail of it turned round, ending where the word begins
            start = a - len(made)
            if start < 0:
                made, start = made[-start:], 0
            made = made * (np.linspace(0, 1, len(made)) ** 1.5)[:, None]
            made *= np.sqrt((first ** 2).mean()) / max(np.sqrt((made[-SR // 4:] ** 2).mean() * 2), 1e-9) * np.sqrt(2)
        size = min(len(made), n - start)
        out[start:start + size] += made[:size] * g
    return out


SPACE = ("echo", "room", "duck")


def voice_key(chain):
    """The same for two chains whose voice sounds the same before echo, reverb and throws are added."""
    c = tidy(chain)
    return repr([VERSION, [[k, {a: b for a, b in v.items() if a != "why"}] for k, v in c["steps"].items() if k not in SPACE],
                 [(m["start"], m["end"]) for m in c["moments"] if m["on"] and m["kind"] == "telephone"]])


def voice(audio, f0, chain):
    """The steps that work on the voice itself: what add_space() goes on from."""
    c, x = tidy(chain), np.asarray(audio, dtype=np.float64)
    f0 = np.asarray(f0, dtype=float)
    p, do = audit.Parts(x, f0), c["steps"]
    sung, n = p.sung, len(p.sung)
    runs = _hiss_runs(p)
    was = _hiss_levels(x, p, runs) if runs else np.zeros(0)
    start = x
    if do["lowcut"]["on"]:
        x = _thumps(x, p, f0)
        x = _sos(x, do["lowcut"]["hz"], "high", 4)
    if do["level"]["on"]:
        x = x * _wave(_ride(p, do["level"]["amount"], do["level"]["breaths_db"]), len(x))
    wanted = was
    if do["sibilants"]["on"] and len(runs):
        # The usual S comes down by the setting, sharper ones by more, soft ones by less.
        cut = np.where(was > -26, np.clip(do["sibilants"]["db"] * (1 + (was - np.median(was)) / 8), 0, 10), 0) if do["sibilants"]["db"] else np.zeros(len(runs))
        wanted = was - cut

    def smooth_s(y, limit=12):
        return _turn_down(y, runs, np.clip(_hiss_levels(y, p, runs) - wanted, 0, limit), n) if do["sibilants"]["on"] and len(runs) else y

    x = smooth_s(x)
    if do["presence"]["on"] and do["presence"]["db"]:
        vowels = np.pad(gaussian_filter1d(p.vowels.astype(float), 2), 1, mode="edge")
        x = x + (_eq(x, do["presence"]["hz"], do["presence"]["db"], 1.3) - x) * np.interp(np.arange(len(x)), (np.arange(len(vowels)) - .5) * HOP, vowels)
    prepared = _same_level(x, start, sung) if any(do[k]["on"] for k in REPAIRS) else x
    x = prepared
    if do["tone"]["on"]:
        x = _eq(x, 200, do["tone"]["body_db"], .7) if do["tone"]["body_db"] else x
        x = _eq(x, 7000, do["tone"]["bite_db"], .7) if do["tone"]["bite_db"] else x
        x = _eq(x, 11000, do["tone"]["air_db"], .7, "high") if do["tone"]["air_db"] else x
    if do["compress"]["on"] and do["compress"]["db"] > 0:
        half = do["compress"]["db"] / 2
        x = _keep_shape(_squeeze(_squeeze(x, sung, half, 4, .002, .06, 90), sung, half, 2.5, .02, .25, 60), x, sung)
    if do["colour"]["on"] and do["colour"]["amount"] > 0:
        x = _warm(x, sung, do["colour"]["amount"])
    if x is not prepared:
        x = smooth_s(x)                                 # what the steps above brought back up
    if do["compress"]["on"] or do["colour"]["on"]:
        x = _catch(x, sung)
    if do["band"]["on"]:
        x = _sos(_sos(x, do["band"]["low_hz"], "high", 4), do["band"]["high_hz"], "low", 4)
    for m in c["moments"]:
        if m["on"] and m["kind"] == "telephone" and m["start"] * SR < len(x):
            a, b = max(0, int((m["start"] - .5) * SR)), min(len(x), int((m["end"] + .5) * SR))
            line = _sos(_sos(x[a:b], 320, "high", 4), 3400, "low", 4)
            bent = _sos(np.tanh(3 * line / max(np.sqrt((line ** 2).mean()), 1e-9) * .3), [320, 3600], "band", 2)      # the distortion makes new lows and highs
            bent *= np.sqrt((x[a:b] ** 2).mean() / max((bent ** 2).mean(), 1e-12)) * .9
            mask = _between(len(x), m["start"], m["end"], .03)[a:b]
            x = np.r_[x[:a], x[a:b] * (1 - mask) + bent * mask, x[b:]]
    if any(do[k]["on"] for k in ("tone", "compress", "colour", "band")):
        x = _same_level(x, prepared, sung)
    if do["forward"]["on"]:
        x = x * 10 ** (do["forward"]["db"] / 20)
    return {"parts": p, "prepared": prepared * min(1, 10 ** ((CEILING_DB - measure.true_peak(prepared)) / 20)), "voice": x,
            "send": _turn_down(x, runs, np.full(len(runs), 6.0), n)}                    # softer S sounds go into the space than stay in the voice


def render(audio, f0, chain, tempo=None, made=None):
    """{"prepared", "dry", "space", "moments", "finished", "gain_db"} for a mono vocal and its pitch track (Hz, 100 a second).
    All parts start with the take. All but prepared have the length of the longest tail. made: what voice() gave earlier."""
    c, made = tidy(chain), made or voice(audio, f0, chain)
    do, p, x, send, prepared = c["steps"], made["parts"], made["voice"], made["send"], made["prepared"]
    sung = p.sung
    dry_rms = _rms_sung(x, sung)
    tail = 0.0
    if do["echo"]["on"]:
        tail = max(tail, seconds_of(do["echo"], tempo) * do["echo"]["repeats"] + .3)
    if do["room"]["on"]:
        tail = max(tail, min(6, do["room"]["seconds"] * 1.1))
    if any(m["on"] and m["kind"] in ("echo", "bloom") and m["end"] > len(x) / SR - 5 for m in c["moments"]):
        tail = max(tail, 4.5)
    long = len(x) + int(tail * SR)
    space = np.zeros((long, 2))
    if do["echo"]["on"]:
        e = do["echo"]
        space += _set_loudness(_delays(send, seconds_of(e, tempo), e["repeats"], long, wide=0 if e["repeats"] == 1 else .4), dry_rms, sung, e["db"])
    if do["room"]["on"]:
        r = do["room"]
        space += _set_loudness(_in_room(_sos(send, 200, "high"), _hall(r["seconds"], r["bright_hz"], .015 + .015 * min(2, r["seconds"])), long), dry_rms, sung, r["db"])
    rest = _rest(p, long, do["duck"]["db"])[:, None] if do["duck"]["on"] and do["duck"]["db"] else 1.0
    space = space * rest
    for m in c["moments"]:
        if m["on"] and m["kind"] == "dry":
            space *= (1 - _between(long, m["start"], m["end"]))[:, None]
    moments = _throws(send, c["moments"], tempo, long) * _rest(p, long, 8)[:, None]
    dry = np.repeat(np.pad(x, (0, long - len(x)))[:, None], 2, 1)
    finished = dry + space + moments
    peak = measure.true_peak(finished)
    turn = min(0.0, CEILING_DB - peak)
    g = 10 ** (turn / 20)
    return {"prepared": prepared, "dry": dry * g, "space": space * g, "moments": moments * g, "finished": finished * g,
            "gain_db": round(turn, 1)}


# ---------------------------------------------------------------- after
def check(before, after, parts):
    """What the chain did, in numbers, and signs of too much of it. before and after come from audit.read()."""
    warn = []
    more = lambda key: after[key] - before[key] if None not in (after[key], before[key]) else 0        # noqa: E731
    if more("s_usual_db") > .7:
        warn.append(f"S sounds are {more('s_usual_db'):.1f} dB louder than before. Turn on S sounds, or use less air, bite or compression.")
    if more("s_usual_db") < -9:
        warn.append("S sounds came down a lot. Listen for a lisp.")
    if more("between_phrases_db") > 6:
        warn.append(f"Breaths and room between the lines came up by {more('between_phrases_db'):.0f} dB. Use less compression, or turn breaths down.")
    if after["phrase_spread_db"] is not None and after["phrase_spread_db"] < .3 and (before["phrase_spread_db"] or 0) > .8:
        warn.append("Every line is now almost equally loud, which can sound flat. Use less level or compression.")
    if more("crest_db") < -4:
        warn.append("Peaks shrank by more than 4 dB. Listen for a squashed sound.")
    dry, wet = parts["dry"], parts["space"]
    voice, around = np.sqrt((dry ** 2).mean()), np.sqrt((wet ** 2).mean())
    under = 20 * np.log10(max(around, 1e-9) / max(voice, 1e-9))
    if under > -9:
        warn.append("There is a lot of echo and reverb. The words may drown in the song.")
    stereo = audit._stereo(parts["finished"])
    if stereo and stereo["lost_in_mono_db"] > 1.5:
        warn.append(f"{stereo['lost_in_mono_db']} dB is lost on a single speaker.")
    keep = ("s_usual_db", "phrase_spread_db", "between_phrases_db", "crest_db")
    return {"warnings": warn, "before": {k: before[k] for k in keep} | {"presence_db": before["tone_db"]["presence_2k5_4k5"]},
            "after": {k: after[k] for k in keep} | {"presence_db": after["tone_db"]["presence_2k5_4k5"]}, "space_db": round(float(max(-99, under)), 1)}


def differs(a, b):
    """The settings that are not the same in two chains, as step.setting."""
    a, b = tidy(a)["steps"], tidy(b)["steps"]
    return [f"{s}.{k}" for s in STEPS for k in ("on", *STEPS[s]) if a[s][k] != b[s][k]]


def change(chain, settings):
    """A copy with settings such as {"presence.db": 3, "echo.on": False}. Changing a setting turns its step on."""
    out = copy.deepcopy(tidy(chain))
    for name, value in settings.items():
        step, _, key = name.partition(".")
        if step not in STEPS or key not in ("on", *STEPS[step]):
            raise ValueError(f"There is no setting {name}. Settings: " + ", ".join(f"{s}.{k}" for s in STEPS for k in ("on", *STEPS[s])) + ".")
        if key != "on" and f"{step}.on" not in settings:
            out["steps"][step]["on"] = True
        out["steps"][step][key] = value
        out["steps"][step]["why"] = ""
    return tidy(out)


# ---------------------------------------------------------------- the same thing in FL Studio
def card(chain, reading, tempo=None, title="", balance=None):
    """The chain written out for FL Studio's own effects, as text."""
    c = tidy(chain)["steps"]
    out = [f"VOCAL CHAIN{': ' + title if title else ''}", "", "Starting points for FL Studio's own effects, top to bottom on the vocal's mixer track.",
           "They will not sound exactly like VocalFix: its effects work differently, and some see the notes. Trust your ears.",
           "Use this on the PREPARED file, which already has the low cut, even level, S sounds and presence done.", ""]
    if tempo:
        out += [f"Tempo: {tempo:g} BPM. A quarter note is {60000 / tempo:.0f} ms, a dotted eighth {45000 / tempo:.0f} ms, an eighth {30000 / tempo:.0f} ms.", ""]
    k = 0

    def slot(name, *lines):
        nonlocal k
        k += 1
        out.extend([f"{k}. {name}", *(f"   - {x}" for x in lines), ""])
    t = c["tone"]
    if t["on"] and (t["body_db"] or t["bite_db"] or t["air_db"]):
        slot("Fruity Parametric EQ 2", *[x for x in (t["body_db"] and f"Bell at 200 Hz, wide, {t['body_db']:+g} dB", t["bite_db"] and f"Bell at 7 kHz, wide, {t['bite_db']:+g} dB",
                                                     t["air_db"] and f"High shelf from 11 kHz, {t['air_db']:+g} dB") if x])
    if c["compress"]["on"] and c["compress"]["db"]:
        half = c["compress"]["db"] / 2
        slot("Fruity Compressor (quick)", "Ratio 4:1, attack 2 ms, release 60 ms", f"Lower the threshold until loud words turn down by about {half:.1f} dB")
        slot("Fruity Compressor (slow)", "Ratio 2.5:1, attack 20 ms, release 250 ms", f"Lower the threshold until most of the singing turns down by about {half:.1f} dB")
    if c["colour"]["on"] and c["colour"]["amount"]:
        slot("Fruity WaveShaper, or Fruity Blood Overdrive used lightly", f"Mix level about {min(100, round((.25 + 1.2 * c['colour']['amount']) * 100))}%", "Keep it off the S sounds: distort only below 6 kHz if you can")
    if c["band"]["on"]:
        slot("Fruity Parametric EQ 2", f"High pass at {c['band']['low_hz']} Hz and low pass at {c['band']['high_hz']} Hz, both steep")
    if c["sibilants"]["on"]:
        slot("Maximus as a de-esser", "Only the HIGH band, from about 4 kHz", "1 to 3 dB on S sounds, for what the steps above bring back up")
    sends = []
    if c["echo"]["on"]:
        e, time = c["echo"], seconds_of(c["echo"], tempo) * 1000
        note = f" ({e['note']})" if tempo and NOTES[e["note"]] else ""
        times = "one repeat, feedback 0" if e["repeats"] == 1 else f"about {e['repeats']} repeats"
        sends.append(("Send: Fruity Delay 3", f"Time {time:.0f} ms{note}, {times}, low pass near 4.5 kHz, 100% wet", f"About {-e['db']:g} dB under the voice"))
    if c["room"]["on"]:
        r = c["room"]
        sends.append(("Send: Fruity Reeverb 2, or LuxeVerb", f"Decay {r['seconds']:g} s, low cut 200 Hz, high cut {r['bright_hz'] / 1000:g} kHz, 100% wet, no dry", f"About {-r['db']:g} dB under the voice"))
    for name, *lines in sends:
        slot(name, *lines)
    if sends and c["duck"]["on"] and c["duck"]["db"]:
        slot("On both sends: Fruity Limiter in COMP mode, with the vocal as sidechain", f"Turn the send down by about {c['duck']['db']:g} dB while you sing")
    done = [f"low cut at {c['lowcut']['hz']} Hz" if c["lowcut"]["on"] else "", f"level evened out by {c['level']['amount']:.0%}" if c["level"]["on"] else "",
            f"S sounds down {c['sibilants']['db']:g} dB" if c["sibilants"]["on"] and c["sibilants"]["db"] else "",
            f"presence {c['presence']['db']:+g} dB near {c['presence']['hz'] / 1000:g} kHz, vowels only" if c["presence"]["on"] and c["presence"]["db"] else ""]
    out += ["ALREADY IN THE PREPARED FILE", *(f"- {x}" for x in done if x), ""]
    if on := [m for m in chain.get("moments", []) if m["on"]]:
        out += ["MOMENTS", *(f"- {audit.clock(m['start'] if MOMENTS[m['kind']]['at'] != 'end' else m['end'])}  {MOMENTS[m['kind']]['title']}" for m in on), ""]
    if balance is not None:
        out += ["LEVEL", f"- You listened with the vocal {balance:g} dB over the beat while singing. Released pop averages about 2.7.", ""]
    return "\n".join(out)
