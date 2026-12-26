# Release, radio and rights

As of December 2026. Platforms change their rules, so check them before a release.

## Loudness and files

| Version | Start here | Why |
| --- | --- | --- |
| Streaming | About -10 LUFS, true peak -2 dBTP | Global top-10 songs averaged -8.3 LUFS in early 2024 (iZotope). Spotify plays at -14 and asks for -2 dBTP when a master is louder than that |
| Radio | About -12 LUFS, no clipping, light limiting, checked in mono | Stations process everything themselves. A crushed master comes out more distorted, not louder |
| For a mastering engineer | No limiter, peaks under -3 dBFS, 24-bit | Leaves the loudness to them |

- **-14 LUFS is the level services play at, not a target to master to.**
- Stop when the final limiter takes more than about 3 dB off the chorus. A bought beat is often limited already, so it breaks up sooner.
- Louder doesn't make a vocal more professional. Compare masters at the same loudness.
- Export WAV, 24-bit, at the project's own sample rate. From the same project, also export the instrumental, the vocal alone (dry and with effects), and a version with backing vocals only.
- For radio, ask the station what it wants.

Nobody can promise airplay or a chart place. That depends on the song, the performance, the rights and the promotion. If they ask whether it is ready, say what still stands out in the audit and what only ears can judge, and suggest a second opinion from a mastering engineer.

## Before a paid release

This is information, not legal advice. Raise it once, briefly, when they plan to release a cover, a mashup or something sung over another person's beat.

- **A cover** needs a licence for the song itself. India has a statutory one for sound recordings (Section 31C), with conditions: a five-year wait, notice, royalties paid in advance on at least 50,000 copies, and no changes beyond what is technically needed. Whether it covers streaming is unclear. A video needs more.
- **A mashup, or singing over someone's instrumental,** also needs permission for that recording. A bought beat needs a licence that fits the release.
- **VocalFix's default voice model (HiFiGAN) has a non-commercial licence.** Its maintainer has said informally that this doesn't limit the audio made with it, but that isn't a signed permission. `--renderer td-psola` is the way around the question. Decide before the final render.

A distributor, the publisher or a music lawyer can answer these for a particular song.
