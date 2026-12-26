# Vibes, ear candy and singing with slides

- [Turn a feeling into moves](#turn-a-feeling-into-moves)
- [Vibes](#vibes)
- [When two feelings pull apart](#when-two-feelings-pull-apart)
- [Ear candy](#ear-candy)
- [Hindi and other singing with slides](#hindi-and-other-singing-with-slides)

The values are starting points from engineering judgement, unless a source is named. Nobody has tested them on this singer's voice.

## Turn a feeling into moves

1. **Name the moves in words first:** "melancholy: darker reverb, longer echoes in the gaps, voice a touch lower". A vague word is where an assistant goes wrong most, usually by doing too much.
2. **Bend them to the voice.** Do the repairs from the audit first. If the voice already has what the vibe adds, skip that move and get the feeling from the space instead.
3. **Offer two versions that really differ,** such as one dry and close, one wide and dark, at the same loudness. Picking between two beats judging one.
4. **Start at about 60%** of a preset. Vibe moves together should stay within about 2.5 dB in any band.

## Vibes

Levels of effects are against the dry voice.

| Vibe | Tone | Compression and colour | Space | If the voice already has it |
| --- | --- | --- | --- | --- |
| **Airy** | Up to +3 dB shelf from 12 kHz, a little less 300 Hz | Light, 2 to 3 dB. Lift soft syllables, keep breaths | Bright plate, 1.8 s, -18 dB, de-essed first and open to 12 kHz | Bright voice or loud S: no top boost at all. Smooth the S sounds, let the reverb be bright instead |
| **Warm** | +1 to +2 dB near 200 Hz, 1 to 2 dB less at 5 to 10 kHz | Slow compressor, soft tape or tube colour | Dark plate, 1.4 s, -20 dB | Boomy: skip the low lift, use colour. Hole at 2 to 4 kHz: don't cut there |
| **Intimate** | A touch at 180 Hz and 3 kHz | Two light stages, breaths kept | Almost none: a tiny room at -26 dB, mono | Loud breaths: bring them down, but not out |
| **Melancholy** | +1.5 dB near 180 Hz, softer top | Slow and gentle, 2 to 4 dB | Dark hall 2.8 s at -16 dB, dotted-quarter echoes in the gaps | Dull voice: leave its tone alone, use only the space |
| **Dreamy** | Less below 200 Hz, soft top | 3 to 5 dB, smooth | Hall 4 to 5 s at -13 dB, ducked while singing, wide echoes | Busy lyrics: shorter, or only at line ends |
| **Energetic** | +1 to +1.5 dB at 1.5 to 3 kHz | Faster, 4 to 6 dB | Short room 0.7 s, eighth-note delay, doubles at the sides | Already forward: get it from doubles |
| **In your face** | Presence, no air | 6 to 8 dB over two stages, plus **saturation, the main ingredient** * | Nearly dry, slap at -24 dB, lead 1 to 1.5 dB up | Loud S sounds: saturate below 6 kHz only, then de-ess again |
| **Background** | Low cut 180 Hz, less 2 to 4 kHz, softer top | 5 to 7 dB, very even | Wetter and wider, 4 to 8 dB lower | A hole at 3 kHz helps here: leave it |
| **Lo-fi, telephone** | Only 300 Hz to 3.4 kHz (telephone), or a 7 kHz high cut (lo-fi) | Hard, with clear distortion | Dry, or one slap | Use it for a line or a section |

\* In a controlled study of compressed vocals, listeners' "aggressive" followed the distortion almost exactly, and attack and release hardly at all (Applied Sciences 10/7, 2020).

## When two feelings pull apart

- **Airy and warm:** keep them apart in frequency. Low lift near 180 Hz, air only above 12 kHz, nothing extra at 2 to 5 kHz.
- **Intimate and dreamy:** dry close voice, long reverb only in the gaps.
- **Sad and energetic:** the tone of the first, the rhythm and short space of the second.
- **Background and in your face:** ask, or give each its own section.

## Ear candy

It belongs in the gaps, and works because it is rare. At most one effect at a change of section, three or four kinds in a song, none in the first two lines. Let at least a third of the gaps stay empty.

| Effect | Where | Start here |
| --- | --- | --- |
| Delay throw | Last word before a gap of 1.5 beats or more | Quarter or dotted eighth, first echo 8 to 12 dB under, three repeats, each darker |
| Reverb throw | Last note before a drop or a stop | 3 to 6 s tail, -8 dB |
| Reverse reverb | Into the first word of a chorus | 1 to 4 beats, ending exactly on the vowel |
| Dry drop | Last line before the chorus | All space off, tails cut |
| Telephone line | First line of verse 2, or the bridge | 300 Hz to 3.4 kHz, full sound back on the downbeat |
| Octave below | Hook, last chorus | 14 to 20 dB under |
| Whisper layer | Verse 2, bridge | Sung for real, 16 dB under, low cut at 300 Hz |
| Doubles | Chorus | Two real takes, panned, 9 to 12 dB under. `vocalfix vary` helps when there is only a copy |
| Ad-libs | Gaps, last chorus | Panned, thinner than the lead, 6 to 10 dB under |
| Stutter or chop | The beat before a drop | Eighths or sixteenths of one steady vowel |
| Voice drone | Intro, bridge | One steady note frozen, very quiet, on the key's first note |

- Find gaps and section changes in the audit's phrases (`--json`, `phrase_levels`: from, to). The last word is just before `to`.
- An echo has to end, or be turned down, before the next line.
- Never cut or loop inside an S. De-ess whatever is sent to an effect.
- Tonal effects follow the chords. If those are unknown, use only octaves and the key's first note.
- Print each effect as its own file, so it can be moved or muted.

## Hindi and other singing with slides

In Hindi film songs, ghazal, qawwali, Punjabi, Arabic and a lot of soul singing, the slide is the melody. Treat it as part of the note.

| Movement | Keep away | Safe |
| --- | --- | --- |
| Meend (a slide between notes) | Hard tuning, vocoder, stutter or freeze in the middle of it | Octave copy, delay once the slide has settled |
| Andolan, vibrato | Hard tuning, vocoder | Reverb, delay |
| Murki, taan (fast runs) | Freeze, stutter, chord-locked harmony, long reverb | One short echo |
| A steady note | | Everything |

- Aspirated sounds (kh, gh, th, dh, bh) carry breath. Airy settings and hard compression exaggerate them, so listen to those words.
- "sh" and "ch" can be sharper than "s". Set the de-esser on the worst word, not on the first "s".
- Little is published about vocal settings in current Hindi pop. Two or three songs they love, given as `--reference`, are the better guide.
