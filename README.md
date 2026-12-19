# VocalFix

VocalFix is a local vocal pitch editor for isolated singing takes. It flags parts worth checking, lets you move individual notes or match a cover reference, and exports the edited take as a WAV for your DAW.

New to VocalFix? The **[user guide](guide/USER_GUIDE.md)** walks through every feature with screenshots.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run these commands from the project folder. The project uses Python 3.11.

```sh
uv sync --locked
uv run --locked python scripts/setup_models.py
uv run --locked python -m vocalfix.app
```

The installer downloads about 276 MiB of files for RMVPE, GAME and PC-NSF-HiFiGAN into `models/`. TD-PSOLA is available through the Python dependencies. The app opens [the editor](http://127.0.0.1:8770/) in your browser. On macOS you can also double-click [VocalFix.command](VocalFix.command) after setup.

To add the experimental SoulX-Singer renderer, run the following command and restart the app. It adds about 1.4 GiB.

```sh
uv run --locked python scripts/setup_models.py --with-soulx
```

Setup checks SHA-256 hashes and downloads missing files. Add `--check` to verify installed files offline. Set `VOCALFIX_MODELS_DIR` before setup and launch to use a different model directory. The [model manifest](scripts/models.json) lists the pinned downloads, file locations and hashes.

## Apple Silicon Mac beta

After setup, install Xcode Command Line Tools and run the following command to build a personal macOS 13+ app with its own Python runtime and local models. Add `--with-soulx` to include the optional models after installing them.

```sh
uv run --locked python scripts/build_macos_app.py
```

Open `dist/VocalFix.app` in Finder. Use **Reopen last session** on the next launch to continue editing. The app saves sessions in `~/Library/Application Support/VocalFix` and caches in `~/Library/Caches/VocalFix`. Use `--replace` to rebuild an existing beta.

## Repair a take

A quick reference follows. For step-by-step instructions with screenshots, see the [user guide](guide/USER_GUIDE.md).

1. Choose **Browse files** or drop an isolated vocal onto **New session**, then press **Analyse take**. For a cover, add the reference before analysing. Use **How it works** for a quick tour.
2. Pick an issue in **Review** or drag across the timeline with **Select**. In **Pitch correction**, choose **Song key**, **Reference**, **My notes**, **Drawn line** or **Keep pitch** (timing only). To set a note yourself, use **Move notes** (N) and drag it vertically. Hold Shift for fine adjustments. To draw the pitch you want, use **Draw** (G) and drag across the roll. The stroke becomes a line of points you can drag. Double-click the line to add a point, Alt-click a point to delete it, Alt-drag to smooth, and press Backspace to delete the selected line. **Snap** pulls points to semitones in your take's tuning. The ends of a drawn line blend into what you sang, and a drawn line starts at 100% strength.
3. Click **Preview fix**. Use **Before** and **After** (or press **C**) to switch between your take and the fix without losing your place. Fixes start at 80% **Strength**. Move the preview's **Strength** slider, or press **,** and **.**, to ease the correction until your own slides come back. The dashed green line shows the new target right away, and the audio updates a moment later without losing your place. The card shows which strength you are hearing. **Accept** adds the fix to **Fixes** and enables export. **Discard** restores the accepted version. Click an accepted fix to adjust it, or remove it from the **Fixes** tab.
4. Click **Export WAV** to download the full mono, 44.1 kHz, 24-bit file from the same timeline start as the take. Under **File name and folder**, you can also enter your DAW project's audio folder to save an extra copy there.

In **Pitch correction**, open **Renderer** and choose **HiFiGAN** (recommended), **TD-PSOLA**, or **SoulX-Singer (experimental)**. While reviewing a preview, click a renderer in **Compare** or press **R** to cycle through them on the same target pitch and range. **Accept** saves the previewed renderer with that fix. SoulX-Singer uses eight inference steps and a voice sample from your take. It can take longer as it re-synthesizes the vocal.

Use **Preview fixes for N remaining issues** to review a batch. Issues on the same phrase become one fix. Click a phrase in the preview card (or press **[** and **]**) to loop it with a little context. **Keep** or **Skip** each phrase (**X**), or use **Adjust** to give one phrase its own strength or settings, then accept the kept fixes. To keep a slide, run or ad-lib as you sang it, select it and choose **Protect this phrase**: batch passes leave it alone. Protected phrases are listed under **My marks**.

Under **Expression & glide**, you can change parts of your own movement separately. **Vibrato** scales your vibrato (0% removes it, 150% deepens it). **Drift** keeps or flattens slow drift through a note while keeping the vibrato. **Entry** and **Exit** soften the scoop into each note or the fall at its end. While a preview is open, every setting under **Adjust settings** applies to what you are hearing, and the audio updates in place. While you preview a drawn line, dragging its points does the same.

To move a word onto the beat, use **Timing** (T). Click to pin the syllables that are already in time: a pin snaps to the nearest consonant or note attack, and Shift places it freely. Then drag a late or early syllable left or right. The pins either side hold, and so do the pauses at each end of the phrase. Vowels and pauses stretch or shrink to make room. Consonants and the start of each sung note play at their own speed, so they stay crisp. Alt-click removes a pin, and Backspace removes the selected one. A new set of pins selects **Keep pitch**, which changes timing only. Choose any other target to fix pitch and timing together: the pitch fix moves with its syllable. In the preview card, **Timing** sets how far each moved syllable goes, and dragging a pin while the preview loops updates the audio in place.

After each preview, **Worth a listen** points out spots to check: sharp pitch joins your take did not have, places where the rendered pitch strays from the target, and peaks that clip or jump. Click one to loop it, then try **Smooth this join**, **Lower strength here** (eases just that spot, not the whole phrase) or **Keep original here**, or dismiss it if it sounds right. These are suggestions only, and dismissals are saved with your feedback to help tune them. Turn on **Rendered pitch** under the editor to see the pitch measured from the preview next to the target. Use **Show** to hide notes, the reference, issues or marks when the view gets busy.

Add a **Backing** track at the top to hear a fix in the mix. Press **B** to switch it on or off and use the slider next to it for its level. It plays under **Mine** and **Fixed** on the take's timeline. VocalFix finds its beats: they show on the timeline, **Click** (K) plays a tick on each beat, and with **Snap** on a dragged timing pin lands on the nearest beat or half-beat. The backing is never exported. In the browser you need to add it again after reloading the page. The Mac app keeps it with the session, so **Reopen last session** brings it back.

Press **Space** to play or stop the selected range using the last source you chose. With no selection, playback starts at the cursor. Press **L** to loop, **Z** to zoom to a phrase and **F** to fit the whole take. The counter shows each loop pass. Click the live spectrum above the waveform to reduce playback motion. Press **?** or click **Shortcuts** for the full keyboard map. **[** and **]** move between issues (or between phrases in a batch), **P** previews, **C** switches between before and after, **T** picks the Timing tool, **B** toggles the backing track, **K** the click, and **E** focuses Export WAV.

For a cover, add an isolated **Reference vocal** before pressing **Analyse**. Use **Reference** in the playback controls to hear the section aligned to your selection. Switching between **Mine**, **Reference** and **Fixed** during playback keeps your place. The **Reference** pitch target offers **Reference notes** (the default, with some of your own movement preserved) and **Full pitch curve** (including the reference's slides and vibrato). A lead vocal stem on a similar timeline works best.

Use **Dismiss** on an issue, **Mark a problem in this selection** on a selection, or **Rate this fix** to save feedback. In the browser version, feedback goes to `outputs/app/feedback.jsonl` and sessions go to `outputs/app/<session>/`. After restarting the browser server, open and analyse the audio again to start a new session.

## Development

The browser editor and API live in [vocalfix/app](vocalfix/app). The processing code covers [analysis](vocalfix/analysis), [reference alignment](vocalfix/cover), [pitch targets](vocalfix/curve) and [rendering](vocalfix/render). The [model adapters](vocalfix/models) load the local weights. [desktop](desktop) contains the macOS wrapper. See [defaults.yaml](config/defaults.yaml) for analysis, repair and review-check settings.

```sh
uv run --locked python -m pytest -q -rs
uv run --locked python scripts/analyze.py /path/to/vocal.wav
uv run --locked python scripts/repair.py /path/to/vocal.wav --region 1.0-1.8
uv run --locked python scripts/cover.py /path/to/mine.wav /path/to/reference.wav --mode both
```

The scripts write audio, reports and plots under `outputs/`. Git ignores recordings, generated files, downloaded weights, local test data, virtual environments and app builds.

The synthetic tests run after `uv sync --locked`. The repair integration test also needs the base models and five local WAV clips from [GTSinger](https://huggingface.co/datasets/GTSinger/GTSinger). Under `test_audio/gtsinger/`, place `tenor1/0003.wav`, `tenor1/0005.wav`, `alto2/0002.wav`, `alto2/0004.wav` and `alto2/0005.wav`. Pytest skips this test when those inputs are missing.

## Model sources and credits

- The RMVPE adapter uses the pitch architecture from [RVC](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI). [MIT license](licenses/RVC-MIT.txt)
- Note extraction follows the [GAME ONNX workflow](https://github.com/openvpi/GAME/releases/tag/v1.0.3).
- The PC-NSF-HiFiGAN generator adapts [DiffSinger](https://github.com/openvpi/DiffSinger). [Apache 2.0 license](licenses/DiffSinger-Apache-2.0.txt)
- The optional ONNX renderer follows [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer). [Apache 2.0 license](licenses/SoulX-Singer-Apache-2.0.txt)

Downloaded weights have their own terms. The installer includes the [OpenVPI vocoder release](https://github.com/openvpi/vocoders/releases/tag/pc-nsf-hifigan-44.1k-hop512-128bin-2025.02) notices alongside its checkpoint. See `NOTICE.txt` in that model directory for the CC BY-NC-SA 4.0 terms.
