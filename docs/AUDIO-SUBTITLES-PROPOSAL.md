# Audio & subtitles in the walkthrough — design proposal

Status: proposal with Simon's decisions (28 Oct 2026, §3 and §9). Nothing here is implemented. Numbers marked **measured**
come from `docs/audio-facts-20261028.txt` (Beast Movies, 1,186 films, 5.50 TB); the
facts file does not record how per-track bitrates were read. Numbers marked **computed**
are arithmetic on those. Quality claims about AAC and AC-3 are **reported guidance**,
not measured in this project.

## 1 · Placement: a new AUDIO step after FRAME SIZE

New order: CODEC · QUALITY · FRAME SIZE · **AUDIO** · SAVING · ENCODER · DESTINATION ·
IGNORE (8 teeth; 7 on a machine with no hardware encoder).

Two things are placed, in different stores:

- **The audio choice** (passthrough / convert lossless / convert high-bitrate, and the
  stereo-track toggle) is a standing preference. It persists in `ADV` like `ADV.format`,
  so the next library opens with it armed and the button reads **Keep**.
- **The finding** (what this library's audio weighs, which files it would touch) is
  per-scan. It is the step's readout, painted from the probe.

The step sits before SAVING: the saving bar is judged on the whole file, and the audio
answer changes how many files clear it. It is always present: while the probe runs
it shows the estimate's measuring state, and when nothing qualifies it becomes an
Ignore-style readout (*No heavy audio in this library — every track is kept as it is*)
that auto-arms and reads **Continue**.

| Alternative | Lost because |
|---|---|
| Post-scan finding sheet (the `#modern-sheet` shape) | It would be the fourth sheet queued after a scan (compat, modern, bench). The audio choice is a preference, not a library finding; a dismissed sheet leaves no tooth on the comb and no row in the Confirm recap. |
| Step that appears only when heavy audio is found | Probe results arrive progressively; the comb would gain a tooth mid-walkthrough. The Encoder step's condition is known at load, so it is not a precedent. |
| Section inside the CODEC step | CODEC is a video question, and its subtitle calls itself "the only choice that meaningfully changes file size". Two decisions in one step is the over-built pattern the Ignore redesign removed. |
| Option on the Confirm sheet | Deciding there changes the numbers on the panel the user is checking. |
| Settings → Audio only (today) | The audio saving is invisible, and passthrough into MP4 already converts DTS/TrueHD to AAC 448 kbps with no playback question asked. |
| Separate SUBTITLES step | No space story; subtitle decisions are container decisions, already asked in `#compat-sheet` and Settings → Subtitles. |

## 2 · What the step shows after the probe

```
 04 AUDIO
 ┌──────────────────────────────────────────────────────────────┐
 │ What should happen to large soundtracks?                     │
 │ Audio is 0.65 TB of this library — 11.8%. Most of it is      │
 │ already compact. The heavy tracks are DTS and TrueHD ...     │
 │                                                              │
 │ [ Passthrough all audio ] [ Convert lossless audio ]         │
 │ [ Convert high-bitrate audio ]                               │
 │ [ ] Add a stereo track every device plays                    │
 │                                                              │
 │  MAIN TRACK      FILES   AUDIO     SHARE OF   THIS RUN       │
 │                          TB        FILE SIZE                 │
 │  E-AC-3            264   0.199     11.8%      kept           │
 │  DTS               153   0.193     15.8%      converted*     │
 │  AC-3              235   0.139     11.5%      kept           │
 │  AAC               525   0.109      8.3%      kept           │
 │  TrueHD              1   0.004     51.3%      kept (lossless)│
 │  FLAC                6   0.003      6.2%      kept (lossless)│
 │  Opus                2   0.002     17.4%      kept           │
 │  * DTS tracks over 640 kbps · N files · X TB back            │
 │    [ Show the N files ]                                      │
 │                                                              │
 │  Subtitles · all kinds, every language · picture subtitles   │
 │  keep a file as MKV.            [ Change subtitle settings ] │
 │                                                              │
 │ [ CONFIRM ]   Armed: Convert lossless audio                  │
 └──────────────────────────────────────────────────────────────┘
```

The table rows are **measured**. Recount under the decided rules (**measured**, per-track ffprobe, 28 Oct): Beast Movies has 19 DTS-HD MA and 1 TrueHD lossless tracks among 187 DTS/TrueHD; **Convert lossless** saves ~9 GB (0.2% of the library; 19 tracks' bitrates estimated from the file's audio total); **Convert high-bitrate** saves 0.107 TB on 157 files (2.0%). The stereo track **adds** ~0.17 GB per 2-hour film. This library's rips are mostly already lossy, so option 2 does little here; on a library of untouched Blu-ray remuxes it is the larger saving. Earlier figure, superseded: the facts
file's 326 files / 0.20 TB is codec-blind (every track over 640 kbps to AAC, E-AC-3
included). The §3 rule touches fewer — only 160 files have a DTS, TrueHD or FLAC main
track — and keeping lossless tracks lowers it by a share nobody has measured (§8 item 0).
The THIS RUN column and the footnote follow the armed option; the right rail's count line
gains an audio term (§5). **Show the N files** opens them biggest-saving-first in the
`#modern-list` shape.

