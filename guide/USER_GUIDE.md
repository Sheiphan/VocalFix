# VocalFix user guide

VocalFix is a pitch and timing editor for isolated vocal takes. It listens to your take, points out notes worth checking, and lets you fix them your way. You can pull notes to the song's key, match a reference singer, move notes by hand, draw the pitch line you want, or move a word onto the beat. Every change is a preview you can compare by ear before you accept it.

Once it's in tune, the [Vocal chain](#finish-the-sound-the-vocal-chain) page finishes the sound: level, S sounds, tone, compression, echo and reverb, fitted to your voice and to the feeling you want. When you're done, export files that line up with your DAW project.

Everything runs on your own computer. Your audio is never uploaded anywhere.

## Contents

- [Before you start](#before-you-start)
- [Find your way around](#find-your-way-around)
- [From raw take to finished song](#from-raw-take-to-finished-song)
- [Start a session](#start-a-session)
- [A tour of the studio](#a-tour-of-the-studio)
- [Listen and move around](#listen-and-move-around)
- [Review the issues VocalFix found](#review-the-issues-vocalfix-found)
- [Fix a phrase](#fix-a-phrase)
- [Center pitch across the take](#center-pitch-across-the-take)
- [Compare and fine-tune a preview](#compare-and-fine-tune-a-preview)
- [Move notes by hand](#move-notes-by-hand)
- [Shape, split and time individual notes](#shape-split-and-time-individual-notes)
- [Draw the pitch you want](#draw-the-pitch-you-want)
- [Shape your expression](#shape-your-expression)
- [Choose a renderer](#choose-a-renderer)
- [Fix many issues at once](#fix-many-issues-at-once)
- [Worth a listen: checks after each preview](#worth-a-listen-checks-after-each-preview)
- [Protect a phrase and mark problems](#protect-a-phrase-and-mark-problems)
- [Align lyrics to word timings](#align-lyrics-to-word-timings)
- [Move words onto the beat](#move-words-onto-the-beat)
- [Backing track, beat grid and click](#backing-track-beat-grid-and-click)
- [Doubles and harmonies: several tracks](#doubles-and-harmonies-several-tracks)
- [Percussion and mixed recordings](#percussion-and-mixed-recordings)
- [Match a reference vocal (covers)](#match-a-reference-vocal-covers)
- [Your fixes](#your-fixes)
- [Export your take](#export-your-take)
- [Compare takes and keep one](#compare-takes-and-keep-one)
- [Finish the sound: the vocal chain](#finish-the-sound-the-vocal-chain)
- [Feedback, sessions and the Mac app](#feedback-sessions-and-the-mac-app)
- [Chat with Claude Code or Codex](#chat-with-claude-code-or-codex)
- [Let an agent tune it for you](#let-an-agent-tune-it-for-you)
- [Get mixing advice](#get-mixing-advice)
- [Use the command line](#use-the-command-line)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Tips and troubleshooting](#tips-and-troubleshooting)

## Before you start

- **Use an isolated vocal.** VocalFix works on one voice with no music behind it: a dry lead vocal or a stem exported from your DAW. Reverb and doubled parts make the pitch harder to read.
- **Open the app.** In the browser version, start VocalFix (see the project README for setup) and it opens at `http://127.0.0.1:8770`. The Mac app opens in its own window.
- **Know what you can open.** WAV, MP3, FLAC, AIFF and M4A all work.

## Find your way around

VocalFix opens on **Home**. The first time, that is the **New session** screen. After that, Home shows what you have:

![Home: the last song at the top, three ways to start, and earlier work below](images/44-home.png)

- **Your last song** is at the top. Hear it, open it in the editor, or go straight to its vocal chain.
- **Start something new:** **Tune a vocal**, **Record a take** or **Compare takes**. You can also drop a file anywhere on the page.
- **Earlier work** lists your other songs and sets of takes, newest first. **▶** plays the recording as you sang it, so you can tell two songs with the same name apart. Each row says how far you got: the number of fixes, and the versions in the vocal chain. Click either one to go there.

The bar at the top is the same on every page, and the line under a name shows where you are:

| | |
| --- | --- |
| **Home** | Everything you have worked on |
| **Takes** | [Compare several takes](#compare-takes-and-keep-one) of one part, and keep one |
| **Editor** | Fix pitch and timing, note by note if you like. Without an open song, it opens the last one |
| **Vocal chain** | [Finish the sound](#finish-the-sound-the-vocal-chain): tone, compression, echo and reverb |
| **New** | Start a [new session](#start-a-session) |
| **Chat** | [Say what you want](#chat-with-claude-code-or-codex) in your own words |
| **Help** | A short tour, and the keyboard shortcuts |

## From raw take to finished song

You can use any part of VocalFix on its own. For a whole song, this order works best, because each step makes the next one easier:

1. **Record a few takes, dry.** No reverb, and headphones on, so no music gets into the microphone. A good take beats any fix.
2. **Choose a take.** Put them side by side on the [Takes page](#compare-takes-and-keep-one), tune them all, and keep the one that feels best. Start with **Natural**.
3. **Fix what still bothers you.** Open it in the editor and go through the [issues](#review-the-issues-vocalfix-found). Leave slides and small flaws that sound like you.
4. **Finish the sound.** Open the [Vocal chain](#finish-the-sound-the-vocal-chain) page, make two or three versions with different feelings, and keep the one you like at the same loudness.
5. **Move to your DAW.** Export it and place the files at the start of your project. Take the **Finished** file as it is, or put your own effects on the **Prepared** one.
6. **Check the mix.** Export your mix and [ask what a mixing engineer would change](#get-mixing-advice). After each round, compare it with the last one. This catches the most common mistake: a good idea taken too far.
7. **Stop after two or three rounds.** Listen on a phone, in a car and on headphones. If you like it, it's done.

Where to ask for help along the way:

| You want | Use |
| --- | --- |
| Tuning, timing, a softer or warmer line, or a finished sound for what you have open | The [chat](#chat-with-claude-code-or-codex) inside VocalFix |
| Advice on a whole mix, whole songs, harmonies, or work on files on your computer | [Claude Code or Codex in a terminal](#let-an-agent-tune-it-for-you) |
| Full control over one note | The editor, by hand |

## Start a session

![The New session screen with its drop zone for your vocal](images/01-welcome.jpg)

1. Click **New**, then drop your vocal onto **Drop your vocal here**, or click **Browse files**.
2. Optional: for a cover, add the original singer's isolated vocal under **Add reference vocal**. VocalFix lines it up with your take (see [Match a reference vocal](#match-a-reference-vocal-covers)).
3. Click **Analyse take**. VocalFix finds the pitch, the notes, the key and your tuning offset, then lists the spots worth checking.

For anything other than a voice, choose **Analyse as → Percussion** or **Mixed audio** first. See [Percussion and mixed recordings](#percussion-and-mixed-recordings).

![A take chosen and ready to analyse](images/02-welcome-ready.png)

To swap a file, click it to replace it, or use × to remove it. **Help** at the top gives a short tour, and **Keyboard shortcuts** at the end of it lists every key.

![How it works: a short tour inside the app](images/26-how-it-works.png)

### Record a take

Click **Record a take** on Home, or **Record a take instead** on the New session screen. Choose a microphone, set a tempo and count-in, and add a backing track if you want to sing along. **Keep the metronome on while recording** helps when there is no beat to follow. Wear headphones, so only your voice is recorded. Listen back, then click **Analyse this take**. The first time, your browser or Mac asks for microphone access.

### Reopen earlier work

Click **Home**, then a song under **Earlier work**. **Find by name** appears once you have more than four. Accepted fixes are saved as you go. The **⋯** menu of a song has:

- **Rename.**
- **Save a copy** puts everything in one file, with every track if the song has several, to back up or move to another computer. **Open a session file** brings it back.
- **Replace the audio** swaps in another version of the same recording, such as a cleaned one of the same length, and keeps your notes and fixes. It is there for the song you have open.

## A tour of the studio

![The studio with its main areas numbered](images/03-studio-overview.jpg)

1. **The pages.** Home, Takes, Editor and Vocal chain. New, Chat and Help are on the right. See [Find your way around](#find-your-way-around).
2. **Files and key.** Your take, the reference vocal and a backing track. Click one to add or replace it. Next to them are the detected key, your tuning offset (in cents from A440) and the number of notes. **Add track** adds [doubles and harmonies](#doubles-and-harmonies-several-tracks). The live spectrum on the right follows whatever is playing.
3. **Transport.**
   - Play or stop.
   - Choose what you hear: **Mine** (your take), **Reference** (the lined-up reference, in a cover) and **Fixed** (the preview or your accepted fixes).
   - **Loop**, **Backing** and **Click**, and the clock.
4. **Tools.** **Select** (S), **Move notes** (N), **Draw** (G) and **Timing** (T). Then the note snap menu, a speaker button for hearing notes as you drag them, **Undo**, and zoom out, fit and zoom in.
5. **Timeline.** It has three lanes:
   - **Wave**: your waveform.
   - **Issues**: a coloured block for each issue VocalFix found.
   - **Piano roll**: your pitch (blue), the detected notes (purple blocks), and any target pitch (green).
6. **Show.** Turn layers on or off, such as notes, issues, your marks, the scale, beats, sibilants, the reference or other tracks, and the measured **Rendered pitch**.
7. **Guide bar.** A one-line hint for what to do next. It changes with the tool and the step you're on. With notes selected, links such as **Shape** and **Tone** appear beside it.
8. **Pitch correction.** The selected range, the target pitch, the strength and other settings, and **Preview fix**. **Correct Pitch**, **Note tools** and **Song setup** open from here too.
9. **Review.** Four tabs: **Issues**, **My marks** (marks and protected phrases), **Fixes** (accepted fixes) and **Lyrics**.
10. **Export.** Save the finished take as a WAV, or go on to the [Vocal chain](#finish-the-sound-the-vocal-chain).

## Listen and move around

![Looping a selection, with the loop counter in the transport](images/04-listen.png)

- **Select a range.** Drag across the timeline with **Select** (S). The selection's length shows at the top. Click without dragging to move the playhead.
- **Play.** Press **Space** to play the selection from the source you used last. With nothing selected, playback starts at the playhead.
- **Switch what you hear.** Press **1** (Mine), **2** (Reference) or **3** (Fixed). Switching while playing keeps your place, so you hear the same word before and after.
- **Loop.** Press **L**. The counter beside Loop shows the pass you're on.
- **Zoom.** Press **Z** to zoom to the selection and **F** to fit the whole take; **+** and **−** step in and out. ⌘ or Ctrl + scroll zooms where the pointer is, and plain scrolling moves along the take.
- **Calm the screen.** Click the spectrum to turn playback animation off or on.

## Review the issues VocalFix found

![The Issues list with one issue selected](images/05-issues.png)

Each issue has a type, a time range and a reason, such as "unsteady by 21 c once vibrato is removed". **Likely** issues (red) are clearer than **Check** issues (amber).

| Issue | What it means |
| --- | --- |
| Off key | The note sits between the notes of the detected key. |
| Shaky pitch | The note wobbles more than natural vibrato would. |
| Pitch drift | The note slides up or down while you hold it. |
| Slow to land | You took a while to settle on the note. |
| Pitch mismatch | In a cover, the note is sharp or flat of the reference singer's note. |
| Unclear pitch | The pitch trackers disagree here (breath, creak or a doubled note). Listen before fixing. |

- Click an issue, or press **]** and **[**, to select its range. The **Pitch correction** panel then shows the reason.
- **▶** plays just that issue.
- **Dismiss** hides an issue that sounds fine to you. It's saved as feedback to help tune detection.
- The bar under the tabs shows how many issues you've fixed.

## Fix a phrase

![The Pitch correction panel](images/06-pitch-correction.png)

1. Select a range: an issue, or any phrase you drag across.
2. Choose a **target pitch**:
   - **Song key** pulls each note toward the nearest note in the detected key.
   - **Reference** matches the reference singer (only when you've added one).
   - **My notes** uses the notes you [dragged to a new pitch](#move-notes-by-hand).
   - **Drawn line** follows a line you drew with [Draw](#draw-the-pitch-you-want).
   - **Keep pitch** leaves your pitch alone. Use it to [change timing only](#move-words-onto-the-beat).
3. Set **Strength**. At 100% notes move all the way to the target. The default, 80%, keeps some of your own pitch, which usually sounds more natural.
4. Click **Preview fix** (P).

The line under the targets explains what the chosen target will do. If something is missing, for example no moved notes yet, it says so and links the tool you need.

## Compare and fine-tune a preview

![The preview card: Before and After, Strength, Accept and Discard](images/07-preview-ready.png)

When the preview is ready, the panel becomes **Compare**:

- **Before** and **After** (or **C**) switch between your take and the fix without losing your place.
- Move **Strength**, click 60%, 80% or 100%, or press **,** and **.** to change it in 5% steps. The audio updates in place a moment later, from the same spot in the loop.
- The status shows what you're hearing. **Updating to 60% · hearing 80%** means the new version is on its way. **Accept** waits until the audio matches the slider.
- **Adjust settings** opens every other setting. Changes there also apply to the preview as it plays.
- **Accept fix** (Enter) adds the fix to **Fixes**. **Discard** (D) throws the preview away.

![While Strength changes, the slider shows the update in progress](images/08-strength-updating.png)

The dashed green line shows the new target straight away, before the audio catches up:

![The dashed draft line next to the current target](images/08b-draft-line.png)

Going back to a strength you've already heard is instant: VocalFix keeps your last few versions.

## Center pitch across the take

![The Correct Pitch window, set to the song key](images/37-correct-pitch.png)

1. Click **Correct Pitch** in the pitch correction panel. Choose **Whole take**, **Selected range**, or **Selected notes**. To supply a selection, drag out a time range or Shift-click the note blocks before opening Correct Pitch.
2. Set **Pitch center** to choose how far notes move toward the nearest semitone. Choose **Song key** to target scale notes, or **Chords** to target the notes of the chord playing at that moment. Chords at 100% flattens passing notes, so use it on selected notes rather than the whole take. **A440** corrects to standard tuning. **Detected take tuning** keeps the tuning offset measured in the recording.
3. Set **Drift reduction** independently to reduce slow pitch wander while keeping vibrato and scoops.
4. Click **Preview correction** to listen, then **Accept fix** to keep it or **Discard** to revert. Reopen **Correct Pitch settings** to revise the same pass.

Correct Pitch skips protected phrases, notes with uncertain pitch, and notes covered by existing pitch edits. Turn on **Include notes you already corrected** to center those too, on top of their fix. **Correct larger errors first at low amounts** moves the worst notes further than the nearly right ones. You can still drag individual notes or draw a contour over the correction afterward.

## Move notes by hand

![A note dragged up a semitone with Move notes](images/09-move-notes.png)

1. In the default **Select** tool, grab a note and drag it up or down. It snaps to semitones in your take's own tuning. Hold **Shift** for 1-cent steps.
2. Release the note to render and play a preview. The moved note turns orange, shows its new name and sets the **My notes** target.
3. Use **Before** and **After** to compare, then choose **Accept fix** or **Discard**. Double-click a moved note to reset its target to what you sang.

Drag horizontally or start in empty space to select a phrase. For keyboard note editing, choose **Move notes** (N). **←** and **→** focus the previous or next note, **↑** and **↓** move it a semitone, and **Shift + ↑/↓** moves it 1 cent.

To move several notes together, **Shift**-click their note blocks, or drag across a phrase and click **Select notes in range**. Drag any highlighted note up or down. All selected notes move by the same pitch step, then play in one preview. Click empty space to clear the group.

For a precise target, select a note and open **Note inspector**. Enter a note name with optional cents, such as `A3 +25c`, or a frequency, such as `220 Hz`. Use **Relative cents** to shift the selected notes by the same amount. Click **Preview pitch** to listen. At 100% Strength the correction uses the full requested shift.

The note snap menu offers **Chromatic**, **Song key**, **Chords** (once you have entered some), and **Free pitch**. The grids use your take's detected tuning. **Center on grid** in the inspector centers each selected note on the active grid and previews it. With **Free pitch** selected, the button uses the chromatic grid. You hear the pitch as you drag a note; the speaker button in the toolbar turns that off.

## Shape, split and time individual notes

**Select notes.** In **Move notes** (N), drag a box around notes, **Alt**-drag to paint over them, click a pitch on the left ruler, or use the **Select notes…** menu (same pitch, off key, quiet, short and more).

**Timing and length.** In **Move notes**, drag a note sideways to move it, or drag an edge to change its length. A note that touches its neighbour shares that boundary, so both follow. Hold **Shift** to ignore beat snapping.

**Shape.** Select notes and click **Shape** under the roll:

- **Pitch movement:** vibrato (below 0% inverts it), drift, entry and exit.
- **Level:** gain, fades and their shape, nearby sibilants and breaths, and mute.
- **Tone and time:** formant (tone without pitch), start, end and attack speed.

![The Shape window with vibrato, gain and fade-in changed](images/39-shape.png)

Each changed setting has its own reset. With several notes selected, only the settings you touch change. The result is a preview: compare it, then accept or discard it.

**Tone.** Select notes and click **Tone** under the roll. The graph shows how they were sung, and a green line shows roughly how they will sound:

- **EQ:** drag the eight points to boost or cut parts of the sound, or start from a preset such as **Warmer** or **Less nasal**. **Match the other notes** sets the EQ so a dull or harsh note sounds closer to the rest of its track.
- **Overtones:** raise or lower each overtone of the sung pitch. 1 is the pitch itself. These follow the note as its pitch moves and leave consonants and breaths alone.

![Tone: the EQ points over a note's spectrum](images/40-tone-eq.png)

![Tone: a level for each overtone](images/41-tone-overtones.png)

You can type values under the graph too, and double-clicking a point resets it. Tone doesn't change the pitch or timing. Percussion hits have EQ only.

**Fix the detected notes.** **Split** cuts at the playhead and **Merge** joins neighbours. **Alt**-double-click also splits, and **Alt**-dragging an edge moves the boundary without changing the audio's timing. In **Shape**, correct a wrong octave, split a trill, or choose how the pitch glides into the note. **Hard separation** removes the glide.

**Copy, paste and duplicate.** Select notes in **Select** or **Move notes**, then use the links under the roll or **⌘C**, **⌘V** and **⌘D** (Ctrl on other keyboards). Paste puts them at the playhead, over whatever was there; Duplicate repeats them right after themselves. Pasted notes are teal: drag one sideways to move it, up or down to transpose, or press **Backspace** to remove it. Later fixes to the original notes carry over to the copies.

**Scrub.** Drag along the time ruler under the roll to hear the take as you move.

**Musical start.** A note that begins with a consonant is felt to start on its vowel, so quantizing and beat snapping line up the vowel. Turn on **Show → Note details** to see each start as a small triangle. To change one, put the playhead there, open **Shape** and click **Set at playhead**.

**Scale rows.** The roll shades notes outside the song key and marks the tonic. Turn it off with **Show → Scale**.

**Note tools** works on the selected notes, or the whole take if none are selected:

| Tool | What it does |
| --- | --- |
| Level the volume | Raises quiet notes and lowers loud ones, separately. Very quiet sounds, such as breaths, are left alone |
| Quantize timing | Moves notes toward the song's beats, another tempo, or the reference vocal, matching each syllable to the same one in the reference |
| Balance sibilants and breaths | Turns them up or down. Show them with **Show → Sibilants**. To correct the detection, select the sound first, then mark it as a sibilant, a breath or neither |
| Vary for a double | Adds small random pitch and timing changes to what the notes already have, so a harmony stays a harmony |
| Length and arrangement | Adds time at the playhead, takes out the selection, or adds room at the end. See [Make the take longer or shorter](#make-the-take-longer-or-shorter) |
| Scale and tuning | Sets the key, a custom scale and concert A for issues, snapping and Song key. It suggests likely keys and scales, using your chords if you entered them. Choose **From the playhead on** for a key change, or a just, Pythagorean or custom tuning. A custom tuning is 12 numbers in cents, one for each semitone up from the tonic. |
| Detection settings | Sets how far off a note must be to become an issue, and how readily sibilants and breaths are found |

In **Scale and tuning → Stretch tuning**, set offsets in cents from A0 through A8 or start with **Piano preset**. VocalFix interpolates between the octave offsets and keeps the stretch at A4 at zero. Song key and chord snapping, issue detection, and Correct Pitch with the Song key or Chords grid use these offsets. **Clear stretch** restores even octave spacing.

Under **Export → What to export, name and folder** you can also export only the selected range, or the notes as MIDI.

## Draw the pitch you want

Use **Draw** (G) for slides, runs and bends that whole-note targets can't express.

1. Choose **Draw**, then drag across the piano roll to sketch the pitch you want.

   To keep the correction inside one note, turn on **Within note** and start the stroke on that note's block. The line stops at the note's boundary even if you drag past it.

   ![Drawing a pitch line across a note](images/10-draw-stroke.png)

2. When you let go, VocalFix smooths small pointer jitters and turns the stroke into a line with editable points. You can draw in either direction.

   ![The finished line with editable points, and Snap on](images/11-draw-line.png)

3. Refine the line:
   - drag a point to move it;
   - double-click the line to add a point;
   - **Alt**-click a point to delete it;
   - **Alt**-drag along a line to soften a local bend;
   - **Backspace** deletes the selected line;
   - draw over part of a line to redraw that stretch and blend into the existing line on either side.
4. Turn on **Snap** to pull points to semitones in your tuning. Hold **Shift** when placing a point or finishing a stroke to draw freely.
5. Click **Preview fix**. A drawn line starts at 100% strength, because a line you drew is an exact instruction.

While a drawn line is previewed, drag its points and the audio updates as it loops. **Glide** adjusts the blend into and out of the drawn line, including around breaths. Your own vibrato is kept on top of the line. Turn **Humanize** down to follow the line more closely. An accepted line is stored in its fix. Reopen the fix to edit it. **Discard** keeps your drawing.

## Shape your expression

Open **Expression & glide** under Strength, or **Adjust settings** during a preview.

![The Expression & glide settings](images/12-expression.png)

| Setting | What it does |
| --- | --- |
| Humanize | How much of your natural pitch movement to keep (vibrato, wobble, scoops). |
| Vibrato | Scale your vibrato: 0% removes it, 150% deepens it. The note's centre still comes from the target. |
| Drift | Keep the slow drift through the body of each note. 0% holds the note steady and keeps your vibrato. |
| Entry | Keep the scoop into each note. 0% lands straight on the note. |
| Exit | Keep the fall or slide at the end of each note. 0% holds the note to its end. |
| Glide | How gradually correction blends between notes, between touching fixes, and at the edges of a drawn line. The default is 90 ms. Larger shifts can take longer to ease in. |
| Shorten slow scoops into notes | Optional. Speeds up a long, slow approach to a note. |

**Drift**, **Entry**, **Exit** and the scoop option shape your own notes, so they work with **Song key** and **My notes**. **Vibrato** also works with **Drawn line** and **Reference notes**. **Keep pitch** changes no pitch, so it greys out the pitch settings.

## Choose a renderer

The renderer is the engine that re-sings your voice at the new pitch. Choose it from **Renderer** in the Pitch correction panel. During a preview, click a renderer chip in the card or press **R** to hear the same fix with the next one.

- **HiFiGAN** (recommended): natural and fast.
- **TD-PSOLA**: very fast; good for small corrections.

The renderer you accept with is saved with that fix, and one export can mix renderers.

## Fix many issues at once

Click **Preview fixes for N remaining issues** under the Issues list (Shift+P). Issues on the same phrase become one fix, so the list has one row per phrase.

![A batch of 14 fixes: one skipped, one with a check to listen to](images/31-batch.png)

- **Listen to a phrase.** Click its name, or use **[** and **]**. It loops with a little audio either side.
- **Keep or Skip each phrase.** **X** toggles the focused one. Skipped issues stay open for later.
- **Give one phrase its own settings.** **Adjust** opens its settings. While a phrase is focused, **Strength** applies to it alone; the label says which phrase. **Back to all phrases** returns to the whole batch.
- **Accept the batch.** **Accept N kept** accepts every phrase you kept.

![Strength for one focused phrase of a batch](images/32-batch-focus.png)

Batches leave out [protected phrases](#protect-a-phrase-and-mark-problems) and **Unclear pitch** issues.

## Worth a listen: checks after each preview

After each preview, VocalFix measures the new audio and lists spots worth a listen. These are suggestions only: a deliberate scoop or a quick run can look sharp on screen and sound right.

![Worth a listen, with suggested actions for the spot](images/33-checks.png)

| Check | What it means |
| --- | --- |
| Abrupt pitch change | The target jumps faster than you did at that point (at least 120 c in 30 ms). |
| Rendered pitch strays | The rendered audio is more than 60 c off the target for a moment, or an octave away. |
| Clipping | The fix peaks above full scale and would clip in the exported WAV. |
| Louder peak | The fix peaks at least 3 dB above your take in that phrase. |

- Click a check to loop just that spot.
- **Smooth this join** glides more slowly into the note and keeps your natural scoop.
- **Lower strength here** eases just that spot by 20 points. The rest of the phrase stays as it is.
- **Keep original here** skips that phrase in a batch.
- **×** dismisses the check when it sounds right. Dismissals are saved as feedback to help tune the checks.

Turn on **Rendered pitch** under **Show** to see the pitch measured from the preview (white dashes) next to the target (green):

![The rendered pitch measured from the preview, next to the target](images/34-rendered-pitch.png)

## Protect a phrase and mark problems

**Protect** a slide, run or ad-lib you love so that batch passes and timing pins leave it as you sang it.

1. Select the phrase and click **Protect this phrase** in the Pitch correction panel.

   ![Protect this phrase, under the target pitch](images/13-protect-button.png)

2. The phrase is hatched in blue on the timeline. A cyan bar marks it, and a purple bar marks a problem you've noted.

   ![A protected phrase (hatched) and a marked problem on the timeline](images/15-protected-on-timeline.png)

**Mark a problem** when something sounds wrong and you want to note it. Choose a type (Off pitch, Shaky, Sounds robotic, Timing, Something missing, Other), add a note if you like, and click **Mark**.

![Marking a problem in the selection](images/14-mark-problem.png)

Protected phrases and marks are listed under **My marks**. Click one to select it again, or × to remove it.

![The My marks tab](images/16-my-marks.png)

## Align lyrics to word timings

Install the [optional lyric alignment model](../README.md#lyric-alignment), then open a take and choose **Lyrics** in **Review**.

1. Paste the lyrics in the order you sang them. Repeat any chorus or line as it appears in the recording.
2. Choose **English** or **Hindi**. For Hindi you can paste Devanagari or common romanized spellings. **Auto / mixed** selects Hindi when the lyrics contain Devanagari and English otherwise.
3. Choose **Align words**. Select a time in the **Take** column to hear that word with a little context. If you loaded a reference, its times are shown on the reference recording's own clock.

VocalFix estimates the timings from the words you paste. An **Unmatched** row has no usable timestamp, and **Check match** gives you a lower-confidence time to audition. When VocalFix uses recognition to help align a longer recording or romanized Hindi, it can also show ambiguous repeats and extra words. Singing and language switches can make the timestamps less reliable. With a reference loaded, **Timing suggestions** compares confidently aligned word starts after accounting for the overall recording offset. Choose **Preview** next to a suggestion to hear the timing edit. Drag its pin with **Timing** or adjust the timing strength, then choose **Accept fix** or **Discard**.

## Move words onto the beat

Use **Timing** (T) when a word or syllable lands early or late.

1. Choose **Timing**. With a backing track loaded, its beats show on the timeline (see [Backing track, beat grid and click](#backing-track-beat-grid-and-click)).
2. **Pin the syllables that are already in time.** Click the waveform or the roll. A pin snaps to the nearest consonant or note start; hold **Shift** to place it exactly.
3. **Drag the late or early syllable** left or right. The pins on either side hold still, and so do the pauses at each end of the phrase.

   ![Dragging a pin: the label shows how far it moves](images/17-timing-drag.png)

4. A moved pin shows a dashed line where you sang it, an arrow, and how far it moves.

   ![Pins in place, one moved 149 ms later](images/18-timing-pins.png)

5. New pins select **Keep pitch**, which changes timing only. Choose another target to fix pitch and timing together: the pitch fix stays on its syllable. A **Timing** slider sets how far each moved syllable goes.

   ![Keep pitch with the Timing slider](images/19-timing-panel.png)

6. Click **Preview fix**. In the card, **Timing** sets how far each moved syllable goes: at 60%, a syllable you moved 149 ms moves 89 ms. You can drag a pin while the preview loops and the audio follows.

   ![A timing preview, eased to 60%](images/20-timing-preview.png)

   ![The label shows the shift you'll hear at 60%](images/21-timing-eased.png)

To make room, vowels and pauses stretch or shrink. Consonants and the start of each note keep their speed, so they stay crisp. Audio outside the phrase is untouched.

Select a pin with **Timing**, then choose **Remove pin** or press **Backspace**. You can also **Option/Alt**-click its handle. Reopen an accepted fix to adjust its pins, or remove the fix under **Review → Fixes** to take its timing change out of the audio.

## Backing track, beat grid and click

Add a backing track to judge a fix in the mix. Click **Add backing** at the top (or drop a file on it). It plays under **Mine** and **Fixed** on the same timeline as your take. It isn't used to analyse your take, and is only exported if you choose a mix.

![Backing and Click in the transport, with the backing level slider](images/35-backing-click.png)

- **B** turns the backing on or off. The slider beside it sets its level.
- VocalFix finds the backing's beats and draws them on the timeline, with half-beats when you zoom in.
- **Click** (K) plays a tick on every beat, so you can hear whether a word lands with the beat.
- With **Snap** on in the Timing tool, a dragged pin lands on the nearest beat or half-beat.

![Beat lines on the timeline with the Timing tool](images/36-beat-grid.png)

The backing doesn't play under **Reference**, which runs on its own time-stretched clock.

### Song setup: tempo, bars and chords

Click **Song setup** (Shift+T).

![Song setup with a set tempo and four chords](images/38-song-setup.png)

- **Beats from:** the backing track, or a tempo you type or tap. Say where bar 1 starts and how many beats a bar has. The ruler then counts bars, and the click, snapping, quantizing and MIDI export follow them.
- **Tempo changes:** with a set tempo, write `bar: BPM`, such as `9: 98, 17: 105`, or read them **From MIDI**. Put `~` before the BPM, such as `17: ~105`, to get there gradually from the change before. **Export → Export tempo map** gives your DAW the same tempo and bars.
- **Chords:** type one bar between each `|`, such as `Fm | G# | C#maj7 | A#m`. Two chords in a cell share the bar, a dot holds the last chord, and `N` means no chord. To set a chord for an exact range, select the range first.
- **Find in backing** suggests major, minor and seventh chords. It needs a backing track with instruments; a solo vocal doesn't contain chords. Check the result by ear.
- **Play the chords under the take** (J) gives you a guide while you edit. Click a chord above the roll to hear it.
- **Stretch the vocals to this tempo** appears when you change the tempo. Tick it and every vocal track is stretched to match: notes land on the new beats, vowels and pauses take up the difference, and pitch stays the same. Chords and fixes move too. Without it, only the bars change. Small changes sound best.

### Make the take longer or shorter

Choose **Note tools → Length and arrangement**.

- **Add time at the playhead** puts in bars, beats or seconds of silence. Everything after it moves later.
- **Take out the selection** removes it and moves everything after it earlier.
- **Add room at the end** gives you space to paste or move notes past the old ending.

Notes, fixes, chords, tempo changes and the song's other tracks move along, or choose **This track only**. A note near the cut stays whole and keeps the consonant that leads into it. Accept or discard a preview first. Your recording isn't changed, and **Undo** takes each step back until you close the session.

The backing track is never stretched, cut or moved, so after these changes it may no longer line up.

## Doubles and harmonies: several tracks

Click **Add track** at the top of the editor (Shift+V). One song can hold a lead and any number of doubles and harmonies. They share its tempo, chords, key and backing track, and each keeps its own notes, fixes and undo steps.

- **From a file** adds a recording. With **Line a file up** on, VocalFix matches its attacks to the lead's and shifts it if needed. If it isn't sure, it says so and leaves the file as it is.
- **Record** plays the song's other tracks and the backing while you sing. Wear headphones.
- **Make a harmony** copies the open track and moves the copy a third, fourth, fifth, sixth or octave away within the song's key. It is a preview, so accept or discard it. Moving far from the sung pitch sounds less natural.

Click a track's name above the toolbar to edit it. The others' notes stay visible behind yours, and play along unless you press **V**. In **Tracks** you set each one's volume, pan, mute and solo; double-click a slider to reset it. **Remove** takes a track out of the song but keeps it on **Home**.

![The Tracks window with a lead, a double and a harmony](images/42-tracks.png)

**Note tools** can follow another track: **Quantize timing → Another track** tightens a double to the lead, and **Harmony from another track** sets selected notes to an interval from it.

### Edit several tracks at once

Click **Edit all tracks** above the toolbar (Shift+E). Every track's notes can now be selected and dragged, together or one at a time. Click a note, Shift-click to add more, drag a box around several, or use **Select notes… → All**.

![Notes selected on three tracks at once, outlined in white](images/43-edit-all-tracks.png)

- Drag any selected note to move them all in pitch or time, or drag an edge to change their length.
- **Shape**, **Tone**, **Note inspector**, **Correct Pitch** and **Note tools** apply to everything selected. Leveling and quantizing work out each track separately.
- These changes are saved on every track right away, without a preview to accept. One **Undo** takes them back everywhere. If another track has newer fixes, VocalFix asks you to undo those first.

Splitting, merging, copying, drawing and timing pins still work on the open track only.

Under **Tracks → Export**, save the **Vocal mix** in stereo as you set it, or **Each track as a file**, all starting together. Both use accepted fixes only.

## Percussion and mixed recordings

Choose what the file is under **Analyse as** before you analyse it. Stereo files stay stereo in both modes: you hear, edit and export both channels together. Vocals are always edited in mono.

**Percussion** finds each hit.

- Drag a hit sideways to move it, or drag an edge to change its length. **Note tools → Quantize timing** moves hits toward the beat.
- Press **↑** or **↓** to move the selected hits a semitone, or add **Shift** for one cent. **Shape** has a **Pitch** slider too, next to level, fades and timing. A hit keeps its length and attack.
- **Note tools → Tune hits** moves toms, kicks and 808s to their nearest semitone, or to one note such as the song's root. Point at a hit to see the note it rings at. Hits without a clear note, such as most snares and cymbals, stay as they are.

**Mixed audio** works on the whole recording. Move sounds with the **Timing** tool, and use **Note tools → Length and arrangement** to add or take out time.

**Note tools → Transpose** works in both modes. It moves the selected range, or the whole recording if nothing is selected, by semitones and cents without changing its speed. Small moves sound best: beyond a few semitones, voices and instruments start to sound unnatural.

## Match a reference vocal (covers)

For a cover, add the original singer's isolated vocal before you analyse. The reference doesn't have to start at the same time: VocalFix lines it up with your take. If you sing an octave above or below it, even in only some phrases, your octave is kept. If you only have the full song, tick **Extract vocals from a full reference song**. It needs an Apple Silicon Mac and [a one-time setup](../README.md#extract-a-reference-vocal-from-a-song).

![Your take and the reference, ready to analyse](images/27-welcome-cover.png)

After analysis you'll see:
- **Reference** in the transport (press **2**). It plays the matching part of the reference for your selection, and switching sources keeps your place.
- The reference's pitch (faint pink) and notes (pink outlines) in the piano roll. Hide them with **Show → Reference**.
- **Pitch mismatch** issues where you're sharp or flat of the reference's note.

![A cover session: your pitch in blue, the reference in pink](images/28-cover-overview.png)

![A pitch mismatch issue, zoomed in](images/29-cover-issue.png)

Choose **Reference** as the target, then pick what to match:

- **Reference notes** (the default) moves the centres of your notes toward the guide. Your pitch contour supplies the slides between notes.
- **Full pitch curve** copies the reference's whole curve, including its slides and vibrato.

![The Reference target with Match: Reference notes](images/30-reference-target.png)

To fix lateness too, choose **Note tools → Quantize timing → Reference vocal**. Each note moves toward the same syllable in the reference.

### Whole songs

- **Parts the reference doesn't sing**, such as an ad-lib or another song in a mashup, stay as you sang them when you match the reference. To tune them, select the part and choose **Song key**. If the part is in another key, put the playhead at its start and set the key in **Note tools → Scale and tuning** with **Applies to → From the playhead on**.
- **A reference separated from a full song** can carry leftovers of the music. **Full pitch curve** skips short leftovers and tracking slips, but check the busy spots by ear.
- **If you sang another melody on purpose**, protect that phrase before you fix issues in a batch, or VocalFix will pull it toward the reference.
- The first analysis of a song of a few minutes can take a minute or so. Reopening it later is quicker.

## Your fixes

Accepted fixes are listed under **Fixes**. Each one shows its target, strength and any changed settings, and the renderer if it isn't HiFiGAN.

![Three accepted fixes: Song key, Drawn line and Timing](images/22-fixes.png)

- Click a fix to reopen it. Its range, settings, drawn line or timing pins come back; change them and click **Preview changes**.
- **▶** plays the fix. **×** removes it.
- **Rate this fix**, under a single preview, lets you give a thumbs up or down and an optional comment.

## Export your take

![The Export panel with a file name and a DAW folder](images/23-export.png)

1. Optional: open **What to export, name and folder**. Choose the fixed take, a mix with the backing track, or your voice and its sibilants and breaths as two files. Give the file a name, or enter your DAW project's audio folder to save a copy there as well. VocalFix never overwrites a file: it adds a number instead.
2. Click **Export WAV** (E focuses it).

**Next: finish the sound in Vocal chain** takes the same vocal on to compression, echo and reverb. You don't have to export first.

![After export: the file name and Download again](images/24-exported.png)

The standard export is the whole take with every accepted fix, as a 44.1 kHz 24-bit WAV: mono for a vocal, stereo for a stereo percussion or mixed recording. It starts at the same point as your original take, so it lines up when you drop it into your DAW. A preview you haven't accepted is not included.

### Drag the result into your DAW

In the Mac app, you don't need to save and look for a file:

1. Drop your vocal into VocalFix, fix it and accept what you like.
2. Under **Export**, click **Get file to drag**. VocalFix saves `NAME tuned.wav` in the **VocalFix** folder in your **Music** folder.
3. Hold **Drag into your DAW** and drag it into your project.

If you change something later, click **Get file to drag** again. It updates the same file, so your DAW only has to reload it. Keep the file there while a project uses it, or let your DAW copy it into the project.

### Open a clip and send it back

You can also open an audio file straight from Finder: right-click it and choose **Open With → VocalFix**. A program that lets you pick another app as its audio editor can open clips in VocalFix the same way.

1. Fix the clip and accept what you like.
2. Click **Send back**, under **Export**. VocalFix saves `NAME tuned.wav` next to the file you opened, with the same length and sample rate. Your original is not touched.
3. Hold **Drag into your DAW** and drag it to where you want it, or click **Show in Finder**.

If you change something later, click **Send back** again. It updates the same tuned file, so your DAW only has to reload it. If that file was changed by something else in the meantime, VocalFix leaves it alone and saves a new one with a number.

Open the original or the tuned file again and VocalFix brings back the session with your fixes. If you record over the original, it starts a new session. A stereo vocal comes back with the same sound on both sides, because VocalFix works on one voice.

## Compare takes and keep one

When you have several takes of the same part, put them side by side on the **Takes** page. Each one gets tuned versions, you listen to them all, and you keep the one that feels right.

There are two ways to make the versions, and you can mix them:

| | How it works | Good for |
| --- | --- | --- |
| **In the app** | You choose a sound and click **Tune all** | A quick, even tuning of every take |
| **In the chat** | You say what you want in your own words, and Claude Code makes the versions on the same page | Changes to the tone, one line or one take, such as "warmer and airier" |

Either way, you do the listening and choosing. Nothing is final until you click **Keep**, and your original files are never changed.

### Do it yourself in the app

![The Takes page with three takes, a reference and a backing track, ready to compare](images/45-takes-setup.png)

1. Click **Takes** at the top of the window and drop your takes in, all at once if you like.
2. Add a reference vocal and a backing track if you have them. They can't be added later, so do it now. Give the part a name, such as *Verse 1*.
3. Click **Compare**. VocalFix lines the takes up with the first one and measures each as you sang it.
4. Without a reference, choose the song's key under **Key**. The keys that fit what you sang come first (see [Choose the key](#choose-the-key)).
5. Choose a **Sound** and click **Tune all**. Each take gets a tuned version under the one you sang. Tune again with another sound to compare more.

What each sound does:

| Sound | Without a reference | With a reference |
| --- | --- | --- |
| **Natural** | Moves notes part of the way to the key | Moves notes most of the way to the singer's notes, and timing part of the way |
| **Polished** | Moves notes closer to the key, with less drift | Follows the singer's whole pitch line, slides included, and their timing |
| **Tight** | Puts notes on the key, with less natural movement | Puts notes on the singer's notes and timing, with less natural movement |
| **Robotic** | Audible auto-tune | Audible auto-tune on the singer's notes and timing |

All of them also even out loud and quiet notes a little. Without a reference, only **Tight** and **Robotic** change the timing, and only if there is a backing track with a beat to follow.

### Choose the key

![The key picker with a best guess, and a hint that several keys fit equally well](images/48-takes-key.png)

Without a reference, the key decides where every note goes, and a wrong key pulls notes to the wrong place. VocalFix listens to all your takes together and suggests the keys that fit. A short part often fits several keys equally well: if you never sing an F, nothing in the recording says whether the song is in F minor or C minor. So it shows a hint until you choose.

- **You know the key:** choose it. All takes are then tuned to it, and an agent uses it too.
- **You don't know it:** the chords of your beat usually tell you. Otherwise, try the keys listed first. If they fit equally well, they often give the same result.
- **"May be wrong"** on a version means its key fits your singing clearly worse than others do. Choose another key and tune again.

All takes on a page also share one tuning, so they sit together with each other and with your backing.

### Ask in the chat

![The Takes page with the chat beside it: a request, the answer, and a button to hear the new version](images/49-takes-chat.png)

The chat is open on the right of the Takes page. Choose a version or loop a line, then say what you want: "Tune all takes, keep them natural", "Give this one a warmer, airier sound" or "Make the line I'm looping softer". New versions appear beside your takes, with a button under the answer to hear each one. The ones you've already heard stay as they are.

See [Chat with Claude Code or Codex](#chat-with-claude-code-or-codex) to set it up and for more to ask.

### Or use Claude Code in a terminal

The chat works on what is open. From a terminal, Claude Code or Codex can do more: open the takes for you, add harmonies, change the length of a song and export. [Add the skill](#add-the-skill) once, leave the Takes page open, and ask, for example:

- "Put `take1.wav`, `take2.wav` and `take3.wav` on the Takes page with `singer.wav` as the reference, and tune them all. Keep it natural."
- "Tune take 1 tighter, but leave 4 to 6 seconds as I sang it."

![A take with the version as sung, a Natural version, and a Warm and airy version made by an agent and kept](images/47-takes-agent.png)

New versions appear on the page as they are made. If you use the Mac app instead of the browser version, tell it so: the two keep separate sessions.

### Listen and choose

![Three takes with their tuned versions, looping one line, with the pitch graph on top](images/46-takes-compare.png)

- **Play and switch.** Press `Space` to play and `1` to `9` to switch versions, or `↑` and `↓` to step through them. The music carries on from the same place, and every version plays equally loud, so a louder one doesn't win by being louder.
- **Loop a line.** Drag across a wave. Press `Esc` to play the whole take again.
- **Compare with the song.** **Hear reference** plays the original singer from the same place, and **Backing** adds the music.
- **Look at the pitch.** The graph shows the chosen version in green, the take as you sang it in blue and the reference in pink.
- **Read the numbers.** *40 → 20 cents off* means the notes were 40 cents from the reference on average and are now 20 (100 cents is a semitone). Without a reference, they are measured against the key. They show closeness, not feeling, so let your ears decide. *Listen for a click* marks a spot worth checking, not a certain fault.

Click **Keep** on the one you want. It becomes a normal session: click **Open in editor** to go on with it, export it or drag it into your DAW. The other versions stay on the page, so you can still change your mind. **Discard** removes one you don't need.

To come back later, open **Takes** and choose the part from the list at the top.

## Finish the sound: the vocal chain

A tuned vocal can still sound unfinished: uneven, sharp, or dry. The **Vocal chain** page takes it the rest of the way. You say how it should feel, and get a finished version that is fitted to your voice. You compare versions, change what you like, and export.

Open a song, accept the fixes you want, and click **Vocal chain** at the top. Without an open song, the page lists yours to choose from. Your recording and your pitch fixes stay as they are. The first time, a whole song can take up to half a minute to measure.

![The Vocal chain page: feelings to choose from, and versions to compare](images/55-chain-page.png)

### Your first five minutes

1. Click **Clean**, then **Warm**, then the feeling your song has.
2. Drag across a line you know well, to loop it. Pick one with a few S sounds in it.
3. Press `1`, `2`, `3` and `4` to switch while it plays. If you have a beat, leave **Beat** on: a vocal that sounds great alone can still sit wrong in the song.
4. Click **Compare blind** and choose with your ears only.
5. Change one thing in the winner, such as **Amount** or the reverb. Listen again, and stop when you like it.
6. **Export** it. Take **Finished** if you want it as it is, or **Prepared** if you would rather use your own effects.

### Make a version

Click a feeling. Each click makes a new version next to **Tuned only**, so you can compare them.

| Feeling | What it does |
| --- | --- |
| **Clean** | The repairs, light compression and a little space. The safe start |
| **Airy** | Light and open, with a long, bright reverb |
| **Warm** | More body, a softer top, a dark reverb |
| **Intimate** | Close and nearly dry, with the breaths kept |
| **Melancholy** | Soft and dark, with long echoes between lines |
| **Dreamy** | Far away, with a very long reverb |
| **Energetic** | Forward and dense, with a short room |
| **In your face** | Loud, dense and gritty, nearly dry |
| **Background** | Softer and further back, for layers and ad-libs |
| **Lo-fi** | Like an old small speaker |

They are not fixed presets. VocalFix measures your vocal first: how loud your S sounds are, whether your vowels lack presence, how much your lines jump in level. If your S sounds are already sharp, for example, *Airy* adds no brightness to your voice and takes the air from the reverb instead.

**What I found in this vocal**, further down the page, lists what it measured:

![What I found in this vocal: loud S sounds, a dip in presence, and the times to listen to](images/60-chain-found.png)

Click a time to hear that spot. *Matters a lot* comes first when you decide what to work on. *Small* things are often fine as they are.

### Compare

![Six versions over the beat, with the volume of the vocal over it](images/58-chain-compare.png)

- **Play and switch.** Press `Space`, then `1` to `9`. The music carries on from the same place.
- **Loop a line.** Drag across a wave. `Esc` plays the whole song again.
- **Same loudness** is on, because a louder version always seems better. Turn it off to hear how near or far each one sits.
- **Beat** plays your backing track, if the session has one. **Vocal over the beat** sets how loud you sit in it: about +3 dB is usual for released pop, +1.5 sits in the track, +4.5 is up front.
- **Compare blind** hides the names and shuffles the versions. Click **I like this one**, and it tells you which it was. This is the best test there is.

![The blind test: Version A to F, with no names, waves or numbers](images/59-chain-blind.png)

### Change it

![The steps of one version, each with its reason and its controls](images/56-chain-steps.png)

Click a version to see its steps, from first to last. Each says why it is set the way it is.

- **Amount** makes the whole feeling stronger or weaker. The repairs stay the same. Start at 60%.
- **Turn a step off** with its box to hear what it does. If you can't tell, leave it off.
- **Move a control** and the sound follows a few seconds later, while it keeps playing. What you set by hand stays when you change the amount. **Undo my changes** brings back the fitted settings.
- **Copy** a version before you try something big.

What each step does, in the order it works:

| Step | What it does | Too much sounds |
| --- | --- | --- |
| **Low cut** | Removes rumble and breath thumps below your lowest note | Thin |
| **Even level** | Brings quiet and loud lines closer together, and turns breaths down | Flat, with no big moment |
| **S sounds** | Turns down sharp S and SH sounds | Like a lisp |
| **Presence** | Lifts the part of your vowels that makes words clear | Harsh or nasal |
| **Tone** | More or less body, bite and air | Muddy, sharp or hissy |
| **Compression** | Turns down the loudest moments, so the voice stays close | Squashed, with loud breaths |
| **Colour** | Warm distortion, for grit | Fuzzy |
| **Narrow sound** | Keeps only the middle, like a small speaker | Far away and dull |
| **Echo** | Repeats, in time with your song if it has a tempo | Busy, with words on top of each other |
| **Reverb** | The room around your voice | Washed out and far back |
| **Space between lines** | Turns echo and reverb down while you sing, and lets them open up in the gaps | Reverb that seems to pump |
| **Level in the song** | How near or far the version sits. You only hear it with **Same loudness** off | Sticks out, or gets lost |

A yellow line warns you when something may have gone too far, such as S sounds that got louder.

### Add moments

![Echo and reverb throws, each at its place in the song](images/57-chain-moments.png)

Moments are effects on one word or line:

| Moment | What it does |
| --- | --- |
| **Echo throw** | The last word echoes into the gap |
| **Reverb throw** | The last note opens into a long reverb |
| **Reverse swell** | A swell that leads into the first word |
| **Telephone line** | One line sounds like a small speaker |
| **Dry line** | Echo and reverb stop for one line |

**Suggest some** puts a few in the longest gaps. Listen to each with its play button, and turn off what you don't need. Three or four in a song are often enough. If it finds no gap that is long enough, it says so: choose a kind and a line yourself, and click **Add**.

Echoes follow your song's tempo. If there is no backing track with a clear beat, set the tempo under [Song setup](#song-setup-tempo-bars-and-chords).

### Ask in the chat

Click **Chat** and say how it should feel: "Airy but close", "Same as this one, but less reverb" or "Put an echo at the end of line 7". It adds new versions and leaves yours alone. See [how to set it up](#set-up-the-chat).

### Export for your DAW

![Choosing what to export, and the files it made](images/61-chain-export.png)

Choose the version, tick what you need and click **Export**. To save copies in your project as well, type its folder. Existing files are never overwritten.

| File | Use it for |
| --- | --- |
| **Finished** | The whole sound, in stereo. Place it and mix |
| **Prepared** | The repairs only, in mono: low cut, level, S sounds and presence. Put your own effects on this one |
| **Without space**, **Echo and reverb**, **Moments** | The finished sound in parts, so you can set the reverb's level in your DAW. Together they are the finished file |
| **FL Studio settings** | A text file with the same moves for FL Studio's own effects. It gets you close, not to the same sound |
| **Rough mix** | The finished vocal over your beat, to hear it in place. Not a master |

All files start with your take and are equally long, so drop them in at the start of your project. In the Mac app, you can drag each file from the page into your DAW.

### Good to know

- VocalFix can't hear whether it sounds good. It measures, and you decide.
- Use the finished file **or** your own chain on the prepared one, not both on top of each other.
- Versions are saved with the session, so they are there when you open it again. **Save a copy**, in the song's **⋯** menu on Home, takes them along to another computer.
- If you fix more notes later, your versions follow the new tuning.
- The chain works on one vocal. In a song with [several tracks](#doubles-and-harmonies-several-tracks), each track has its own versions. **Background** suits doubles.

## Feedback, sessions and the Mac app

- **Feedback.** Dismissed issues, dismissed checks, marked problems and fix ratings are saved on your computer to help tune VocalFix. In the browser version they're in `outputs/app/feedback.jsonl`.
- **Sessions.** Each session keeps a copy of your files in its own folder. Your original recording is never changed.
- **Mac app.** The app saves your accepted fixes, protected phrases and backing track as you work. On the next launch, your last song is at the top of **Home**.
- **Browser version.** It saves the same things. Reloading the page brings you back to **Home**, with your song at the top. Only a preview you haven't accepted is lost, and the browser asks first.

## Chat with Claude Code or Codex

Click **Chat** at the top of any page, or press `/`. You say what you want in your own words, and the agent does it with VocalFix's own tools.

### Set up the chat

The chat runs Claude Code or Codex on your computer, with **your own subscription**. You need one of them.

| | Claude Code | Codex |
| --- | --- | --- |
| **Account** | A Claude plan that includes Claude Code, such as Pro or Max, or an API key | A ChatGPT plan that includes Codex, or an API key |
| **Install** | `curl -fsSL https://claude.ai/install.sh \| bash` ([other ways](https://code.claude.com/docs/en/setup)) | `npm install -g @openai/codex` ([other ways](https://learn.chatgpt.com/docs/codex/cli)) |
| **Sign in** | Run `claude` in a terminal and follow the steps in your browser | Run `codex` in a terminal and choose **Sign in with ChatGPT** |

1. Open the **Terminal** app, paste the install command and press Return.
2. Run `claude` or `codex` once and sign in. Then close it.
3. Open VocalFix and click **Chat**. If you have more than one account, it asks which one to use. **Account**, under the message box, changes it later.

You don't need the [skill](#add-the-skill) for the chat: it brings its own instructions. VocalFix never sees your password. Every message counts towards your plan's limits, like any other use of Claude Code or Codex. An API key set in your terminal is only used if you choose it, since that may cost money or belong to your work.

If the chat says nothing is signed in, run `claude` or `codex` in a terminal and check that it answers there first.

### In the editor

![The editor with the chat on the right: two suggestions, each with buttons to hear it, use it or discard it](images/50-chat-editor.png)

Select a range first and say "this part", or ask about the whole take:

- "What needs fixing here?"
- "Fix the pitch in my selection, but keep it natural."
- "Make this line softer and a bit warmer."
- "The word at 4.2 seconds is late."
- "Even out the loud and quiet words."

The agent works on a copy, so your session doesn't change. Each suggestion comes with buttons:

- **This** and **Mine** play the suggestion and your own version, at the same place. While you listen, the suggestion's pitch is drawn in orange.
- **Use it** puts it in your session, with its fixes listed under **Fixes** like your own. **Go back** undoes that, until you change something else.
- **Discard** removes it.

If you changed the session after a suggestion was made, VocalFix asks before it replaces your changes. The chat covers the Review and Export column unless your window is wide. Close it with **×** to export.

### On the Takes page

It makes versions beside your takes, and you keep the one you like. See [Compare takes and keep one](#compare-takes-and-keep-one).

### On the Vocal chain page

It adds versions with a different feeling or setting next to yours. See [Finish the sound](#finish-the-sound-the-vocal-chain).

### On Home

![Home with the chat on the right: questions you can ask](images/51-chat-home.png)

Ask how something works, or for one of your sessions: "How do I match a reference singer?" or "Open the verse I worked on yesterday." It answers from this guide and gives you a button to open the session. It can't tune anything until a recording is open.

### Good to know

- **Each session and each set of takes has its own conversation.** **New chat** starts over. In the editor, that also discards suggestions you haven't used.
- **It can't hear.** It works from measurements and what you tell it, so say what you hear: "that's too airy, half as much".
- **It only has VocalFix's tools, for what is open.** It can't open your files, use your terminal, or keep, use, export or delete anything.
- **Stop** ends an answer half-way.
- **Sonnet** is quick and right for most requests. **Opus** thinks longer and uses more of your plan. Codex chooses its own model.
- **Your audio stays on your computer.** Your messages, file names, the measurements and any pitch pictures it looks at are sent to Anthropic or OpenAI, whichever you chose.

## Let an agent tune it for you

This is for working from a terminal. To ask for changes inside VocalFix, use the [chat](#chat-with-claude-code-or-codex).

With the VocalFix skill, an agent such as Claude Code or Codex works like a studio engineer. You say how you want to sound. It picks the settings, tunes the take, measures the result and fixes what's off. VocalFix does its audio work on your computer.

### Add the skill

The skill teaches the agent how to use VocalFix. You add it once. You need VocalFix on the same computer ([setup](../README.md#install-and-run)) and [Claude Code](https://code.claude.com/docs) or Codex, signed in to your own account.

**Claude Code:** start it with `claude` in a terminal, then type these inside it.

```
/plugin marketplace add Sheiphan/VocalFix
/plugin install vocalfix@vocalfix
```

**Codex:** run these in a terminal.

```
codex plugin marketplace add Sheiphan/VocalFix
codex plugin add vocalfix@vocalfix
```

Then:

1. Start a new session **in your VocalFix folder**, so the agent finds the program: `cd VocalFix`, then `claude` or `codex`. From another folder, tell it where VocalFix is.
2. Check that it works. Ask: *"Use the VocalFix skill. List my takes and sessions."*
3. Allow the `vocalfix` commands when it asks for permission.

If the agent can't find VocalFix, it asks before it downloads anything. To get a newer version of the skill later, run `claude plugin marketplace update vocalfix` and `claude plugin update vocalfix@vocalfix` in a terminal, then start a new session.

### Ask in your own words

A good first message says what you have, what is right, how it should sound and what to leave alone. Copy this and change the parts in capitals:

```
Use the VocalFix skill. My takes are TAKE1.wav, TAKE2.wav and TAKE3.wav, all of VERSE 1.
The reference is SINGER.wav and the beat is BEAT.wav. The key is F MINOR.
Make it sound NATURAL, and leave 8.5 TO 9.4 SECONDS as I sang it.
Put the versions on the Takes page so I can listen and choose.
```

You don't need all of it. Leave out what you don't have. You can drag files into the terminal to fill in their names.

| You want | Say |
| --- | --- |
| Several takes to choose from | "Tune the takes on my Takes page, keep them natural." |
| Warmth and air | "Give take 2 a warmer, airier sound." |
| Less of it | "That's too airy. Half as much." |
| Very close to the original | "Tune `my_take.wav` to `singer.wav`, as close as you can." |
| Your own character | "Match the original's notes, but keep it sounding like me." |
| No reference | "It's in F minor at 105 BPM. Make it tight and put it on the beat." |
| One note | "Only fix the note at 8.6 seconds. It should be an F." |
| One line | "Take 3, make the last line softer." |
| Another tempo | "I sang at 105 BPM but my beat is 95. Fit my vocal to it." |
| A harmony | "Add a harmony a third above, quiet and slightly to the right." |
| A second opinion | "Which take needs the least fixing, and where are the problems?" |

Times help: "at 0:42" gets you further than "somewhere in the middle".

### What to tell it

| Tell it | Why |
| --- | --- |
| Your take, as a dry vocal without music | Music and reverb make the pitch hard to read |
| What is right: a reference vocal, the written notes (MIDI), or the key | This decides where each note goes |
| How it should sound: natural, polished, tight or robotic | It uses polished if you don't say |
| The tempo, where bar 1 starts, and your backing track, if you have them | For timing and for mixes |
| What to leave alone | It keeps those parts as you sang them |

### Then listen

If you gave it takes to compare, open **Takes** in VocalFix. New versions appear there as the agent makes them, and you click **Keep** on the one you want. See [Compare takes and keep one](#compare-takes-and-keep-one).

For a single take, you get files: the tuned vocal, your take at the same loudness, and a report. With a backing track, you also get mixes. The agent can't hear, so it tells you which moments to check first. Answer in plain words, such as "too robotic", "still off at 0:42" or "I liked my own version there", and it changes only that. Your original file is never changed.

You can also open the result in the editor and go on by hand: it's on **Home**.

## Get mixing advice

Once a vocal is in tune, ask what a mixing engineer would change. The **vocal mix skill** measures your vocal and gives you a short list of moves, in the order to make them, with starting values for your DAW. It also says what is fine, so you don't fix what isn't broken.

This works in Claude Code or Codex in a terminal, not in the chat inside VocalFix. It comes with the VocalFix plugin: [add the skill](#add-the-skill) once, or update the plugin if you already have it.

### Prepare your files

| Give it | What you get |
| --- | --- |
| Your vocal, and the music without the vocal, as two files | The best answer, including how loud the vocal sits in the song |
| Only your vocal | Good advice for the vocal, nothing about the balance |
| Only the finished song | A rougher answer. It takes the vocal out first, which needs an Apple Silicon Mac and the [song separator](../README.md#extract-a-reference-vocal-from-a-song) |
| One to three songs whose vocal you love | Advice aimed at that sound. **This helps more than anything else.** Choose a voice and style close to yours |

- Export the vocal and the music **from the start of the project**, at the volume they have in your mix, so they line up.
- To plan your effects, export the vocal **without** them. To check a mix, export it **with** them.

### Ask

Open a terminal in your VocalFix folder, start `claude` or `codex`, and change the parts in capitals:

```
Use the vocal mix skill. My vocal is VOCAL.wav and the beat is BEAT.wav.
I love the vocal in LIKED SONG.wav. I use FL STUDIO.
I want it AIRY BUT CLOSE. What would a pro change?
```

You can drag files into the terminal to fill in their names. Say how it should feel, such as warm, sad, energetic, in your face or in the background, and which second bothers you most.

It runs a check like this one and explains it in plain words:

![A check of a vocal against a singer they like: five things to change, what is fine, and what it could not judge](images/52-mix-audit.png)

How to read it:

- **To change** is in working order, not in order of importance. Start with what matters **a lot** and is **strong**. Here, that is the S sounds and the missing presence near 3 kHz.
- **Sure: weak** or **fair** is only a hint. *Dry* can be exactly what you want.
- **Try** is a starting point. Part of any difference is simply another voice, so go about half-way, then listen.
- **Fine** means nothing odd was measured. Leave those alone.
- **Not judged** is what it can't know from these files.

Ask for the picture too:

![The same check as a picture: tone against the reference on top, level along the song below](images/53-mix-picture.png)

The top half compares the tone of your vowels (blue) with the singer you like (pink). The dip near 3.15 kHz is the missing presence. The lower half follows your song from start to end: each bar is a phrase, orange dots are the loudest S sounds, and purple marks are low thumps. Go to those times and listen.

### Let it make the first fixes

It never changes anything by itself. To have it do the part VocalFix can do, answer "do the level and the S sounds for me, and let me hear it first".

| VocalFix can do it | You do it in your DAW |
| --- | --- |
| Even out loud and quiet phrases | The beat and the other instruments |
| Turn down S sounds and breaths | The balance of the whole song |
| Tone, compression, echo and reverb, as versions on the [Vocal chain](#finish-the-sound-the-vocal-chain) page | Effects and plugins you already love |
| Pitch, timing, doubles and harmonies | The final mix and master |

It makes a file for you to hear first, and keeps the change only after you say yes. You can take it back later, and your original recording is never changed.

In the example above, turning S sounds down by 4 dB took them from -6.3 to -10.3 dB against the voice. The tone, the level and the space stayed as they were.

### Check your new mix

After you add effects, export again and ask:

```
Use the vocal mix skill. My new version is VOCAL V2.wav and the old one is VOCAL.wav.
Is it better, or did I overdo it?
```

![A comparison of two versions: what to look out for, and the numbers before and after](images/54-mix-compare.png)

**Look out** comes first. This new version went too far: the boost near 3 kHz was a good idea, but it is about twice too big, and it pulled the S sounds up with it. When that happens, **undo before you add**: halve the boost first, and only then treat the S sounds that are left.

Then compare by ear, at the same loudness, because the louder one always seems better. Ask for a copy of the new version that is as loud as the old one. If you still like the old one better, keep it, whatever the numbers say.

### Good to know

- **It can't hear.** It measures, so every point is a place to listen, not a verdict. It can't tell you that a song is ready for release.
- **Your audio stays on your computer.** The measurements, file names and your messages go to Anthropic or OpenAI, whichever you use.
- **If the agent answers without measuring,** say "use the vocal mix skill and run the check".

### Run the check yourself

You don't need an agent for the check itself:

```sh
uv run --locked vocalfix audit vocal.wav --backing music.wav --reference liked.wav --separate-reference --picture look.png
uv run --locked vocalfix audit new.wav --before old.wav --matched new-same-loudness.wav
```

Leave out `--separate-reference` if the reference is already a vocal on its own. `--matched` saves the new version as loud as the old one. To check a finished song, use `audit song.wav --separate`.

## Use the command line

Everything the editor does to a recording also works from the command line. Setup is in the [README](../README.md#use-it-from-the-command-line).

```sh
uv run --locked vocalfix tune take.wav --reference singer.wav --style natural --keep 8.5-9.4
```

| Style | How it sounds |
| --- | --- |
| natural | In tune, with your own movement and slides |
| polished | Clean. With a reference, it follows the singer's whole pitch line |
| tight | Steady notes, close to the beat or the reference |
| robotic | Audible auto-tune |

`--keep` leaves a part as you sang it. Some other useful commands:

| Command | What it does |
| --- | --- |
| `inspect take.wav --reference singer.wav` | Maps the song before you change anything: where you follow the reference, in which octave, and where you sing alone |
| `picture last pitch.png --range 57-93` | Draws your pitch, the reference and the result over each other |
| `notes last --range 57-75` | Lists each note: what you sang, what it is now, the reference's note, and how late it is |
| `chain last --vibe airy --amount 50%` | Makes a version on the [Vocal chain](#finish-the-sound-the-vocal-chain) page. `chain last` alone lists your versions and the lines you can put a moment on |
| `audit vocal.wav --backing music.wav` | Checks a vocal in its mix, as in [Get mixing advice](#run-the-check-yourself) |
| `mix vocal.wav music.wav out.wav` | Puts a finished vocal over a backing track, to hear it in place |
| `undo last` | Takes back the last change made from the command line |
| `send-back last` | Saves the result next to the file you opened, as `NAME tuned.wav`, for your DAW |
| `deliver last results` | Writes the tuned vocal, your take at the same loudness, and a report. With a backing track, it adds mixes |

Start each one with `uv run --locked vocalfix`. `tune` handles whole songs by itself: parts without a reference follow the key, and it lists the times worth a listen.

The result is a normal session, so you can open it here and go on by hand. Sessions made this way belong to the browser version, or to the Mac app if you add `--mac-app`. Quit VocalFix before you change one of its sessions from outside.

## Keyboard shortcuts

Use **Undo** in the editor's toolbar, or press **Cmd+Z** on Mac or **Ctrl+Z** on Windows and Linux. Undo restores edits within the active session, including accepted fixes and their previews.

Press **?**, or click **Help** and then **Keyboard shortcuts**, to see them in the app. Click a key there to change it. If another command uses that key, the two swap. The tables below list the defaults.

![The shortcuts window](images/25-shortcuts.png)

**Playback**

| Key | What it does |
| --- | --- |
| `Space` | Play or stop |
| `1` | Listen to mine |
| `2` | Listen to the reference |
| `3` | Listen to the preview or fixed take |
| `L` | Toggle loop |
| `B` | Play with or without the backing track |
| `K` | Click track on the beats |
| `J` | Play the chords under the take |
| `V` | Hear all tracks, or only this one |
| `Shift` + `V` | Tracks and mixer |
| `Esc` | Stop, or clear the selection |

**Files and export**

| Key | What it does |
| --- | --- |
| `O` | Open a take |
| `Shift` + `O` | Open a reference |
| `A` | Analyse |
| `E` | Go to Export WAV |

**Timeline and issues**

| Key | What it does |
| --- | --- |
| `⌘Z` / `Ctrl` + `Z` | Undo the last editor change |
| `⌘C` / `Ctrl` + `C` | Copy the selected notes |
| `⌘V` / `Ctrl` + `V` | Paste at the playhead |
| `⌘D` / `Ctrl` + `D` | Duplicate right after the selection |
| `Shift` + `E` | Edit notes on every track, or only this one |
| `Shift` + `T` | Song setup: tempo, bars and chords |
| `S` | Select tool |
| `N` | Move notes tool |
| `G` | Draw pitch tool |
| `T` | Timing tool |
| `Backspace` | Delete the selected drawn line, timing pin or pasted notes |
| `←` | Move cursor or focus previous note |
| `→` | Move cursor or focus next note |
| `Shift` + `←` | Extend selection left |
| `Shift` + `→` | Extend selection right |
| `↑` | Raise focused note a semitone |
| `↓` | Lower focused note a semitone |
| `Shift` + `↑` | Raise note by one cent |
| `Shift` + `↓` | Lower note by one cent |
| `[` | Previous issue, or previous phrase in a batch |
| `]` | Next issue, or next phrase in a batch |
| `-` | Zoom out |
| `+` | Zoom in |
| `Z` | Zoom to selected phrase |
| `F` | Fit the whole take |

**Review**

| Key | What it does |
| --- | --- |
| `P` | Preview a fix for the selection |
| `Shift` + `P` | Preview fixes for all issues |
| `C` | Switch between before and after |
| `,` | Lower the preview strength by 5% |
| `.` | Raise the preview strength by 5% |
| `X` | Keep or skip the focused phrase in a batch |
| `R` | Try the next renderer |
| `Enter` | Accept the preview |
| `D` | Discard the preview |
| `M` | Mark a problem |
| `Shift` + `1` | Show issues |
| `Shift` + `2` | Show my marks |
| `Shift` + `3` | Show fixes |
| `/` | Ask in the chat (on every page) |
| `?` | Show shortcuts |

**On the Takes and Vocal chain pages**

| Key | What it does |
| --- | --- |
| `Space` | Play or stop |
| `1` to `9` | Listen to that version |
| `↑` / `↓` | Previous or next version |
| `Esc` | Stop looping a part |

These keys can't be changed. Shortcuts pause while you type in a text field.

## Tips and troubleshooting

- **Start gentle.** Try 60–80% strength first, compare with **C**, and only go to 100% where it still sounds like you.
- **It sounds robotic.** Lower Strength, raise **Humanize**, or turn **Vibrato** back up. Try another renderer with **R**, and use **Rendered pitch** to see where the result departs from the target.
- **A sharp join between notes.** Use **Smooth this join** on the check, or raise **Glide**.
- **No issues found.** Your take may already be in tune. You can still select any phrase and fix it.
- **A word won't move.** Pin its neighbours first: without pins, the whole phrase flexes. Check that the phrase isn't protected.
- **No beat grid or click.** VocalFix couldn't find a steady beat in the backing. A track with clear drums works best.
- **In tune, but it doesn't sound professional.** That is usually the level, S sounds, tone or space, not the pitch. Open the [Vocal chain](#finish-the-sound-the-vocal-chain) page.
- **My chain versions all sound alike.** Raise **Amount**, or compare feelings that are far apart, such as *Intimate* and *Dreamy*. **Same loudness** also hides how loud each one is, on purpose.
- **The chain made me lisp.** Lower **S sounds** by 1 or 2 dB.
- **It sounds squashed, or the breaths are loud.** Lower **Compression**, or turn **Breaths** down under **Even level**.
- **I can't hear a difference between Tuned only and Clean.** That is a good sign: your vocal needed little. Try it over the beat before you add more.
- **The reference sounds out of place.** It needs to be an isolated vocal. A full mix won't line up well.
