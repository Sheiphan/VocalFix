# VocalFix workflows

`S` is a session: its id, its title, or `last` (the one opened or changed most recently, so prefer the id). Add `--try file.wav` to changes of pitch, timing or sound to hear them without saving, and use `vocalfix undo S` to take one back.

- [The order that works](#the-order-that-works)
- [Fix a take by hand](#fix-a-take-by-hand)
- [Fix only certain spots](#fix-only-certain-spots)
- [Keep one spot as sung](#keep-one-spot-as-sung)
- [Something sounds wrong](#something-sounds-wrong)
- [Shape single notes](#shape-single-notes)
- [Timing](#timing)
- [Loudness, breaths and tone](#loudness-breaths-and-tone)
- [Harmonies and doubles](#harmonies-and-doubles)
- [Tempo, chords and song length](#tempo-chords-and-song-length)
- [Lyrics](#lyrics)
- [Drums and full mixes](#drums-and-full-mixes)
- [Move work around](#move-work-around)

## The order that works

1. **Clean source.** The best of several takes beats any fix. Remove noise first, elsewhere.
2. **Key, tempo, chords.** Everything after this depends on them.
3. **Notes.** If the take was split wrongly, correct that before moving anything.
4. **Timing**, then **level**, then **pitch**.
5. **Shape and tone**, only where something still sticks out.
6. **Doubles and harmonies** last, made from the finished lead.
7. **Listen in the mix.** Small faults that show alone often vanish there, and the other way round.

`tune` does steps 2, 4 and the export. The rest of this page is for doing it by hand, or going on from there.

## Fix a take by hand

```sh
vocalfix open take.wav --reference singer.wav --backing beat.wav --title "Verse 1"
vocalfix key S "F minor"
vocalfix issues S                                     # what it found, with ids and times
vocalfix fix S --issue c003 --try try.wav             # hear one fix first
vocalfix fix S --issue c003 --strength 80%
vocalfix fix S --all --strength 70%                   # the rest, each phrase as its own fix
vocalfix review S                                     # spots worth a listen, and before/after numbers
vocalfix deliver S results                             # vocal, before and after mixes, and a report
```

- Where to: `--to key`, `--to reference` (its notes) or `--to curve` (its whole pitch line). Issues choose for themselves if you don't say.
- One note to a certain pitch: `vocalfix fix S --set 12=G#3` (`12=G#3-15` is 15 cents under). Numbers come from `vocalfix notes S`.
- `fix` goes 80% of the way unless you add `--strength`; `--set` goes all the way.
- Many notes gently: `vocalfix correct-pitch S --strength 60% --prioritize` corrects the worst ones most. `--grid chord` uses the chords.
- A line of your own: `vocalfix draw S "1.2:G3, 1.4:G#3, 1.9:G#3-20"`.
- Slides, runs and ad-libs they love: `vocalfix protect S --range 8.2-9.4` **before** `--all` or `correct-pitch`.

## Fix only certain spots

The rest of the take stays the recording itself.

1. `vocalfix open take.wav --reference singer.wav --title "Spot fixes"`, and `vocalfix key S "F minor"` if you know it.
2. `vocalfix notes S --range 5-6` for each spot. It lists what was sung, the key's note, the reference's note, and how many ms late each note is.
3. Fix each one:
   - **Flat or sharp:** `vocalfix fix S --set 32=F3`. It goes the whole way unless you add `--strength`. If the note slides up from below, copy the reference's line instead: `vocalfix fix S --range 8.6-8.88 --to curve --strength 100%`.
   - **Late or early:** `late ms` says how much. `vocalfix timing S --range 7.4-8.2 --move 7.75=7.70`.
   - **Wobbly:** hold it on its note with less movement: `vocalfix fix S --set 17=G3 --vibrato 0.4 --drift 0.1 --humanize 0.6`.
   - **Loud breath:** `vocalfix balance S --breaths -6 --range 0-0.57`. If the first consonant gets quieter too, mark it as neither first: `vocalfix sound S none --range 0.54-0.60`.
4. `vocalfix notes S --range 5-6` again: `now` is the pitch after the fixes.
5. `vocalfix deliver S results`.

## Keep one spot as sung

- Known from the start: `vocalfix tune take.wav --reference singer.wav --keep 8.5-9.4`.
- Later: running `tune` again with `--keep` is the simplest. To keep other edits, use one of these.
- Softer in one spot of a fix: `vocalfix fix S --range 7-10 --to curve --strength 100% --ease 8.2-8.6=0%`. A new fix replaces the older ones it fully covers.
- Leave the middle of a phrase out: `vocalfix fixes S`, end the fix early with `vocalfix change S phrase-2 to=8.32`, then add the rest back with `vocalfix fix S --range 9.37-10.5 --to curve --strength 100%`. Put the edges where notes start and end (`vocalfix notes S`).
- Remove one: `vocalfix remove S phrase-2`.

## Something sounds wrong

| What they hear | Likely cause | Try |
| --- | --- | --- |
| Robotic, flat | Too much correction | `change S all strength=60% humanize=1 drift=1`, or `tune` again with a softer `--style` |
| Warbling, metallic | A big move, or the renderer | `change S FIX renderer=td-psola` for small moves; `hifigan` for big ones |
| One note jumps an octave | The pitch was read an octave off, common in creaky or breathy notes | `note S octave --notes 12 --value 1` (or `-1`), then fix it again |
| A word goes to the wrong note | Wrong key or a wrong split | `key S`, `notes S --range A-B`, `note S split --notes 12 --at 4.05` |
| Slides sound chopped | It moves too fast between notes | `change S FIX glide=150` |
| A click | A join on a loud spot | move the fix's edge into a pause: `change S FIX from=7.9` |
| Words sound stretched | A timing move that is too large | `change S FIX timing=60%`, or move less |
| It fights the band | Tuned to the singer's own pitch | `key S --a4 440` |

## Shape single notes

`vocalfix shape S --list` shows every setting and its range. They add up over several calls; `--reset` returns notes to how they were sung.

```sh
vocalfix shape S vibrato=0.5 drift=0.3 --notes 14       # a little steadier
vocalfix shape S entry=0 --notes 14                     # no scoop into the note
vocalfix shape S fade_out=0.3 --notes 22                # let the end go softly
vocalfix shape S formant=-80 --range 4-6                # a slightly darker, bigger voice
vocalfix note S merge --notes 14,15                     # wrongly split
```

## Timing

- Against the reference, the same syllable to the same syllable: `vocalfix quantize S --grid reference --strength 80%`
- To the beat: `vocalfix quantize S --grid beats --division 4 --strength 60%`. Use 2 for 8ths and 4 for 16ths: on too coarse a grid, quick notes jump to the wrong beat. 100% sounds stiff in most styles.
- One word: `vocalfix timing S --range 7.4-8.2 --move 7.75=7.70`. The ends of the range hold still, so put them in pauses.

## Loudness, breaths and tone

- `vocalfix level S --quiet 60% --loud 40%` evens out words. A compressor in their DAW can do the rest.
- `vocalfix balance S --breaths -6 --sibilants -3`
- `vocalfix tone S --preset "Less nasal" --range 4-6`, or `--match` to bring a dull phrase closer to the others.

## Harmonies and doubles

Finish the lead first.

```sh
vocalfix tracks S --harmony 2 --name "Third"            # scale steps: 2 a third up, -2 a third down, 7 an octave
vocalfix vary S --track Third --cents 6 --ms 12         # small differences on top, so it doesn't sound like a copy
vocalfix tracks S --set Third gain_db=-8 pan=0.4
vocalfix tracks S --add double.wav --name Double        # a double they really sang
vocalfix quantize S --track Double --grid track --follow Lead --strength 80%
vocalfix deliver S results                             # the after mix has all tracks in it
vocalfix export S results --parts tracks               # every track as its own file, in a zip
```

Tune the lead and fit its tempo before you make harmonies. If you change the lead's notes afterwards, set the harmony again: `vocalfix harmonize S --track Third --follow Lead --steps 2`. A quiet harmony sits about 8 to 12 dB under the lead. "Slightly right" is `pan=0.25`, hard right is `pan=1`. "Turn it down a bit" is 3 dB, "halve it" is 6 dB.

A real second take nearly always beats a copied one. Copies moved more than about a fifth sound less natural.

## Tempo, chords and song length

```sh
vocalfix song S --tempo 105 --bar1 1.15 --chords "Fm | G# | C#maj7 | A#m"
vocalfix song S --find-chords                           # from the backing; check it with the singer
vocalfix song S --tempo 95 --stretch-vocals             # fit the vocal to another tempo
vocalfix length S insert --at 5.2 --beats 4             # also remove, room and undo
vocalfix copy S --range 2-4 --to 12.5                   # repeat a line
```

The backing is never stretched or cut, so it may no longer line up after these.

## Lyrics

With the lyric model installed (`scripts/setup_models.py --with-lyrics`, about 461 MB: ask first), `vocalfix lyrics S words.txt` finds when each word is sung and suggests timing against the reference. Use some with `--apply 1,3`.

## Drums and full mixes

```sh
vocalfix open kit.wav --as percussion
vocalfix tune-hits S --to F                             # toms, kicks and 808s to the root of the song
vocalfix quantize S --grid tempo --tempo 105 --strength 70%
vocalfix open song.wav --as mix
vocalfix transpose S -2                                 # semitones; small moves sound best
```

## Move work around

- `vocalfix pack S verse.zip` and `vocalfix unpack verse.zip` move a session between computers.
- `vocalfix midi S notes.mid` writes the tuned notes, and `--tempo-only` the tempo map for a DAW.
- `vocalfix replace-take S cleaned.wav` swaps in a cleaned copy of the same recording and keeps every fix.
- `vocalfix check before.wav after.wav --reference singer.wav` compares any two files, `vocalfix mix vocal.wav beat.wav mix.wav` makes a quick mix, and `deliver` makes the same kind. `export --parts mix` is a plain sum without any polish, so don't compare it with those.
