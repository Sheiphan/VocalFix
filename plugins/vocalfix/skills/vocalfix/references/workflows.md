# VocalFix workflows

`S` is a session: its id, its title, or `last` (the one opened or changed most recently, so prefer the id). Add `--try file.wav` to changes of pitch, timing or sound to hear them without saving, and use `vocalfix undo S` to take one back.

- [The order that works](#the-order-that-works)
- [A whole song](#a-whole-song)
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
- [In the app's window](#in-the-apps-window)

## The order that works

1. **Clean source.** The best of several takes beats any fix: put them on the stage and let the singer choose (`vocalfix stage`, in the skill). Remove noise first, elsewhere.
2. **Key, tempo, chords.** Everything after this depends on them.
3. **Notes.** If the take was split wrongly, correct that before moving anything.
4. **Timing**, then **level**, then **pitch**.
5. **Shape and tone**, only where something still sticks out.
6. **Doubles and harmonies** last, made from the finished lead.
7. **Listen in the mix.** Small faults that show alone often vanish there, and the other way round.

`tune` does steps 2, 4 and the export. The rest of this page is for doing it by hand, or going on from there.

## A whole song

Analysing a few minutes of audio takes under a minute per file the first time, and is remembered after that.

1. `vocalfix inspect take.wav --reference singer.wav` and read `sections`:
   - **with the reference:** tuned to it. The octave can change from section to section, and `tune` handles that: a verse sung an octave above stays there.
   - **alone:** there is nothing to follow, so `tune` uses the key and leaves the timing as sung. Check `fits the key`. Under about 85%, that part is probably in another key, common in mashups: look at `key by itself`, ask the singer, and add `--key-change 39.2="C minor"` (and another one where the song returns).
   - **sings something else on:** notes more than 3 semitones from the reference. Where the reference is clear, `tune` moves them to it and lists the times: the singer may have meant their own melody, so ask. Where it is shaky or faint, it uses the key. Many in one section means another melody there: use `--range` for the rest.
2. **A reference pulled out of a full song** by a stem separator carries leftovers: backing singers, reverb, bits of synth. `tune` skips the obvious ones. Start with the default, which follows the whole pitch line. Only if the picture shows the result chasing things that aren't the singer, compare `--style natural` on the same part.
3. Compare settings on one section: `vocalfix tune take.wav --reference singer.wav --range 57-90 --trial --out try`. The numbers are then for that section only. When it is right, run the whole song with the same settings.
4. After the full run, walk through it: `vocalfix picture S part1.png --range 11-57`, and so on. Where the result leaves the reference, look closer with `vocalfix notes S --range 57-75`: `now` that disagrees with `reference`, or a large jump from `sung` to `now`.
   - It missed the reference: `vocalfix fix S --range 102.4-102.95 --to curve --strength 100%`.
   - It went somewhere wrong: `vocalfix fix S --set 301=A#3`, or a line of your own with `vocalfix draw S "66.3:G3, 66.6:G3" --humanize 0`.
   - A whole phrase is late: `vocalfix shape S dt_start=-0.05 dt_end=-0.05 --range 78.3-83.5`. Negative is earlier.

   Check each one with `vocalfix check before.wav after.wav --reference singer.wav --range A-B`, and undo what doesn't help.
5. Hand over with the section map, what was tuned to what, and the times you are least sure of.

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

## The finished sound

`chain` takes a tuned vocal to a finished one: low cut, level, S sounds, presence, tone, compression, colour, echo, reverb, and moments on single lines. It works on the whole vocal of a session, after tuning. Every call that makes something adds a **version** to the Vocal chain page. It never changes one that is there, and the pitch edits stay as they are.

```sh
vocalfix chain SESSION                                             # what was measured, the lines with their gaps, the versions so far
vocalfix chain SESSION --vibe airy --amount 60% --label "Airy, close" --note "Bright room, no extra top"
vocalfix chain SESSION --from VERSION --set room.db=-22 --set echo.on=no --label "Drier"
vocalfix chain SESSION --vibe melancholy --moment echo=7 --moment dry=12
vocalfix chain SESSION --version VERSION                           # every setting, with the reason for it
vocalfix chain SESSION --version VERSION --export FOLDER           # files for a DAW, and settings for FL Studio
```

1. **Look first.** `chain SESSION` shows the faults that were measured. The repairs are already fitted to them.
2. **Turn the feeling into a vibe:** clean, airy, warm, intimate, melancholy, dreamy, energetic, in your face, background, lo-fi. For a mix of two, start from the nearer one and move two or three settings. If two feelings pull apart, such as "background and in your face", ask one question.
3. **Offer two versions that really differ,** such as one dry and close, one wide and dark. Picking between two is easier than judging one.
4. **Read `measured` and `warnings`.** If a warning says something went too far, make a gentler one from it, twice at most. S sounds that got louder than before are always too much.
5. **Moments are rare.** Use line numbers from the list, only where `gap_after` is 1.5 beats or more, none in the first two lines, three or four kinds in a song at most. `--ideas` suggests some. `echo` and `bloom` sit at the end of a line, `reverse` leads into one, `telephone` and `dry` last for the line.
6. **Say what is different, in feelings and in numbers, and stop.** You can't hear, so never say which is better. The singer compares them on the page at the same loudness, or blind, and exports the one they like.

Echoes follow the tempo of the song (`vocalfix song`). Without one they use a free time.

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
- `vocalfix send-back S` saves the result beside the file it was opened from, as `NAME tuned.wav`, with the same length and sample rate. Use it when they want the clip back in their DAW project. The original stays as it is. Running it again updates that same file, so they only reload it in the DAW.
- `vocalfix midi S notes.mid` writes the tuned notes, and `--tempo-only` the tempo map for a DAW.
- `vocalfix replace-take S cleaned.wav` swaps in a cleaned copy of the same recording and keeps every fix.
- `vocalfix check before.wav after.wav --reference singer.wav` compares any two files, `vocalfix mix vocal.wav beat.wav mix.wav` makes a quick mix, and `deliver` makes the same kind. `export --parts mix` is a plain sum without any polish, so don't compare it with those.

## In the app's window

Only when the singer wants to see or hear it in the editor, or a picture would settle a question. Edits belong on the command line.

- **Browser version:** `uv run --locked --project "$VOCALFIX_HOME" python -m vocalfix.app`, then open http://127.0.0.1:8770. **Sessions** lists what you made here, and `last` is under **Reopen last session**.
- **Mac app** (`dist/VocalFix.app` in the repository, if it was built): it has its own sessions, so make them with `--mac-app`. Quit the app before you change its sessions.
- **With computer-use tools:** ask for control of VocalFix only. The window must be on a normal desktop, not full screen or behind a full-screen app, or clicks don't arrive. Clicks and drags on the page work in the background. Key presses, menus and the macOS open and save windows may not, so open files and export from the command line. The browser version can be driven with browser tools instead.
- **What to look at** (or use `vocalfix picture`, which is quicker)**:** the reference is the pink line, the take blue, the result green. Zoom to the phrase in question. A green line that leaves the pink one, or jumps between two notes, is worth a listen.