## 3 · Choices, defaults and wording

Decided by Simon, 28 Oct. The library is often shared, so the step names the formats
that are very large, offers smaller ones, and can add a stereo track every device plays.

```
id:'audio', short:'AUDIO'
title: What should happen to large soundtracks?
sub:   Some films carry soundtracks several times larger than they need to be —
       lossless Blu-ray tracks run at 3,000–5,000 kbps and plain DTS at about
       1,500 kbps. Converting them frees real space and leaves the picture untouched.
       Dolby Digital, Dolby Digital Plus and AAC tracks are already compact and are
       never touched.
```

The three options are cumulative: each converts everything the one above it does.

| Option `k` | Tag | Converts | Becomes |
|---|---|---|---|
| **Passthrough all audio** | No change | nothing (a track MP4 cannot hold is still converted when a file becomes MP4, to the format below) | — |
| **Convert lossless audio** | Default | TrueHD, DTS-HD Master Audio, PCM, FLAC | surround → AC-3 (Dolby Digital) 5.1, 640 kbps; stereo/mono → AAC 2.0, 192 kbps |
| **Convert high-bitrate audio** | Most space | the above, plus any lossy track over 640 kbps (plain DTS, DTS-HD High Resolution) | same |

Separate toggle in the same step, off by default:

| Toggle | Effect |
|---|---|
| **Add a stereo track every device plays** | Adds an AAC 2.0 track at 192 kbps, downmixed from the main track, as the second track, labelled "Stereo". The main track stays the default. About 0.17 GB on a 2-hour film. Skipped when the file's main track is already stereo. |

Why these formats:

- **AC-3 5.1 at 640 kbps** for converted surround: every receiver, soundbar and TV
  decodes it and it passes through an optical link, so a shared copy never loses
  surround. Splash's DTS 5.1: 1,536 → 640 kbps. AAC 5.1 would be smaller (448 kbps)
  but arrives as stereo over optical.
- **AAC 2.0 at 192 kbps** for stereo: the format phones, laptops, browsers and every
  streaming client play directly.
- Lossy-over-640 conversion (option 3) is a second lossy generation for plain DTS;
  lossless conversion (option 2) is the first. That is why option 2 is the default.

Every default above is changeable in **Settings → Audio** (Advanced), which the step's
readout names when anything differs from the defaults:

| Advanced setting | Default | Choices |
|---|---|---|
| Converted surround format | AC-3 (Dolby Digital) | AC-3, E-AC-3 (Dolby Digital Plus), AAC |
| Converted surround bitrate | 640 kbps | 384–640 (AC-3), 384–1,024 (E-AC-3), 256–640 (AAC) |
| Converted stereo/mono | AAC, 192 kbps | AAC 128–320 |
| High-bitrate threshold | 640 kbps | any kbps; a lossy track above it is converted under option 3 |
| Stereo track bitrate | 192 kbps (AAC) | 128–320 |
| Stereo track position | second, not default | second / first and default |
| 7.1 tracks | keep | keep / E-AC-3 7.1 |

