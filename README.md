# VocalFix

**The right notes. Still your voice.**

VocalFix is a local vocal editor for singers who want to tune a performance without losing the details that make it theirs. Correct pitch and timing, follow the melody of a reference vocal, and listen to every change before you commit to it.

[Get started](#get-started) · [Features](#features) · [User guide](guide/USER_GUIDE.md) · [Development](#development) · [Licenses](#licenses-and-model-sources)

![VocalFix pitch editor showing a vocal waveform, reference and corrected pitch curves, and the review panel](assets/vocalfix-editor.png)

## Why VocalFix?

Pitch correction is not just about putting every note on a grid. A slide into a note, a little vibrato, or a deliberate change in timing can be part of the performance. VocalFix helps you find places to listen again and gives you room to decide what to change.

Use it to polish an isolated vocal, adjust individual notes, or compare a cover against a reference vocal. On Apple Silicon, optional separation can extract a reference vocal from a full song. Your audio is processed locally; the editor runs in your browser on your own machine.

## Features

- **Pitch editing with control** — correct toward the song key or a reference, move notes by hand, or draw a custom pitch curve.
- **Reference-guided covers** — align your take with a reference vocal and aim for its notes or full pitch curve. Preserve some of your own movement when using reference notes.
- **Keep your expression** — adjust correction strength, vibrato, drift, note entry and exit; protect phrases you want to leave alone.
- **Tone per note** — EQ any note or adjust its individual overtones, or match a dull note to the rest of the take.
- **Timing edits** — pin syllables that are already in time and move the ones that need attention. You can edit timing on its own or alongside pitch.
- **Drums and mixed recordings** — move, tune and shape individual hits, or retime and transpose a whole recording, in stereo.
- **Listen before accepting** — compare the original and fixed take, review suggested fixes in batches, and check potential artifacts after rendering.
- **Mixing advice** — check a vocal against its backing and against songs you like: S sounds, missing presence, uneven phrases, space, balance and loudness, each with a move to try.
- **Vocal chain** — pick a feeling, such as airy, warm or in your face, and get a finished version fitted to your voice. Compare versions at the same loudness or blind, change any step, add echo throws and other moments, and export the parts with settings for FL Studio.
- **Hear it in context** — add a backing track, set the tempo, bars and chords, and use a click while editing. Export your vocal, a mix, or separate voice and breath files.
- **Doubles and harmonies** — keep several vocal tracks in one song, tighten them to the lead, build a harmony from it, edit notes on all of them at once, and export the mix or each track.
- **Optional lyric alignment** — paste English or Hindi lyrics to estimate word timings and preview timing suggestions against a reference.
- **Undo editor changes** — use the Undo button, Cmd+Z, or Ctrl+Z to step back through edits in the current session.
- **Multiple renderers** — compare HiFiGAN and TD-PSOLA.

## Get started

### Requirements

- [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/).
- Python 3.11. The project uses `uv` to manage its Python environment and dependencies.
- An internet connection for initial dependency and model downloads. The base models require approximately 276 MiB of download space.
- An isolated vocal recording. For cover matching, use an isolated reference vocal on a similar timeline, or enable the optional Apple Silicon song separator below.

### Install and run

```sh
git clone https://github.com/Sheiphan/VocalFix.git
cd VocalFix
uv sync --locked
uv run --locked python scripts/setup_models.py
uv run --locked python -m vocalfix.app
```

Open [localhost:8770](http://127.0.0.1:8770/) in your browser if it does not open automatically. On macOS, you can also double-click `VocalFix.command` after setup.

Model setup verifies downloaded files against pinned hashes. To check installed base models offline, run `uv run --locked python scripts/setup_models.py --check`. Set `VOCALFIX_MODELS_DIR` before setup and launch to use a different model directory. See the [model manifest](scripts/models.json) for sources and hashes.

### Your first edit

1. Open **New session**, add your isolated vocal, and select **Analyse take**. To make a cover, add a **Reference vocal** before analysing. To use a full song instead, install and enable [song separation](#extract-a-reference-vocal-from-a-song) first.
2. Choose a suggested issue or select a region on the timeline. Pick a target: song key, reference, your own notes, a drawn line, or **Keep pitch** for timing-only edits.
3. Select **Preview fix**. Compare the original and fixed audio, adjust strength and expression, and accept or discard the result. Protect any phrase you want batch fixes to leave alone.
4. Add a backing track if you want to listen in context, then select **Export WAV**. The export is a mono, 44.1 kHz, 24-bit vocal, starting at the same timeline position as your take; the backing track is not included.

For a detailed walkthrough, screenshots, keyboard shortcuts, and explanations of the editing tools, see the **[user guide](guide/USER_GUIDE.md)**.

## Use it from the command line

Everything the editor does to a recording also works without a window:

```sh
uv run --locked vocalfix inspect take.wav --reference singer.wav        # what it needs
uv run --locked vocalfix tune take.wav --reference singer.wav           # timing, levels, pitch, export and a before/after check
uv run --locked vocalfix tune take.wav --key "F minor" --style natural  # no reference
uv run --locked vocalfix audit vocal.wav --backing music.wav            # what a mixing engineer would change, and what is fine
uv run --locked vocalfix chain last --vibe warm                         # a finished version: compression, echo, reverb and more
uv run --locked vocalfix --help                                         # single steps: open, issues, fix, shape, undo, ...
```

`tune` saves a normal session, so you can open the result in the browser editor and go on by hand (add `--mac-app` to use the Mac app's sessions instead). Close a session in the app while you change it from the command line.

To choose between several takes, put them side by side. The results appear on the app's **Takes** page, where you listen and keep one:

```sh
uv run --locked vocalfix stage take1.wav take2.wav take3.wav --reference singer.wav --title "Verse 1"
uv run --locked vocalfix tune --stage last --style natural
uv run --locked vocalfix takes last --show
```

Every page also has a **chat**. It runs the Claude Code or Codex installed on your computer, with your own subscription, and gives it only VocalFix's tools for what is open. You hear each suggestion before anything changes. See [how to set it up](guide/USER_GUIDE.md#set-up-the-chat).

### Let an agent do it

The [VocalFix skill](plugins/vocalfix/skills/vocalfix/SKILL.md) teaches Claude Code and Codex how to tune a vocal the way you ask for it: how natural or tight, how close to a reference, to a key, chords or a beat.

- **Claude Code:** `/plugin marketplace add Sheiphan/VocalFix`, then `/plugin install vocalfix@vocalfix`.
- **Codex:** `codex plugin marketplace add Sheiphan/VocalFix`, then `codex plugin add vocalfix@vocalfix`. Inside a clone of this repository, Codex finds the skill by itself.

Then ask in your own words, such as "tune my_take.wav to singer.wav, but keep it sounding like me". The user guide shows [what to ask for and what to tell it](guide/USER_GUIDE.md#let-an-agent-tune-it-for-you).

The plugin also has a [vocal mix skill](plugins/vocalfix/skills/vocal-mix/SKILL.md). It checks a vocal, alone or in a finished mix, and tells you what to boost, cut, compress or leave alone, with settings for your DAW: "what would a pro change in this mix?" See [mixing advice](guide/USER_GUIDE.md#get-mixing-advice).

## Optional models

### Extract a reference vocal from a song

On an Apple Silicon Mac, install the optional local HTDemucs separator:

```sh
uv sync --locked --extra separation
```

Restart VocalFix, open **New session**, add your isolated take and a full song as the reference, and check **Extract vocals from a full reference song** before analysing. The first use downloads approximately 168 MB of model weights from Hugging Face into its cache; later uses can use the cached files. Separation runs locally and can take several minutes. Review the extracted reference: backing instruments, harmonies, or separation artifacts may affect pitch matching. The uploaded song is not modified.

When building the Mac app, install the extra before running the build command. The model is downloaded on first use rather than included in the bundle. Existing standalone app builds must be rebuilt to include the separator.

### Lyric alignment

Download the multilingual Whisper model (approximately 461 MiB):

```sh
uv run --locked python scripts/setup_models.py --with-lyrics
```

In **Review → Lyrics**, paste the words, select English or Hindi, and choose **Align words**. Hindi supports Devanagari and common romanized spellings. Auto / mixed selects Hindi when the supplied lyrics contain Devanagari and English otherwise. Estimates, unmatched words, ambiguous repeats, and low-confidence results are presented for review; recognition can also flag extra words. Alignment runs locally and results are available in the current editor session. With a reference loaded, **Timing suggestions** lets you preview a word shift, adjust its timing pin, and accept or discard the change.

## Apple Silicon Mac beta

After completing setup and installing Xcode Command Line Tools, build a personal macOS 13+ app with its own Python runtime and local models:

```sh
uv run --locked python scripts/build_macos_app.py
```

Open `dist/VocalFix.app` in Finder. Add `--with-lyrics` to the build command to include the lyric model after installing it; use `--replace` to rebuild an existing beta. The app supports **Reopen last session**, saves sessions in `~/Library/Application Support/VocalFix`, and keeps caches in `~/Library/Caches/VocalFix`.

## Local files and sessions

The browser editor stores sessions under `outputs/app/<session>/` and feedback in `outputs/app/feedback.jsonl`. Reopen earlier work from **Sessions**, including accepted fixes and the backing track. Recordings, downloaded models, generated files, and app builds are excluded from Git.

## Development

The browser editor and API are in [`vocalfix/app`](vocalfix/app). Audio processing is split across [analysis](vocalfix/analysis), [reference alignment](vocalfix/cover), [pitch targets](vocalfix/curve), and [rendering](vocalfix/render); [model adapters](vocalfix/models) load local weights. The [desktop wrapper](desktop) builds the Mac app, and [defaults.yaml](config/defaults.yaml) contains analysis and rendering settings.

Run the tests or use the existing scripts from the project root:

```sh
uv run --locked python -m pytest -q -rs
uv run --locked python scripts/analyze.py /path/to/vocal.wav
uv run --locked python scripts/repair.py /path/to/vocal.wav --region 1.0-1.8
uv run --locked python scripts/cover.py /path/to/mine.wav /path/to/reference.wav --mode both
```

The scripts write audio, reports, and plots under `outputs/`.

The synthetic tests run after `uv sync --locked`. The repair integration test also requires the base models and five local WAV clips from [GTSinger](https://huggingface.co/datasets/GTSinger/GTSinger): `tenor1/0003.wav`, `tenor1/0005.wav`, `alto2/0002.wav`, `alto2/0004.wav`, and `alto2/0005.wav`, placed under `test_audio/gtsinger/`. Pytest skips that test when the inputs are missing.

## Licenses and model sources

VocalFix builds on work from the following projects:

- [RVC](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI) — RMVPE pitch architecture. [MIT license](licenses/RVC-MIT.txt).
- [GAME](https://github.com/openvpi/GAME/releases/tag/v1.0.3) — note extraction workflow.
- [DiffSinger](https://github.com/openvpi/DiffSinger) — PC-NSF-HiFiGAN generator architecture. [Apache 2.0 license](licenses/DiffSinger-Apache-2.0.txt).
- [Whisper](https://github.com/openai/whisper) — optional multilingual model used for lyric alignment.
- [HTDemucs](https://huggingface.co/jasonvassallo/demucs-htdemucs-mlx) — optional Apple Silicon vocal separation, using the MLX conversion and `mlx-audiogen`. Review the model card and the separate terms for the weights and inference library.

**Model weights and dependencies have their own terms, separate from the licenses for their source code.** The downloaded [OpenVPI vocoder checkpoint](https://github.com/openvpi/vocoders/releases/tag/pc-nsf-hifigan-44.1k-hop512-128bin-2025.02) includes notices describing CC BY-NC-SA 4.0 terms; see `NOTICE.txt` in its model directory. Review all applicable terms for your intended use, especially before commercial use or redistribution.

VocalFix's own code is under the [MIT license](LICENSE). That does not cover the models and libraries it uses. Two matter most:

- **The HiFiGAN voice model is for non-commercial use** (CC BY-NC-SA 4.0). It is the default renderer, so check its terms before you use VocalFix for paid work.
- **[Parselmouth](https://github.com/YannickJadoul/Parselmouth), which the TD-PSOLA renderer uses, is GPLv3 or later.** This matters if you give others a built app that contains it.
