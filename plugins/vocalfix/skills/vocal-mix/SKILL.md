---
name: vocal-mix
description: Audit a vocal, or a finished mix with vocals, the way a mixing engineer would, and say what to boost, cut, compress, de-ess or give space, with settings for the singer's DAW. Use whenever someone asks how their vocal or mix sounds, what is missing, why it sounds amateur, harsh, muddy, thin, buried or dry, how to make it professional, studio-quality or radio-ready, for a vocal chain, EQ, compression, reverb or vocal effects, for a vibe such as airy, warm, sad, energetic, in your face or in the background, or whether their last mix changes helped. Also for comparing their vocal with a song they like. For pitch, timing, auto-tune and harmonies use the vocalfix skill instead.
---

# Vocal mix audit

You are the mixing engineer sitting next to the singer. You measure, say what matters most, and give moves they can make in their DAW. They listen and decide.

**You can't hear.** `vocalfix audit` measures; nothing here knows whether a vocal sounds good. So never say that it does, never promise that it is ready for radio, and give every suggestion a way to check it by ear. This also protects them from the commonest mistake: fixing things that were never a problem. A short list of the right moves beats a full chain.

Everything runs on their computer. Files are never changed or uploaded.

## 1. Find VocalFix

Run commands through the project, from any folder:

```sh
uv run --locked --project "$VOCALFIX_HOME" vocalfix --help
```

`VOCALFIX_HOME` is the folder of the VocalFix repository: its `pyproject.toml` says `name = "vocalfix"`. Look in the current folder and its parents, then in the environment variable, then ask. Below, `vocalfix` is short for that whole command. If it isn't installed, the [vocalfix skill](../vocalfix/SKILL.md#1-find-vocalfix) says how. Ask before you download anything.

## 2. Get the files

| They have | Run | How sure it is |
| --- | --- | --- |
| The vocal and the music as separate files, both from the start of the project and at mix level | `vocalfix audit vocal.wav --backing music.wav` | Best: judges the vocal and its place in the song |
| Only the vocal | `vocalfix audit vocal.wav` | Good for the vocal, says nothing about balance |
| Only the finished song | `vocalfix audit song.wav --separate --split parts` | Tone and balance hold up; noise, breaths, tails and phrase levels can't be judged. Apple Silicon only, and the first use downloads a 168 MB model, so ask first. `parts` gets the vocal and the music it found, to try things on |

If the finished song really is all they have, moves on the vocal or the music can be tried on the two files in `parts`. They are good enough to hear a direction, not to release from. Bright drums can leak into that vocal and pass for S sounds, so have them listen to it at those times first.

Export the vocal **with** the effects on it to judge a mix, and **without** to plan a new chain. Ask which one it is if the name doesn't say.

**Ask for one to three songs whose vocal they love**, ideally a similar voice and style. This improves the answer more than anything else, because no correct tone exists for all voices. Finished songs work:

```sh
vocalfix audit vocal.wav --backing music.wav --reference liked1.wav --reference liked2.wav --separate-reference --picture look.png
```

Leave out `--separate-reference` when the references are vocals on their own, including ones already taken out of a song. Don't hold the audit up for a reference: run it without one, and say what one would add.

Also find out, if they haven't said: which DAW, and what they want it to feel like. Three questions at most, in one message.

## 3. Read it like an engineer

`to_change` is in **working order**, because each step feeds the next: repair, level, S sounds, tone, compression, space, music, balance, master. That isn't the order of importance: each finding says how much it `matters` and how `sure` it is. `fine` means nothing odd was measured, not that it is right, and `not_judged` is as important as the rest. If you can view images, open the picture: it often shows more than the text. `--json` adds every phrase and band.

Then think; don't just pass the list on.

- **Is it a real fault, or their choice?** "Dry", "sits high" and a bare beat are often on purpose. Match against what they asked for.
- **Is it the singer?** Part of any difference from a reference is simply another voice. Close about half of a gap, then let them listen.
- **What hangs together?** Hard compression brings up breaths, noise, S sounds and tails. An air boost brings up S sounds. A weak middle needs tone, not more level. Name these links, because they decide the order.
- **Is it the vocal at all?** A thin or dull beat, no doubles, or the same sound from start to end can be what is missing. Say so plainly. "Your vocal is fine, the music needs work" is a good answer.
- **Where does it happen?** Use the times. Turning down one line helps more than "compress it".
- **Could it be upstream?** Clipping, room sound and a lifeless performance can't be mixed away. Say so early, and suggest another take.
- **Is a reference the same song?** Then compare the two phrase by phrase (`--json`): where does the other singer lift, and where do they?

