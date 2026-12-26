"""VocalFix from the command line: everything the editor does to a recording, without a window.

    vocalfix inspect take.wav --reference singer.wav      what is wrong with it
    vocalfix tune take.wav --reference singer.wav         fix it in one go
    vocalfix open take.wav                                or work on a saved session, step by step

Commands work on the same sessions as the app, through the same engine (vocalfix/app/server.py). Every change can be
taken back with undo, and --try FILE writes what a change would sound like without keeping it.
"""
import argparse
import contextlib
import json
import os
import sys
import warnings
from pathlib import Path

MAC_DATA = Path.home() / "Library/Application Support/VocalFix"


class Problem(Exception):
    """Something the person can put right. Shown without a traceback."""


# ---------------------------------------------------------------- reading arguments
def span(text):
    a, _, b = text.replace(":", "-").partition("-")
    try:
        a, b = float(a), float(b)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a range. Use seconds, such as 1.2-3.4.") from None
    if b <= a:
        raise argparse.ArgumentTypeError(f"{text} ends before it starts.")
    return a, b


def pair(text):
    a, sep, b = text.partition("=")
    if not sep or not a.strip() or not b.strip():
        raise argparse.ArgumentTypeError(f"{text} should look like name=value.")
    return a.strip(), b.strip()


def setting(text):
    """name=value, or only the name (to reset it)."""
    return pair(text) if "=" in text else (text, None)


def numbers(text):
    try:
        return [float(x) for x in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} should be numbers with commas between them.") from None