The existing Settings → Audio dropdown (Passthrough/AAC/AC-3/FLAC) stays as the expert
override, relabelled **Re-encode every track**; when it is set to anything but
Passthrough the step becomes a readout naming it.

## 4 · Judging quality before committing

**Primary: Save listening samples.** Writes three 30-second clips from the sample file
to a folder the user picks — original (stream copy, MKV when the track is DTS), AAC,
AC-3 — with the picture copied,
so they can be played on the real TV, receiver or soundbar through Plex or a USB stick.
It is the only test of the optical case.

**Quick check: Listen in the app.** While the AUDIO step is open, the bottom deck
switches to a Listen panel.

```
 LISTEN ─────────────────────────────────────────────────────────────
  Sample  Splash (1984) · DTS 5.1 1,536 kbps          [ Select ]
  Position ──●──────── 41:10                30 s
  [ Original ]  [ AAC 448 ]  [ Dolby Digital 640 ]   [ Blind ]
   ▶ 00:12 / 00:30     switching keeps your place
  This plays through this computer. A 5.1 sample on laptop speakers
  is folded to stereo, so it cannot tell you how the surround holds up.
  [ Save listening samples… ]
 ────────────────────────────────────────────────────────────────────
```

- Sample file: the largest audio saving, as the video sample is the largest file.
- **Original (decoded)**: decoded to PCM, because the webview cannot play DTS.
- **Blind** relabels the three A/B/C in random order, with **Reveal** — how the tiers
  were judged (`docs/measuring-quality.md`).

## 5 · Audio-only shrink

A file whose video is left alone (at tier, already modern, saving too small) but has a
qualifying track gets a new action: **audio only** — picture and subtitles copied,
qualifying tracks converted, container unchanged unless the format answer converts it.

- **Gate:** its own bar, not the SAVING bar. Splash saves 11% (**measured**), so a 25%
  bar would never fire. Proposed: at least 5% of the file (§9).
