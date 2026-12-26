# The vocal chain: starting values

Values are starting points to turn by ear, not rules. Those marked * are backed by published interviews or measurements; the rest are engineering judgement. Skip repairs the audit gives no reason for. Steps 6 and 7 are the exception: a light one is normal on a finished lead.

- [Order and values](#order-and-values)
- [From finding to move](#from-finding-to-move)
- [Space](#space)
- [Seating it in the music](#seating-it-in-the-music)
- [In FL Studio](#in-fl-studio)
- [What the chain can't do](#what-the-chain-cant-do)

## Order and values

| # | Step | Start here | Stop when |
| --- | --- | --- | --- |
| 1 | Repair | Low cut around 100 Hz on thumps only. Noise reduction 6 dB at most. Fade into silent gaps | The voice loses body or sounds watery |
| 2 | Low cut | 70 to 110 Hz, 12 to 24 dB per octave, three semitones or more under the lowest sung note (`lowest note hz` in the audit) | It sounds thin |
| 3 | Level by hand | Phrases within about 1.5 dB inside a section, then single words. Breaths 3 to 6 dB down, not out | It sounds flat, or a soft verse isn't soft any more |
| 4 | De-esser 1 | A wide band where the audit finds the S sounds (often 6 to 10 kHz), 3 to 4 dB on the usual S, 8 at most. Fast attack, release 10 to 40 ms | It lisps |
| 5 | Repair EQ | Cuts of 1 to 3 dB where it booms (200 to 500 Hz) or honks (500 Hz to 1.2 kHz). Fill a presence hole by about half, +4 dB at most | It stops sounding like the singer |
| 6 | Fast compressor | 4:1, attack 1 to 3 ms, release 50 to 80 ms, about 3 dB on peaks * | Words lose their front edge |
| 7 | Slow compressor | 2.5:1, attack 15 to 30 ms, release 150 to 400 ms, 2 to 4 dB * | It pumps, or breaths jump out |
| 8 | Colour | Saturation blended 10 to 25%. Leave it off unless warmth or attitude is wanted | The S sounds turn gritty |
| 9 | Tone EQ | Air shelf from 10 to 12 kHz, 1 to 3 dB, only if the audit shows room for it | It hisses, or tires the ear |
| 10 | De-esser 2 | 1 to 3 dB, last, for what steps 6 to 9 brought back up * | It lisps |
| 11 | Sends | See [Space](#space) | You notice the effect before the words |

Two light compressors and two light de-essers do less harm than one of each working hard. Most engineers who describe hit vocals work this way. They disagree on how deep each stage goes (1 to 2 dB or 3 to 5), and on top-end boosts: some never add any.

For more density without squashing, run a copy through very hard compression (10:1, 15 to 20 dB), filter it to 150 Hz to 8 kHz, and blend it in about 18 dB under.

Compare every step with its bypass at the same loudness. If they can't tell, or like the bypass, take it out.

## From finding to move

| Finding | First move | Trap |
| --- | --- | --- |
| S sounds are loud | De-esser before the compressor, judged against the voice | A wide top cut also dulls the vowels |
| Hole at 2 to 5 kHz | Bell there, Q about 1.3, +2 to +4 dB. Compare +2, +4 and +6 | Going further because it sounds clearer at first. Boosting 3 to 6 kHz too far is the classic demo sound * |
| Strong at 5 to 8 kHz | Dynamic EQ, 1 to 3 dB, only when it jumps out | Adding "air" on top |
| Low mids | 1 to 3 dB down where it booms | Cutting 300 Hz by habit thins a voice that was fine |
| Phrases jump in level | Volume automation or clip gain before the compressor | Letting one compressor do all of it |
| The music leaves the middle and top empty | Brighter percussion, an open filter or a new layer in the chords, distortion on a copy of the bass, doubles | Turning the vocal down instead: it still stands alone, only quieter |
| Dry | Slap delay first, then a short plate | Reverb straight on the vocal |
| Long tails | Shorter or ducked reverb. If it is the room, record closer with blankets behind the singer | De-reverb set hard: it smears words |
| Sits low, but tone or level is off too | Fix those first, then set the level | Turning up a dull vocal |
| Phrases sink | Raise those phrases, or dip the music there | One louder setting for the whole song |

## Space

Use sends, so that each effect can be filtered, de-essed and turned down on its own. Put a de-esser first on every return *, then cut below 200 Hz and above 6 kHz. An airy sound is the exception: leave its reverb open to 12 kHz.

"20 dB under" is how loud the effect sounds against the dry voice, not a knob. By ear: raise it until you notice it, then back off a little. It should be missed when muted, not heard as an effect.

- **Slap delay:** one repeat at 90 to 120 ms, mono, darker than the voice, 18 to 22 dB under.
- **Plate:** 1.2 to 1.8 s (ballads up to 2.6, busy songs 0.7 to 1.2), pre-delay 20 to 60 ms, about 20 dB under.
- **Throw:** quarter or dotted eighth, only on chosen last words.
- Turn delay and reverb down 4 to 8 dB while the voice sings, so they bloom in the gaps.

Note lengths in ms: a quarter is 60000 / BPM, a dotted eighth is 0.75 of that, an eighth 0.5, a sixteenth 0.25.

Keep the lead in the centre. Left-right delays of 5 to 35 ms sound wide and then vanish on a phone. For width, pan real doubles. In listening tests, too much reverb was the more common way to lose people *.

## Seating it in the music

The audit compares energy only while the voice sings. Released pop from 1990 to 2020 averages about 2.7 dB over the music, solo singers more than bands *. As a guide: +1.5 sits in the track, +3 is standard, +4.5 is up front. The `--vocal-db` option of the rough mix counts differently and reads higher: 5 there measured about 3.4 here on one clip.

- Set it per section. A chorus usually needs 0.5 to 1 dB more than the verse.
- Make room before turning up: dip the middle of the music at 1 to 4 kHz by 1 to 2.5 dB while the voice sings, 4 at most, nothing below 150 Hz. Mixers of current hits do this too *.
- A vocal much brighter than the music sounds pasted on. So does a dry one over a washed-out beat.
- A downloaded beat is already mastered. Turn it down 4 to 6 dB to make headroom, and don't limit it again.

## In FL Studio

One mixer track for the lead, one for the music, one for each send. FL processes slots from top to bottom.

| Step | Stock | Free, if they have it |
| --- | --- | --- |
| Level by hand | Volume automation clip, or gain per clip in the Playlist | |
| EQ | Fruity Parametric EQ 2 | TDR Nova |
| De-esser, dynamic EQ | Maximus: work on the HIGH band only, with its crossover about an octave below where the audit finds the S sounds | TDR Nova: one wide band where the S sounds are, with its threshold on |
| Compressors | Fruity Compressor, or Fruity Limiter in COMP mode | |
| Saturation | Fruity WaveShaper, or Fruity Blood Overdrive used lightly | |
| Reverb | Fruity Reeverb 2, or LuxeVerb if their edition has it | Valhalla Supermassive for long, dreamy tails |
| Delay | Fruity Delay 3 | Valhalla Freq Echo for strange ones |
| Dip the music under the vocal | Send the vocal to the music track as a sidechain, then compress there | TDR Nova with an external sidechain |

- FL has no stock effect that boosts only vowels. Put the presence bell first and the second de-esser after it.
- On a send, set the reverb or delay fully wet with no dry signal.
- Check which plugins and FL edition they have before you name one. On a Mac, look in `/Library/Audio/Plug-Ins/VST3`.
- Knob names and ranges differ between versions. If you aren't sure of one, describe what to aim for.

For another DAW, give the same moves with its own tools: a channel EQ, two compressors, a de-esser and sends exist in all of them.

## What the chain can't do

Say it early when one of these is the real gap:

- **Clipping, room sound inside the notes, mumbled words:** record again. Stand 15 to 20 cm from the mic, pop filter slightly off to the side, thick blankets behind the singer, peaks near -10 dBFS.
- **Size:** hit vocals are layered. Record two more takes of every hook, pan them, and keep them 9 to 12 dB under the lead with softer S sounds. Interviews describe 30 and more vocal tracks in one song *. This often does more than any plugin.
- **Movement:** change something in each section: level, space, layers, or one effect.
- **Tuning marks:** compression makes them plainer. Run `vocalfix check before.wav after.wav`, and listen where phrases start and end.

Sources for *: Sound On Sound interviews on Shawn Mendes, Luke Combs, Pentatonix, Cardi B and KPop Demon Hunters, and its guides to vocal production and multi-stage compression; Gerdes and Siedenburg 2023 on vocal level; De Man, McNally and Reiss 2017 on reverb.
