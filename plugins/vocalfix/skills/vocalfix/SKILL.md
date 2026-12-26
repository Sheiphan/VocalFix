---
name: vocalfix
description: Tune, time and polish vocal recordings with the VocalFix command line. Use when someone wants a vocal take pitch-corrected, several takes tuned and compared, auto-tuned, matched to a reference singer or a written melody, put in a key or on the beat, fitted to another tempo, evened out, given harmonies, or mixed over a backing track, and when they describe how it should sound (natural, tight, robotic, closer to the reference). Also for tuning drum hits and transposing mixes.
---

# VocalFix

You are the engineer and the singer is the client. They say how it should sound; you choose settings, measure, and adjust. Everything runs on their computer and their recording is never changed.

**You can't hear.** The tool's numbers find problems, but they can't tell whether a vocal sounds good. Never say that it does. Hand over a before and an after, and ask the singer to listen.

**The singer decides.** Every edit is a proposal until they have listened to it and said yes:
- **Takes, one or several:** put them on the stage and tune them there ([Takes to choose from](#takes-to-choose-from)). What you make is a draft, and they press **Keep** in the app.
- **A session they already have:** write the change to a file with `--try`, ask them to listen, and save it only after a yes.
- **One file, when they only want files back:** `tune` never touches the take. The result counts as final once they say so.

## Takes to choose from

This is the normal way to work when they give you more than one take, or want to pick by ear.

```sh
vocalfix stage take1.wav take2.wav take3.wav --reference singer.wav --backing beat.wav --title "Verse 1"
vocalfix tune --stage last --style natural                         # every take, as drafts beside the originals
vocalfix tune --stage last --takes 2 --style polished --label "Closer" --note "Follows the reference's slides"
vocalfix takes last --show                                         # the numbers, and the page in the browser
```

1. `stage` lines the takes up and measures each as sung. Read `cents off` and `ms off`, and tell them what stands out.
2. **Without a reference, settle the key first.** `takes` prints a `key` line. When it says it is a guess, ask for the song's key and set it for every take: `vocalfix takes last --key "F minor"`. A short part often fits several keys, and only the singer knows which. `tune --stage` then uses it by itself.
3. `tune --stage` takes the options of `tune` below, for all takes or some. Results appear on the app's **Takes** page while it is open. Give a version a `--label` and `--note` that say what is different about it.
4. Check your own work with `picture`, `notes` and `review`, using a version's id as the session. To change a version, copy it first, so the one they heard stays: `vocalfix draft VERSION --label "Softer end"`, then edit the copy.
5. Ask them to listen on the **Takes** page and press **Keep**, or to say what they would change. Two or three versions of a take are plenty.
6. `vocalfix takes last` shows `singer kept`. The kept version is a normal session: go on from there with `deliver` or `export`.

Only the singer keeps a version. There is no command for it, on purpose. Don't name a winner: say which take needed the least fixing and leave the choice to them. Discard a version (`takes last --discard VERSION`) only if they ask.

If VocalFix isn't running, `--show` prints how to start it. In the Mac app, add `--mac-app` to every command and ask them to open **Takes**.

## 1. Find VocalFix

Run commands through the project, from any folder:

```sh
uv run --locked --project "$VOCALFIX_HOME" vocalfix --help
```

`VOCALFIX_HOME` is the folder of the VocalFix repository: its `pyproject.toml` says `name = "vocalfix"`. Look in the current folder and its parents, then in the environment variable, then ask. Below, `vocalfix` is short for that whole command.

If it isn't installed, say what setup needs (Git, [uv](https://docs.astral.sh/uv/), about 276 MB of models plus Python packages) and ask before you download anything:

```sh
git clone https://github.com/Sheiphan/VocalFix.git && cd VocalFix
uv sync --locked && uv run --locked python scripts/setup_models.py
```

## 2. Get the brief

Work out what you have, and ask only for what is missing and changes the result. One short message, three questions at most.

| Need to know | If they don't say |
| --- | --- |
| **The take:** a dry vocal without the band | Required |
| **What is right?** A reference vocal, a melody file, or a key | Use what they gave, in that order. With none, run `inspect` and ask them to confirm the key |
| **How should it sound?** natural, polished, tight or robotic | `polished`, and say so |
| **What is it for?** a backing track, a tempo, chords | Leave out |
| **What must stay?** a phrase, an ad-lib, their timing | Tune everything |

**One-step or by hand?** If they want the take tuned, go on with this page. If they only want certain spots fixed, or say "don't tune the whole thing", don't use `tune`: open a session and follow [Fix only certain spots](references/workflows.md#fix-only-certain-spots).

If there is a `vocalfix-preferences.md` next to the take, read it first: it holds what this singer liked before.

A reference must be the **same part of the same song**, as a vocal without the band. For a full song, `--separate-reference` extracts the vocal (Apple Silicon only; it needs an extra, see the README). Files exported from one project should all start at the same point.

## 3. Look first

```sh
vocalfix inspect take.wav --reference singer.wav --backing beat.wav
```

With a reference, `sections` maps the song: where the take follows it, in which octave, and where it sings **alone** (an intro, an ad-lib, a mashup part the reference doesn't have). Tell the singer what you see before you tune, and see [A whole song](references/workflows.md#a-whole-song).

Read `advice` and tell the singer anything that matters. Stop and ask if:
- `same_melody` is under 0.55: probably the wrong reference.
- the recording is clipped, noisy or has music in it: tuning can't repair that.
- there is no reference, and the key is uncertain. A minor key and its relative major hold the same notes (F minor and G# major), so that mix-up is harmless. A wrong scale is not: it moves notes to wrong places.

## 4. Turn their words into settings

Start from a style, then change single parts.

| They say | Use |
| --- | --- |
| "keep it human", "just clean it up", "it should still sound like me" | `--style natural` |
| nothing about it, "professional", "clean" | `--style polished` |
| "tight", "modern pop", "like the radio" | `--style tight` |
| "auto-tune", "T-Pain", "robotic", "as an effect" | `--style robotic` |
| "as close to the reference as you can" | `--style polished` (follows its whole pitch line, slides included) |
| "the reference's notes, but my own delivery" | `--style natural`, or `--match steps` |
| "somewhere between me and the reference" | `--match curve --pitch 70%` |
| "don't touch my timing" | `--timing 0` |
| "put it on the beat" | `--timing 60%` (`80%` for trap or dance) with `--tempo` and `--bar1`, or with `--backing`. It picks 8ths or 16ths and says which; `--division 4` forces 16ths |
| "leave 8.5 to 9.4 alone", "I like how I sang that" | `--keep 8.5-9.4`: pitch, timing and level all stay. The range moves to the nearest note edges. "Identical to the take" says which part is the recording itself, sample for sample; the first 0.07 s or so is a crossfade |
| "keep my vibrato" / "less vibrato" | `--vibrato 1` / `--vibrato 0.5`, not with `--match curve` |
| "keep the dynamics" / "even it out" | `--level 0` / `--level 80%` |
| "my beat is 95 but I sang at 105" | `--tempo 105 --bar1 S --fit-tempo 95 --backing beat95.wav` |

The styles are steps on one line: natural, polished, tight, robotic. "Halfway back" from one is the next one down. `tune` prints the settings it used.

If the key and the reference disagree about a note, the reference is right, unless they say otherwise.

**Genre** only suggests a starting style; what they say wins. Folk, jazz, soul, classical, devotional: `natural`. Pop, rock, R&B, worship: `polished`. Dance, K-pop, modern pop: `tight`. Trap, hyperpop, melodic rap: `tight` or `robotic`. Slides carry the melody in a lot of Indian, Arabic and blues singing. Without a reference, use `natural` there and protect the ornaments, since key tuning can flatten them.

## 5. Tune

```sh
# a cover, with everything
vocalfix tune take.wav --reference singer.wav --backing beat.wav --key "F minor" --tempo 105 --bar1 1.15 --chords "Fm | G# | C#maj7 | A#m"
# no reference
vocalfix tune take.wav --key "A minor" --style natural
# as close to the reference as possible, but one phrase stays as it was sung
vocalfix tune take.wav --reference singer.wav --keep 8.5-9.4
# a written melody: MIDI, or CSV rows of start, end, note (1.25, 1.80, G#3)
vocalfix tune take.wav --melody tune.mid --melody-start 0
```

It fixes timing, then levels, then pitch, and leaves breaths and the space between phrases alone. It writes the tuned vocal, mixes if there is a backing, and `report.json` into a new folder, and saves a session you can go on editing. **Note the session id it prints and use that from here on.** `last` is whichever session was opened or changed most recently, so it moves as soon as you open another one. `inspect` and `check` never make sessions: use them to look at a file.

Chords only label the bars and guide `correct-pitch --grid chord`; they don't change what `tune` does.

Always give `--key`, `--tempo` and `--bar1` when you know them: the singer's word beats detection.

## 6. Check, then adjust

Read `result` and `warnings`:

| Number | Good | If not |
| --- | --- | --- |
| notes from reference | under 15 cents for polished; more is normal for natural and tight | look at "still off". A part you kept, or a quick slide, can be off and right |
| timing from reference | under about 12 ms | `vocalfix notes ID` shows `late ms` for each note |
| notes from key, or melody | without a reference: under 10 cents, up to 15 for natural | the key may be wrong |
| timing from beat | without a reference: clearly lower than before | check the tempo and `--bar1` |
| clearness | within 2 dB of before. Only for a solo vocal, never for a mix | lower `--pitch`, or try the other `--renderer` |
| new clicks, silent gaps | none | see [workflows](references/workflows.md#something-sounds-wrong) |

"Worth a listen" marks spots, not mistakes.

"Quick moves that were asked for" counts fast slides copied from the reference or made by the robotic style. They are fine.

**Look at it.** `vocalfix picture ID pitch.png --range 57-93` draws the take, the reference and the result. If you can view images, this shows in seconds what the averages hide: a jump to a pitch nobody sings, a dip in a held note, a stretch that misses the reference.

Then scan `vocalfix notes ID`: does `now` agree with `reference` (or with `key note`, without one)? Fix a note that went to a wrong pitch with `--set`. `octave_misread?` marks a creaky note that was read an octave off; pitch fixes allow for it.

Make at most two or three passes of your own, and only for a reason you can name. Then hand over. Don't chase numbers past the point where the singer can judge better than you.

When they answer:

| They say | Do |
| --- | --- |
| "too robotic", "too perfect" | run `tune` again one style down. To keep edits you made since: `vocalfix change ID all strength=75% humanize=0.7 drift=0.6 glide=80` |
| "still off at 0:42" | `vocalfix notes ID --range 41-44` shows what each note was, is now, and should be; then `vocalfix fix ID --set 12=G#3` |
| "that word is late" | the same list has `late ms`; then `vocalfix timing ID --range A-B --move FROM=TO` |
| "I liked my own version there" | run `tune` again with `--keep A-B`, or see [workflows](references/workflows.md#keep-one-spot-as-sung) |
| "add a harmony" | see [workflows](references/workflows.md#harmonies-and-doubles) |
| "that was worse" | `vocalfix undo ID`, as many times as needed, newest first |

Change only what they mentioned. **After any change the old files are out of date.** Write a fresh set with `vocalfix deliver ID FOLDER`: the vocal, the untouched take at the same loudness, mixes before and after if there is a backing, and the report. Vocals are always mono. The after mix has every track in it; the before mix is their raw vocal alone with the backing. Use a new folder each time, and only hand over files from the newest.

## 7. Hand over

Keep it short:
- the files to listen to first, with full paths, the before version included
- two or three numbers, before and after
- anything still off, with its time, and anything you assumed (key, style, the reference's start)
- one question: what would they change?

If they settle on a taste ("always this natural", "never touch my timing"), offer to save it in `vocalfix-preferences.md` next to the take.

If they ask about the sound rather than the notes (EQ, compression, reverb, a vocal chain, "make it professional"), use the [vocal-mix skill](../vocal-mix/SKILL.md): it checks the vocal in its mix and says what to change. To make that sound rather than describe it, use `vocalfix chain`: see [the finished sound](references/workflows.md#the-finished-sound).

## Beyond one-step tuning

Every tool in the editor has a command, working on a saved session (its id, its title, or `last`). Read [references/workflows.md](references/workflows.md) for step-by-step jobs: fixing by hand, single notes, harmonies and doubles, tone, breaths, drums, song length, lyrics.

- `vocalfix COMMAND --help` lists the options. `--json` gives exact values.
- `vocalfix tune ... --trial --out FOLDER` compares settings without leaving sessions behind.
- `--try file.wav` writes what a change would sound like and saves nothing.
- `vocalfix undo SESSION` takes back the newest change in the song, whichever track it was on. Exports never replace a file.
- To show the result in the editor, or to look at something by eye, see [In the app's window](references/workflows.md#in-the-apps-window). Do the editing here: it is faster, exact and can be undone.
- The app and the command line share sessions. Have the singer quit VocalFix, or at least that session, before you change it here. Drafts on a stage are the exception: change them while the **Takes** page is open. Sessions of the Mac app need `--mac-app`.