- **Verification:** the existing replacement checks (valid probe, at least 95% of the
  source's length, smaller than the source by the gate) plus the video stream's packet
  count unchanged.
- **Destination:** follows the Destination answer like any replacement.
- **Estimate line** (illustrative counts):
  `212 to be re-encoded · 148 audio only · 826 left alone. Measured.` Projected TB includes both. A file that is being re-encoded for its picture gets its
  audio converted in the same pass and is counted once, as re-encoded.
- **Time:** the job reads and writes the whole file, at a rate nothing has measured. Until
  the benchmark samples it: *Audio-only time not measured on this machine*.
- **Unknown bitrates:** not counted in the saving; listed as *audio size unknown* in the
  step's footnote.

## 6 · Subtitles

No subtitle choice. One readout line under the table states the Settings → Subtitles
policy, with **Change subtitle settings** (`openAdvSection('subs')`), the Ignore step's
pattern. The Confirm sheet
carries a subtitle line only when the run will change subtitles (drop picture subtitles,
write sidecars, or keep a file as MKV for them).

## 7 · Confirm sheet and run report

Figures in this wireframe and in the §5 estimate line are illustrative.

```
 CONFIRM ─────────────────────────────────────────────────────────
  Selected 3.12 TB   Projected 1.94 TB   Recovered 1.18 TB
  212 re-encoded · 148 audio only (0.09 TB back, picture copied)
  ...
  CODEC        H.265 / HEVC                                change
  AUDIO        Convert lossless · TrueHD, DTS-HD MA → Dolby
               Digital 5.1 640 kbps · + stereo track        change
  SUBTITLES    Picture subtitles dropped in 41 files
               (originals archived)                         change
 ──────────────────────────────────────────────────────────────────
```

The AUDIO recap row and the format answer cannot contradict: with **Keep** and
**Convert all to MP4**, the row reads *Kept — DTS and TrueHD going into MP4 become Dolby
Digital 640 kbps, which MP4 can hold*.

Run report:

- New outcome **Audio shrunk**, on the Success tab, row tag **audio only**.
- Row detail, built from the existing `audio_action` field:
  `DTS 5.1 1,536 kbps → Dolby Digital 5.1 640 kbps · 0.74 GB back · picture copied`
  (0.74 GB is **computed** for Splash at AC-3: 0.90 GB × 896/1,088 kbps).
- A re-encoded file's detail gains `· audio DTS 5.1 → AAC 5.1 448 kbps`.
- The Recovered tile gains a sub-line: `of which 0.09 TB from audio`.
- About → outcome list gains *Audio shrunk*.

## 8 · Engine work implied

| # | Work | Where |
|---|---|---|
| 0 | Recount files and bytes on Beast Movies under the §3 rule, by DTS profile, before quoting any saving | one-off script |
| 1 | Record per-track bitrate: stream `bit_rate`, else MKV `BPS` statistics tag, else absent (never the `estimated_audio_bps` guess for a user-visible saving) | `ffprobe.py` `AudioTrack` |
| 2 | Record ffprobe `profile` (DTS, DTS-ES, DTS-HD HRA, DTS-HD MA) and channel layout. **Prerequisite**: without it a DTS-HD MA track is converted as if it were already lossy | `ffprobe.py` |
| 3 | Per-track audio arguments (`-c:a:N`) by the §3 rule; bitrate per track's own channels | `encode.py` `_audio_attempts`, `_audio_bitrate` |
| 4 | Passthrough into MP4 converts what MP4 cannot hold to the step's formats (AC-3 640 / AAC 192) instead of AAC 448 for every track | `encode.py` |
| 5 | `Mode.AUDIO` + `Outcome.AUDIO_SHRINK`; decide branch for video-left-alone files; video-copy verification | `result.py`, `pipeline.py` |
| 6 | Size prediction re-prices per track | `pipeline.predict_output_bytes` |
| 6a | Container choice looks at the audio *after* conversion: `_choose_container` runs on the source before `_audio_attempts`, so under Auto a DTS-in-MKV converted to AC-3 is still steered to MKV by `keep_mkv_for_audio` | `encode.py` |
| 7 | Ledger records the audio outcome, so an audio pass over a library VTC already shrank is not skipped as *Already encoded by this tool* | `ledger.py` |
| 8 | Estimate API returns audio-only count, audio saving, unknown-bitrate count, the per-codec breakdown, and the qualifying file list | `webapp.py` |
| 9 | `RunConfig`: audio choice (passthrough/lossless/high-bitrate), stereo-track toggle, the Advanced audio defaults below, audio-only gate | `config.py` |
| 9a | Settings → Audio (Advanced): surround format (AC-3 / E-AC-3 / AAC) and bitrate (default AC-3 640), stereo format and bitrate (default AAC 192), the high-bitrate threshold (default 640 kbps), stereo-track bitrate and placement (default second track, 192 kbps), 7.1 handling (default keep) | `vtc_app_v3.html` Advanced modal, `webapp._apply_advanced` |
| 10 | Listening samples: 30 s cut, PCM decode of the original, AAC/AC-3 encodes, export to folder | `webapp.py` preview server |
| 11 | Benchmark gains an audio-only sample for the time estimate | `bench.py` |
| 12 | UI: `M` entry, table extra, Listen deck, recap/report strings, copy deck §3.8 | `vtc_app_v3.html`, `copy-deck.md` |

## 9 · Decisions

| Question | Decision (Simon, 28 Oct) |
|---|---|
| Choices | Passthrough all / Convert lossless (default) / Convert high-bitrate (over 640 kbps), cumulative |
| Converted surround | AC-3 5.1, 640 kbps |
| Converted stereo/mono | AAC 2.0, 192 kbps |
| Universal stereo track | Optional toggle: AAC 2.0 192 kbps, second track, labelled Stereo; main track stays default |

Still open, with recommendations:

| Question | Recommendation |
|---|---|
| Audio-only minimum saving | At least 5% of the file (Splash: 11%). |
| Delete-original destination | Archive the original when a lossless track is converted, as dropped subtitle tracks already do. Lossy-to-lossy follows Destination. |
| 7.1 tracks | AC-3 has no 7.1; convert 7.1 to E-AC-3 7.1 at 1,024 kbps, or keep it. Three in Beast Movies (DTS 7-ch, DTS 8-ch, TrueHD 8-ch). Recommend keep. |
