# VocalFix

VocalFix is a local vocal pitch editor for isolated singing takes. It flags parts worth checking, lets you move individual notes or match a cover reference, and exports the edited take as a WAV for your DAW.

## Run on this Mac

Double-click [VocalFix.command](VocalFix.command), or run this from the project folder:

```sh
.venv/bin/python -m vocalfix.app
```

Open [VocalFix](http://127.0.0.1:8770/) in your browser. [FastAPI docs](http://127.0.0.1:8770/docs) show the live API. If you need to recreate the environment, run `uv sync --locked` with `uv` installed. The app uses Python 3.11 and local model files. See [model paths](docs/implementation-status.md#local-models) if you are setting up another copy.

## Apple Silicon Mac beta

Open the current `dist/VocalFix-Renderers.app` beta from Finder after closing any earlier VocalFix window. It runs in its own window with a bundled Python runtime and local model files, including SoulX-Singer. Accepted repairs are saved locally. Use **Reopen last session** on the next launch to continue editing. The app writes session data to `~/Library/Application Support/VocalFix` and analysis caches to `~/Library/Caches/VocalFix`.

To rebuild the three-renderer beta on this Mac, run `.venv/bin/python scripts/build_macos_app.py --with-soulx --output dist/VocalFix-Renderers.app --replace`. The build uses the locked environment, local model files, and Xcode Command Line Tools. This bundle is for personal testing on Apple Silicon. Sharing the app requires a separately tested distribution build.

## Repair a take

1. Choose an isolated vocal under **My take**, then press **Analyse**. The editor shows the waveform, pitch, detected notes, key, tuning offset, and flags.
2. Click a flag or drag over a region with **Select**. Choose **Song key**, or use **Move notes** to set a target and choose **Moved notes**. For fine adjustments, hold Shift while dragging a note.
3. Click **Preview repair** and compare the preview with **Mine**. **Accept** adds the repair to **Fixes** and makes it available for export. **Discard** restores the accepted version. Remove any accepted edit from the **Fixes** tab.
4. Click **Export WAV** to download the full mono, 44.1 kHz, 24-bit file from the same timeline start as the take. Optionally enter your DAW project's audio folder to save an extra copy there.

Use **Renderer** to choose **PC-NSF-HiFiGAN**, **TD-PSOLA**, or **SoulX-Singer (experimental)**. In the preview panel, click a renderer or press **R** to cycle through them on the same target pitch and range. **Accept** saves the previewed renderer with that repair. SoulX-Singer uses eight inference steps and a voice sample from your take. It can take longer as it re-synthesizes the vocal. [Listening comparison](outputs/compare_cover/listening_comparison/index.html)

Use **Preview eligible flags** to review a batch. The preview card lets you accept or discard the batch as a group. For individual decisions, preview each flag separately.

Press **Space** to play or stop the selected range using the last source you chose. With no selection, playback starts at the cursor. Press **?** or click **Shortcuts** for the full keyboard map. **[** and **]** move between flags, **P** previews, **C** compares, and **E** focuses Export WAV.

For a cover, add an isolated **Reference vocal** before pressing **Analyse**. Use **Reference** in the playback controls to hear the section aligned to your selection. The **Reference** pitch target offers **Reference notes** (the default, with some of your own movement preserved) and **Full pitch curve** (including the reference's slides and vibrato). A lead vocal stem on a similar timeline works best.

Use **Wrong** on a flag, **Mark a problem** on a selected region, or the preview rating buttons to save feedback. In the browser version, feedback goes to `outputs/app/feedback.jsonl` and sessions go to `outputs/app/<session>/`. After restarting the browser server, open and analyse the audio again to start a new session.

## Development

```sh
.venv/bin/python -m pytest tests -s
.venv/bin/python scripts/analyze.py test_audio/gtsinger/tenor1/0003.wav
.venv/bin/python scripts/repair.py test_audio/gtsinger/tenor1/0003.wav --region 1.0-1.8
.venv/bin/python scripts/cover.py test_audio/cover/mine.wav test_audio/cover/original.wav --mode both
```

These scripts save audio, JSON reports, or plots under `outputs/`. The [implementation status](docs/implementation-status.md) tracks the phase results and open work. The [prototype technical plan](docs/prototype-technical-plan.md) records the original design and acceptance targets.