def share(text):
    """80%, 0.8 or 80."""
    try:
        value = float(text.rstrip("%"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a number.") from None
    value = value / 100 if text.endswith("%") or value > 3 else value
    if not 0 <= value <= 1:
        raise argparse.ArgumentTypeError(f"{text} should be from 0 to 100%.")
    return value


def _where(p, needed=False):
    g = p.add_argument_group("which notes (all of them if you don't say)" if not needed else "which part")
    g.add_argument("--notes", help="note numbers from `vocalfix notes`, such as 3,5-8")
    g.add_argument("--range", type=span, metavar="A-B", help="seconds, such as 1.2-3.4")
    g.add_argument("--track", help="another track of the song by name, or all")


def _keep(p):
    p.add_argument("--try", dest="attempt", metavar="FILE", type=Path, help="write what this would sound like, and change nothing")


def _pitch_options(p, strength=None):
    p.add_argument("--strength", type=share, default=strength, help=f"how far to go (normally {strength:.0%}".replace("%", "%%") + ("" if strength == 1 else ", and 100%% with --set") + ")")
    p.add_argument("--renderer", choices=["hifigan", "td-psola"], default="hifigan")
    p.add_argument("--humanize", type=float, default=1.0, help="how much natural movement to keep, 0 to 1.5")
    p.add_argument("--vibrato", type=float, default=1.0, help="your own vibrato, 0 to 1.5")
    p.add_argument("--drift", type=float, default=1.0, help="keep slow drift inside notes, 0 to 1")
    p.add_argument("--entry", type=float, default=1.0, help="keep the scoop into notes, 0 to 1")
    p.add_argument("--exit", type=float, default=1.0, help="keep the fall at the end of notes, 0 to 1")
    p.add_argument("--glide", type=float, default=90, metavar="MS", help="how slowly the fix moves between notes")
    p.add_argument("--land", action="store_true", help="settle sooner on notes that land late")


def parser():
    top = argparse.ArgumentParser(prog="vocalfix", description="Tune, time and shape a vocal without opening the editor.")
    top.add_argument("--json", action="store_true", help="print JSON")
    top.add_argument("--mac-app", action="store_true", help="use the Mac app's sessions instead of the browser version's")
    sub = top.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, text, session=True):
        p = sub.add_parser(name, help=text, description=text.replace("%%", "%"))
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        p.add_argument("--mac-app", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        if session:
            p.add_argument("session", help="session id, title, or last")
        return p

    # files in, files out
    p = add("inspect", "Report what a vocal needs. Changes nothing.", False)
    p.add_argument("take", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--backing", type=Path)
    p = add("tune", "Tune a vocal in one go: timing, levels, pitch, export and a before/after check.", False)
    p.add_argument("take", type=Path, nargs="?")
    p.add_argument("--stage", help="tune the takes on this stage instead of a file. Each result is a version the singer listens to and may keep")
    p.add_argument("--takes", help="with --stage: only these takes, such as 1,3")
    p.add_argument("--label", help="with --stage: a short name for the version, such as \"Softer\" (the style if you don't say)")
    p.add_argument("--note", help="with --stage: one line for the singer about what is different")
    p.add_argument("--reference", type=Path, help="the original singer's vocal, without the band")
    p.add_argument("--separate-reference", action="store_true", help="the reference is a full song: extract its vocal first")
    p.add_argument("--melody", type=Path, help="the written notes: a MIDI file, or CSV rows of start, end, note")
    p.add_argument("--melody-start", type=float, default=0.0, metavar="S", help="where the melody file's start falls in the take")
    p.add_argument("--backing", type=Path, help="for the tempo and the mix; it should start with the take")
    p.add_argument("--key", help='such as "F minor"')
    p.add_argument("--key-change", type=pair, action="append", metavar="S=KEY", help='another key from S seconds on, such as "39.2=C minor", more than once if you like')
    p.add_argument("--tempo", type=float)
    p.add_argument("--bar1", type=float, default=0.0, metavar="S", help="where bar 1 starts")
    p.add_argument("--meter", type=int, default=4)
    p.add_argument("--chords", help='one bar between each |, such as "Fm | G# | C#maj7 | A#m"')
    p.add_argument("--range", type=span, metavar="A-B", help="tune only this part")
    p.add_argument("--keep", type=span, action="append", metavar="A-B", help="leave this part as it was sung, more than once if you like")
    p.add_argument("--style", choices=list(STYLES), default="polished", help="how it should sound: natural keeps most of the performance, "
                   "polished is clean, tight is a modern pop sound, robotic is audible auto-tune. The options below change one part of it")
    p.add_argument("--match", choices=["curve", "notes", "steps"], help="with a reference: curve follows its whole pitch line, "
                   "steps puts each note on the reference's semitone, notes shifts phrases toward it more loosely")
    p.add_argument("--pitch", type=share, help="how close to get to the right pitch")
    p.add_argument("--timing", type=share, help="how close to get to the reference, the melody or the beat")
    p.add_argument("--level", type=share, help="how much to even out loud and quiet notes")
    p.add_argument("--humanize", type=float, help="how much of your own small pitch movement to keep, 0 to 1.5 (not with --match curve)")
    p.add_argument("--vibrato", type=float, help="your own vibrato, 0 to 1.5 (not with --match curve)")
    p.add_argument("--drift", type=float, help="how much slow drift inside notes to keep, 0 to 1 (without a reference)")
    p.add_argument("--glide", type=float, metavar="MS", help="how slowly pitch moves between notes")
    p.add_argument("--division", type=int, help="without a reference: grid lines per beat for --timing (2 for 8ths, 4 for 16ths; chosen from how fast the singing is)")
    p.add_argument("--fit-tempo", type=float, metavar="BPM", help="stretch the finished vocal from --tempo to this tempo; --backing is then at the new tempo")
    p.add_argument("--renderer", choices=["hifigan", "td-psola"], default="hifigan")
    p.add_argument("--separate-starts", action="store_true", help="the files don't share a start: keep the take's own offset")
    p.add_argument("--out", type=Path, help="folder for the results (made next to the take if you don't say)")
    p.add_argument("--title", help="a name for the session")
    p.add_argument("--trial", action="store_true", help="only write the results: no session is kept. For comparing settings")
    p.add_argument("--no-mix", action="store_true", help="with a backing: don't write mixes")
    p.add_argument("--force", action="store_true", help="go on even if the reference looks like another song")
    p = add("check", "Compare a vocal before and after: timing, pitch, clicks, gaps, roughness and level.", False)
    p.add_argument("before", type=Path)
    p.add_argument("after", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--range", type=span, metavar="A-B", help="measure timing and pitch only here")
    p = add("audit", "Check a vocal, alone or in its mix, the way a mixing engineer would, and suggest what to change. Changes nothing.", False)
    p.add_argument("vocal", type=Path, help="the vocal on its own, dry or with its effects; or a finished song, with --separate")
    p.add_argument("--separate", action="store_true", help="the file is a finished song: take the vocal out of it first")
    p.add_argument("--backing", type=Path, help="the music without the vocal, starting at the same moment and at the level it is mixed at")
    p.add_argument("--reference", type=Path, action="append", help="a vocal you like the sound of, more than once if you like")
    p.add_argument("--separate-reference", action="store_true", help="the references are finished songs: take their vocals out first")
    p.add_argument("--before", type=Path, help="the same vocal before your last changes, to see what they did")
    p.add_argument("--matched", type=Path, metavar="WAV", help="also save the vocal at the loudness of --before, for a fair comparison")
    p.add_argument("--split", type=Path, metavar="FOLDER", help="with --separate, also save the vocal and the music it found")
    p.add_argument("--picture", type=Path, metavar="PNG", help="draw tone, level and balance")
    p = add("mix", "Mix a finished vocal over a backing track.", False)
    p.add_argument("vocal", type=Path)
    p.add_argument("backing", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--reference", type=Path, help="lay this quietly under the vocal")
    p.add_argument("--vocal-db", type=float, default=5.0, help="how much louder the vocal is than the backing")
    p.add_argument("--reference-db", type=float, default=-11.0, help="the reference's level against the vocal")
    p.add_argument("--reverb", type=float, default=1.0, help="0 for none, 1 for a small room")
    p.add_argument("--loudness", type=float, default=-14.0, metavar="LUFS")

    # takes to choose from
    p = add("stage", "Put takes of the same part side by side in the app, for the singer to compare.", False)
    p.add_argument("files", type=Path, nargs="+", metavar="TAKE")
    p.add_argument("--reference", type=Path, help="the original singer's vocal, for all takes")
    p.add_argument("--separate-reference", action="store_true", help="the reference is a full song: extract its vocal first")
    p.add_argument("--backing", type=Path)
    p.add_argument("--title")
    p.add_argument("--to", metavar="STAGE", help="add the takes to this stage instead of a new one")
    p = add("takes", "What is on a stage: takes, versions, how far off each is, and which one the singer kept.", False)
    p.add_argument("stage", nargs="?", default="last", help="stage id, title, or last (the newest)")
    p.add_argument("--list", action="store_true", help="list the stages instead")
    p.add_argument("--show", action="store_true", help="open the stage in the browser, if VocalFix is running")
    p.add_argument("--key", help='set the song\'s key for every take, such as "F minor", or auto for the best fit')
    p.add_argument("--discard", metavar="VERSION", help="remove a version by its id. Kept ones stay")
    p = add("draft", "Copy a version on a stage, to change the copy and keep the one the singer has heard.")
    p.add_argument("--label", required=True, help="a short name for the new version")
    p.add_argument("--note", help="one line for the singer about what is different")

    # sessions
    p = add("open", "Analyse a recording and save it as a session.", False)
    p.add_argument("take", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--separate-reference", action="store_true")
    p.add_argument("--backing", type=Path)
    p.add_argument("--as", dest="source", choices=["vocal", "percussion", "mix"], default="vocal")
    p.add_argument("--title")
    add("sessions", "List saved sessions.", False)
    add("status", "What a session holds: files, key, tempo, issues, fixes and tracks.")
    p = add("rename", "Give a session a title.")
    p.add_argument("title")
    p = add("pack", "Save a session, with all its tracks, as one file.")
    p.add_argument("out", type=Path)
    p = add("unpack", "Add a session from such a file.", False)
    p.add_argument("file", type=Path)
    p = add("replace-take", "Swap in another version of the same recording, such as a cleaned one, and keep the fixes.")
    p.add_argument("take", type=Path)
    p = add("backing", "Set or remove the backing track.")
    p.add_argument("file", type=Path, nargs="?")
    p.add_argument("--remove", action="store_true")

    # listening with numbers
    p = add("notes", "List the notes, with their numbers.")
    _where(p)
    p = add("issues", "List the issues VocalFix found.")
    p.add_argument("--range", type=span, metavar="A-B")
    p = add("review", "Render the accepted fixes and list spots worth a listen.")
    p.add_argument("--out", type=Path, help="also write the audio")
    p = add("picture", "Draw the pitch of the take, the result and the reference over time, as a PNG.")
    p.add_argument("out", type=Path)
    p.add_argument("--range", type=span, metavar="A-B")
    p = add("lyrics", "Find when each word is sung, and suggest timing against the reference.")
    p.add_argument("file", type=Path)
    p.add_argument("--language", choices=["auto", "en", "hi"], default="auto")
    p.add_argument("--apply", help="suggestion numbers to use, such as 1,3, or all")
    _keep(p)

    # the song
    p = add("key", "Show or set the key, scale and tuning.")
    p.add_argument("name", nargs="?", help='such as "F minor", "Bb dorian" or chromatic')
    p.add_argument("--from", dest="start", type=float, metavar="S", help="change key from here on")
    p.add_argument("--drop", type=float, metavar="S", help="remove the key change that starts here")
    p.add_argument("--steps", type=numbers, help="a scale of your own: semitones above the tonic")
    p.add_argument("--temperament", choices=["equal", "just", "pythagorean", "custom"], default="equal")
    p.add_argument("--cents", type=numbers, help="custom temperament: 12 offsets from the tonic up")
    p.add_argument("--stretch", type=numbers, help="stretch tuning: 9 octave offsets, A0 to A8")
    p.add_argument("--a4", type=float, help="concert pitch in Hz")
    p.add_argument("--reset", action="store_true", help="back to the detected key")
    p = add("song", "Show or set the tempo, bars and chords.")
    p.add_argument("--tempo", type=float)
    p.add_argument("--bar1", type=float, metavar="S")
    p.add_argument("--meter", type=int)
    p.add_argument("--changes", help='tempo changes by bar, such as "9: 98, 17: ~105" (~ gets there gradually)')
    p.add_argument("--tempo-map", type=Path, help="read tempo and meter from a MIDI file")
    p.add_argument("--from-backing", action="store_true", help="follow the backing's beats")
    p.add_argument("--downbeat", type=int, help="which of the backing's first beats starts bar 1")
    p.add_argument("--off", action="store_true", help="no bars or beats")
    p.add_argument("--chords", help='"Fm | G# | C#maj7 | A#m", or none')
    p.add_argument("--find-chords", action="store_true", help="work the chords out from the backing and save them")
    p.add_argument("--stretch-vocals", action="store_true", help="also fit the vocals to the new tempo")
    p = add("detection", "Show or set what counts as an issue, a sibilant or a breath.")
    p.add_argument("settings", nargs="*", type=pair, help="off_pitch, shaky, drift, late, sibilants or breaths =value")
    p.add_argument("--reset", action="store_true")
    p = add("sound", "Mark a stretch as a sibilant or breath, or as neither.")
    p.add_argument("kind", choices=["sibilant", "breath", "none", "auto"])
    p.add_argument("--range", type=span, required=True, metavar="A-B")
    p = add("protect", "Keep a phrase as sung: batch fixes leave it alone.")
    p.add_argument("--range", type=span, required=True, metavar="A-B")
    p.add_argument("--remove", action="store_true")

    # pitch
    p = add("fix", "Fix the pitch of issues, a range or chosen notes.")
    p.add_argument("--issue", action="append", help="an issue id, more than once if you like")
    p.add_argument("--all", action="store_true", help="every open issue, each phrase as its own fix")
    p.add_argument("--range", type=span, metavar="A-B")
    p.add_argument("--set", action="append", type=pair, metavar="NOTE=PITCH", help="move a note to a pitch, such as 12=G#3 or 12=G#3+15")
    p.add_argument("--to", choices=["key", "reference", "curve"], help="the key, the reference's notes, or its whole pitch line")
    p.add_argument("--ease", action="append", type=pair, metavar="A-B=STRENGTH", help="a softer spot inside the fix, such as 1.2-1.3=40%%")
    p.add_argument("--move", action="append", type=pair, metavar="FROM=TO", help="also move the sound at FROM seconds to TO")
    p.add_argument("--track")
    _pitch_options(p, 0.8)
    p.set_defaults(strength=None)
    _keep(p)
    p = add("correct-pitch", "Center many notes at once (Correct Pitch).")
    _where(p)
    p.add_argument("--grid", choices=["chromatic", "key", "chord"], default="key")
    p.add_argument("--tuning", choices=["a440", "take"], default="a440")
    p.add_argument("--include-edited", action="store_true")
    p.add_argument("--prioritize", action="store_true", help="correct bigger errors more")
    _pitch_options(p, 0.8)
    _keep(p)
    p = add("draw", "Follow a pitch line of your own.")
    p.add_argument("line", help='seconds:pitch points, such as "1.2:G3, 1.4:G#3, 1.9:G#3-20"')
    _pitch_options(p, 1.0)
    _keep(p)
    p = add("transpose", "Move everything in a percussion or mixed recording by semitones.")
    p.add_argument("semitones", type=float)
    p.add_argument("--range", type=span, metavar="A-B")
    _keep(p)

    # time
    p = add("timing", "Move sounds inside a phrase. The ends of the range hold still.")
    p.add_argument("--range", type=span, required=True, metavar="A-B")
    p.add_argument("--move", action="append", type=pair, required=True, metavar="FROM=TO")
    p.add_argument("--amount", type=share, default=1.0)
    _keep(p)
    p = add("quantize", "Move notes toward the beat, the reference or another track.")
    _where(p)
    p.add_argument("--grid", choices=["beats", "tempo", "reference", "track"], default="beats")
    p.add_argument("--follow", help="grid track: the track's name")
    p.add_argument("--division", type=int, default=2, help="grid lines per beat")
    p.add_argument("--tempo", type=float, default=120)
    p.add_argument("--first-beat", type=float, default=0)
    p.add_argument("--strength", type=share, default=0.7)
    _keep(p)
    p = add("length", "Make the take longer or shorter. Notes, fixes and chords move along.")
    p.add_argument("change", choices=["insert", "remove", "room", "undo"])
    p.add_argument("--at", type=float, metavar="S")
    p.add_argument("--range", type=span, metavar="A-B", help="remove: the part to take out")
    p.add_argument("--seconds", type=float)
    p.add_argument("--beats", type=float)
    p.add_argument("--this-track", action="store_true")

    # notes
    p = add("shape", "Set how notes are sung: vibrato, drift, gain, fades, formant, timing, EQ and more.")
    p.add_argument("settings", nargs="*", type=setting, help="setting=value, such as vibrato=0.5 gain_db=-3 mute=true")
    _where(p)
    p.add_argument("--reset", action="store_true", help="back to as sung (only the settings you name, if you name any)")
    p.add_argument("--list", action="store_true", help="list the settings and their ranges")
    _keep(p)
    p = add("tone", "EQ or overtones for chosen notes. Without options, shows how they sound next to the others.")
    _where(p)
    p.add_argument("--preset", choices=[name for kind in TONES.values() for name in kind])
    p.add_argument("--match", action="store_true", help="bring these notes closer to the track's other notes")
    p.add_argument("--eq", type=numbers, help="8 dB values: 80, 160, 320, 640, 1.25k, 2.5k, 5k, 10k")
    p.add_argument("--overtones", type=numbers, help="9 dB values: the fundamental and up")
    _keep(p)
    p = add("level", "Even out loud and quiet notes.")
    _where(p)
    p.add_argument("--quiet", type=share, default=0.5, help="how much to raise quiet notes")
    p.add_argument("--loud", type=share, default=0.5, help="how much to lower loud ones")
    _keep(p)
    p = add("balance", "Set the level of sibilants and breaths.")
    _where(p)
    p.add_argument("--sibilants", type=float, metavar="DB")
    p.add_argument("--breaths", type=float, metavar="DB")
    _keep(p)
    p = add("chain", "Versions of the finished vocal: repairs, tone, compression, echo and reverb, fitted to a feeling and to this voice. Without options, shows what there is.")
    p.add_argument("--vibe", metavar="NAME", help="make a version: clean, airy, warm, intimate, melancholy, dreamy, energetic, 'in your face', background or lo-fi")
    p.add_argument("--amount", type=share, metavar="N%%", help="how much of the feeling, 0 to 100%% (normally 60%%)")
    p.add_argument("--from", dest="source", metavar="VERSION", help="make a version from this one instead")
    p.add_argument("--set", dest="settings", type=pair, action="append", metavar="STEP.SETTING=VALUE", help="such as presence.db=3 or echo.on=no, more than once if you like")
    p.add_argument("--moment", type=pair, action="append", metavar="KIND=WHERE", help="echo, bloom, reverse, telephone or dry, at a line number or at seconds, such as echo=7 or dry=41.2-44")
    p.add_argument("--ideas", action="store_true", help="add moments that would fit the gaps")
    p.add_argument("--label", help="what the singer sees it called")
    p.add_argument("--note", help="one short line about what is different")
    p.add_argument("--version", metavar="VERSION", help="show every setting of this version, or the one to export")
    p.add_argument("--discard", metavar="VERSION")
    p.add_argument("--export", type=Path, metavar="FOLDER", help="with --version: write the parts and the settings for FL Studio")
    p = add("vary", "Small random differences, so a copied double doesn't sound like a copy.")
    _where(p)
    p.add_argument("--cents", type=float, default=8)
    p.add_argument("--ms", type=float, default=12)
    _keep(p)
    p = add("harmonize", "Set notes to an interval from another track, within the key.")
    _where(p)
    p.add_argument("--follow", required=True, help="the track to sing against")
    p.add_argument("--steps", type=int, default=2, help="scale steps: 2 is a third above, -2 a third below, 7 an octave")
    _keep(p)
    p = add("tune-hits", "Tune toms, kicks and 808s to a note.")
    _where(p)
    p.add_argument("--to", help="a note name such as F, or nothing for the nearest semitone")
    _keep(p)
    p = add("note", "Correct how the take was split into notes.")
    p.add_argument("change", choices=["split", "trill", "merge", "start", "end", "octave", "glide", "onset", "reset"])
    p.add_argument("--notes")
    p.add_argument("--at", type=float, metavar="S")
    p.add_argument("--value", type=float, help="octave: how many; glide: ms")
    p = add("copy", "Copy a part of the take somewhere else, over what was there.")
    p.add_argument("--range", type=span, metavar="A-B")
    p.add_argument("--notes")
    p.add_argument("--to", type=float, required=True, metavar="S")
    p.add_argument("--pitch", type=float, default=0, metavar="SEMITONES")
    _keep(p)

    # fixes
    add("fixes", "List the accepted fixes.")
    p = add("change", "Change a fix's settings, such as strength=60%% engine=td-psola.")
    p.add_argument("fix", help="a fix id, or all for every pitch fix")
    p.add_argument("settings", nargs="*", type=pair)
    _keep(p)
    p = add("remove", "Remove fixes.")
    p.add_argument("fix", nargs="+", help="fix ids, or all")
    p = add("undo", "Take back the last change made from the command line.")
    p.add_argument("--force", action="store_true", help="even if the session was changed elsewhere since")

    # tracks
    p = add("tracks", "List the song's tracks, or add, mix and remove them.")
    p.add_argument("--add", type=Path, metavar="FILE", help="add another recording of the song")
    p.add_argument("--no-line-up", action="store_true", help="don't shift the added file to match the lead")
    p.add_argument("--harmony", type=int, metavar="STEPS", help="copy this track and move it by scale steps")
    p.add_argument("--name", help="the new track's name")
    p.add_argument("--set", metavar="TRACK", help="change a track's mix with gain_db=, pan= (-1 left to 1 right), mute=, solo= or name=")
    p.add_argument("settings", nargs="*", type=pair)
    p.add_argument("--remove", metavar="TRACK")

    # results
    p = add("deliver", "Write everything to hand over: the vocal, before and after mixes with every track, and a report.")
    p.add_argument("out", type=Path, help="a folder, made if it isn't there")
    p = add("export", "Write the result as WAV.")
    p.add_argument("out", type=Path, help="a file, or a folder, made if it isn't there")
    p.add_argument("--parts", choices=["take", "mix", "stems", "song", "tracks"], default="take",
                   help="mix: with the backing; stems: voice and breaths apart; song: all tracks mixed; tracks: one file each, in a zip")
    p.add_argument("--range", type=span, metavar="A-B")
    p.add_argument("--backing-gain", type=float, default=0.6)
    p.add_argument("--with-backing", action="store_true", help="song: include the backing")
    add("send-back", "Save the result beside the file it was opened from, as 'NAME tuned.wav', for a DAW. Again updates that file.")
    p = add("midi", "Write the notes, or the tempo map, as MIDI.")
    p.add_argument("out", type=Path)
    p.add_argument("--tempo", type=float)
    p.add_argument("--tempo-only", action="store_true")
    return top


# How a vocal should sound, as settings. "with" is for a reference or a melody, "alone" for a key only. Timing without a
# reference follows the beat, so it needs a tempo or a backing.
STYLES = {
    "natural": {"with": {"match": "steps", "pitch": 0.85, "timing": 0.6}, "alone": {"pitch": 0.6, "timing": 0.0}, "level": 0.3, "humanize": 1.0, "vibrato": 1.0,
                "drift": 1.0, "entry": 1.0, "exit": 1.0, "glide": 110},
    "polished": {"with": {"match": "curve", "pitch": 1.0, "timing": 1.0}, "alone": {"pitch": 0.85, "timing": 0.0}, "level": 0.5, "humanize": 1.0, "vibrato": 1.0,
                 "drift": 0.6, "entry": 1.0, "exit": 1.0, "glide": 90},
    "tight": {"with": {"match": "steps", "pitch": 1.0, "timing": 1.0}, "alone": {"pitch": 1.0, "timing": 0.6}, "level": 0.7, "humanize": 0.5, "vibrato": 0.8,
              "drift": 0.0, "entry": 0.5, "exit": 0.6, "glide": 60},
    "robotic": {"with": {"match": "steps", "pitch": 1.0, "timing": 1.0}, "alone": {"pitch": 1.0, "timing": 0.8}, "level": 0.7, "humanize": 0.0, "vibrato": 0.0,
                "drift": 0.0, "entry": 0.0, "exit": 0.0, "glide": 10},
}

# The editor's tone presets (tone.js), checked against it by the tests.
TONES = {
    "eq": {"Warmer": [0, 2, 3, 1, 0, -1.5, -2.5, -2], "Brighter": [0, 0, -1, 0, 1, 2.5, 3.5, 3],
           "Clearer": [-4, -1.5, -3, -1, 1, 3, 1.5, 0], "Less nasal": [0, 0, 0, -1.5, -4, -1, 0, 0], "More air": [0, 0, 0, 0, 0, 0, 2, 5]},
    "over": {"Fuller": [4, 3, 0, 0, 0, 0, 0, 0, 0], "Softer": [2, 0, -1, -2, -3, -4, -5, -6, -7],
             "Edgier": [-2, 0, 1, 2, 3, 3, 3, 3, 2], "Hollow": [0, -9, 0, -9, 0, -9, 0, -9, 0]},
}


# ---------------------------------------------------------------- printing
def show(value, indent=0):
    """Readable text for a result: lists of records as tables, the rest as name: value."""
    pad, out = "  " * indent, []
    short = lambda v: "-" if v is None else "yes" if v is True else "no" if v is False else f"{v:g}" if isinstance(v, float) else \
        ", ".join(map(short, v)) if isinstance(v, (list, tuple)) else str(v)       # noqa: E731
    if isinstance(value, dict):
        for k, v in value.items():
            name = str(k).replace("_", " ")
            if isinstance(v, dict) and v or isinstance(v, list) and v and isinstance(v[0], dict):
                out += [f"{pad}{name}:", show(v, indent + 1)]
            elif isinstance(v, list) and v and all(isinstance(x, str) for x in v) and sum(map(len, v)) > 70:
                out += [f"{pad}{name}:", *(f"{pad}  - {x}" for x in v)]
            elif v not in ({}, []):
                out.append(f"{pad}{name}: {short(v)}")
    elif isinstance(value, list) and value and isinstance(value[0], dict):
        keys = list(dict.fromkeys(k for row in value for k in row))
        rows = [[k.replace("_", " ") for k in keys]] + [[short(row.get(k)) for k in keys] for row in value]
        wide = [max(len(r[i]) for r in rows) for i in range(len(keys))]
        out += [pad + "  ".join(c.ljust(w) for c, w in zip(r, wide)).rstrip() for r in rows]
    else:
        out.append(pad + (short(value) if value not in ([], {}) else "Nothing."))
    return "\n".join(out)


def parse(argv=None):
    top = parser()
    args, rest = top.parse_known_args(argv)
    if rest:                                            # argparse loses name=value settings that follow an option
        names = getattr(args, "reset", False) and args.command == "shape"
        if not hasattr(args, "settings") or any(x.startswith("-") or "=" not in x and not names for x in rest):
            top.error(f"unrecognized arguments: {' '.join(rest)}")
        args.settings = [*args.settings, *map(setting, rest)]
    return args


def main(argv=None):
    args = parse(argv)
    if args.mac_app:
        os.environ["VOCALFIX_DATA_DIR"] = str(MAC_DATA)
        os.environ.setdefault("VOCALFIX_CACHE_DIR", str(Path.home() / "Library/Caches/VocalFix"))
    warnings.filterwarnings("ignore")
    for name in ("take", "reference", "melody", "backing", "before", "after", "vocal", "file", "tempo_map", "add"):
        given = getattr(args, name, None)
        paths = given if isinstance(given, list) else [given]
        if all(isinstance(path, Path) for path in paths):
            for path in paths:
                if not path.expanduser().is_file():
                    print(f"vocalfix: there is no file at {path}", file=sys.stderr)
                    return 2
            setattr(args, name, [path.expanduser() for path in paths] if isinstance(given, list) else given.expanduser())
    for path in getattr(args, "files", ()):
        if not path.expanduser().is_file():
            print(f"vocalfix: there is no file at {path}", file=sys.stderr)
            return 2
    try:
        with contextlib.redirect_stdout(sys.stderr):        # the models print; results are the only thing on stdout
            from vocalfix import commands
            result = commands.run(args)
    except Problem as error:
        print(f"vocalfix: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, ensure_ascii=False) if args.json else show(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