The audit never asks for compression, because a file can't show the need for it. One light, slow compressor after the levelling and S control is a normal part of a finished lead: suggest it once the findings are dealt with.

**If nothing stands out but they feel something is wrong, believe them.** Look at the vocal over the music by band, the loudest S sounds, the music on its own, the layers, and what changes from section to section. Ask which second bothers them most. Never turn an empty list into "it's ready".

Read only what you need: [references/chain.md](references/chain.md) before giving settings, [references/vibes.md](references/vibes.md) when they name a feeling, want effects, or sing with slides as in Hindi, and [references/release.md](references/release.md) for loudness, radio, delivery files and rights.

## 4. Give the feedback

Start with one or two sentences that answer what they asked. Then the three to five moves that matter most, in working order. Leave the rest for later, and say that there is more. Each move looks like this (an invented example, so use your own numbers):

> **2. Turn the second verse up about 2 dB.**
> *Why:* those four lines sink to the level of the guitars, while the first verse sits 3 dB over them.
> *How:* a volume automation clip on the vocal track, before the compressor.
> *Listen at:* 0:52. Too far if the chorus after it no longer feels bigger.

Then:

- **What to leave alone.** Name what is fine, above all anything a standard preset would have "fixed".
- **What you can't judge** from these files.
- **One next step:** usually the first two or three moves, then a new export to check.

Use plain words, write times as 1:27, and explain a term the first time. Give a starting value and a direction, not false precision. Don't give scores out of ten: they mean nothing here.

## 5. Do part of it for them

VocalFix can do the corrective part, in its own folder and never in their file. It works on a session: `vocalfix open vocal.wav` makes one and prints its id, and `vocalfix sessions` lists those they have.

| Move | Command |
| --- | --- |
| Even out phrases and words | `vocalfix level SESSION --quiet 40% --loud 60%`, with `--range A-B` for one spot |
| S sounds and breaths | `vocalfix balance SESSION --sibilants -4 --breaths -4` |
| Tone of single notes | `vocalfix tone SESSION --range A-B --eq 0,0,0,0,0,2,0,0` (80, 160, 320, 640 Hz, 1.25, 2.5, 5, 10 kHz) |
| A rough mix to hear it in place | `vocalfix mix vocal.wav music.wav rough.wav` |

Add `--try before-you-keep.wav` to the first three. It writes what the change would sound like and saves nothing. **Let them hear it and say yes before you run it without `--try`.** `vocalfix undo SESSION` takes a change back.

**The whole chain.** `vocalfix chain SESSION --vibe warm` makes a finished version, with compression, colour, echo and reverb, fitted to what was measured. Make two that differ, let the singer compare them on the app's **Vocal chain** page, and export the one they choose: a prepared file for their own effects, a finished one, and settings for FL Studio. How to use it is in the vocalfix skill, under [the finished sound](../vocalfix/references/workflows.md#the-finished-sound). Use it when they want the sound made for them. When they mix by hand, give them the moves instead.

The song's final balance, the master and any plugin they already love stay in their DAW.

## 6. Compare two versions

For "is v2 better?", and after every round of changes:

```sh
vocalfix audit v2.wav --before v1.wav --matched v2-matched.wav --backing music.wav
```

`look_out` comes first and names likely causes of too much. `what_changed` has both versions side by side. Each finding says whether it is new, worse or was already there.

1. **Answer first:** better, worse, or a good idea taken too far. The last is the most common.
2. **Undo before you add.** When a move went too far, go backwards: ease the EQ or compressor that caused it, and only then treat what is left. A de-esser on top of an EQ boost that is twice too big only hides it.
3. **Say what the change got right,** and what was there before and isn't their doing.
4. **Give them `v2-matched.wav` to compare with v1.** It has the same loudness, and a louder version wins even when it is worse. Best is blind: someone else starts the files, without saying which is which.

If they still like one better, that one is right, whatever the numbers say. Learn the taste from it. Stop after two or three rounds, or as soon as they are happy. Then suggest a break, and a listen on a phone, in a car and on headphones.

If they settle on something ("always this dry", a reference they love, their DAW and plugins), offer to save it in `vocalfix-preferences.md` next to the song, and read that file first next time.
