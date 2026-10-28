# Audio & subtitles in the walkthrough — design proposal

Status: proposal, 28 Oct 2026. Nothing here is implemented. Numbers marked **measured**
come from `docs/audio-facts-20261028.txt` (Beast Movies, 1,186 films, 5.50 TB); the
facts file does not record how per-track bitrates were read. Numbers marked **computed**
are arithmetic on those. Quality claims about AAC and AC-3 are **reported guidance**,
not measured in this project.

## 1 · Placement: a new AUDIO step after FRAME SIZE

New order: CODEC · QUALITY · FRAME SIZE · **AUDIO** · SAVING · ENCODER · DESTINATION ·
IGNORE (8 teeth; 7 on a machine with no hardware encoder).

Two things are placed, in different stores:

- **The playback answer** (how sound reaches the speakers) is a standing preference about
  the user's room. It persists in `ADV` like `ADV.format`, so the next library opens with
  it armed and the button reads **Keep**.
- **The finding** (what this library's audio weighs, which files it would touch) is
  per-scan. It is the step's readout, painted from the probe.

The step sits before SAVING: the saving bar is judged on the whole file, and the audio
answer changes how many files clear it. It is always present: while the probe runs
it shows the estimate's measuring state, and when nothing qualifies it becomes an
Ignore-style readout (*No heavy audio in this library — every track is kept as it is*)
that auto-arms and reads **Continue**.

| Alternative | Lost because |
|---|---|
| Post-scan finding sheet (the `#modern-sheet` shape) | It would be the fourth sheet queued after a scan (compat, modern, bench). The playback answer is a preference, not a library finding; a dismissed sheet leaves no tooth on the comb and no row in the Confirm recap. |
| Step that appears only when heavy audio is found | Probe results arrive progressively; the comb would gain a tooth mid-walkthrough. The Encoder step's condition is known at load, so it is not a precedent. |
| Section inside the CODEC step | CODEC is a video question, and its subtitle calls itself "the only choice that meaningfully changes file size". Two decisions in one step is the over-built pattern the Ignore redesign removed. |
| Option on the Confirm sheet | Deciding there changes the numbers on the panel the user is checking. |
| Settings → Audio only (today) | The audio saving is invisible, and passthrough into MP4 already converts DTS/TrueHD to AAC 448 kbps with no playback question asked. |
| Separate SUBTITLES step | No space story; subtitle decisions are container decisions, already asked in `#compat-sheet` and Settings → Subtitles. |

## 2 · What the step shows after the probe

```
 04 AUDIO
 ┌──────────────────────────────────────────────────────────────┐
 │ How does sound reach your speakers?                          │
 │ Audio is 0.65 TB of this library — 11.8%. Most of it is      │
 │ already compact. The heavy tracks are DTS and TrueHD ...     │
 │                                                              │
 │ [ HDMI · TV or receiver ] [ Optical · soundbar ]             │
 │ [ Not sure ]              [ Keep the audio as it is ]        │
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
 │ [ CONFIRM ]   Armed: HDMI · TV or receiver                   │
 └──────────────────────────────────────────────────────────────┘
```

The table rows are **measured**. The footnote's N and X are not known yet: the facts
file's 326 files / 0.20 TB is codec-blind (every track over 640 kbps to AAC, E-AC-3
included). The §3 rule touches fewer — only 160 files have a DTS, TrueHD or FLAC main
track — and keeping lossless tracks lowers it by a share nobody has measured (§8 item 0).
The THIS RUN column and the footnote follow the armed option; the right rail's count line
gains an audio term (§5). **Show the N files** opens them biggest-saving-first in the
`#modern-list` shape.

## 3 · Choices, defaults and wording

```
id:'audio', short:'AUDIO'
title: How does sound reach your speakers?
sub:   Some films carry soundtracks several times larger than they need to be —
       Blu-ray DTS runs at about 1,500 kbps. Converting only those tracks frees real
       space and leaves the picture untouched. Dolby Digital, Dolby Digital Plus and
       AAC tracks are already compact and are never touched. Tell me how it reaches
       your speakers and I'll pick the format that keeps your surround.
```

| Option `k` | Tag | Description (`t`) | Maps to |
|---|---|---|---|
| **HDMI · TV or receiver** | Most space | Your player sends sound over HDMI, or you listen on the TV's speakers or headphones. Heavy tracks become AAC, which keeps 5.1 as 5.1 — it is not a downmix. | AAC 448 kbps surround, 256 kbps stereo |
| **Optical · soundbar** | Keeps surround on optical | An optical cable carries Dolby Digital 5.1 but not AAC 5.1, which arrives as stereo. Heavy tracks become Dolby Digital at 640 kbps, its highest rate. Saves less than AAC. | AC-3 640 kbps surround, AAC 256 kbps stereo |
| **Not sure** | Plays everywhere · default | Dolby Digital 5.1 plays as surround over HDMI and over optical, so this is right for either. | Same as Optical |
| **Keep the audio as it is** | No change | Every track is copied. A track MP4 can't hold is still converted when a file becomes MP4, using the Not sure format. | Passthrough; forced conversions use AC-3 640 |

Rules behind every converting answer:

- A track is converted only if its codec is DTS, TrueHD, PCM or FLAC and its bitrate is
  over 640 kbps. AC-3, E-AC-3, AAC and Opus are copied.
- Each track's bitrate follows its own channel count.
- Lossless tracks (DTS-HD Master Audio, TrueHD, PCM, FLAC) are kept by default.
  Settings → Audio gains **Also convert lossless tracks** (off). The table marks them
  `kept (lossless)`.
- The default is **Not sure**: it is the only converting answer that does not drop any
  setup to stereo.

The existing Settings → Audio dropdown (Passthrough/AAC/AC-3/FLAC) stays as the expert
override and is relabelled **Re-encode every track**; when set to anything but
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
  AUDIO        Not sure · DTS over 640 kbps → Dolby Digital 5.1
               640 kbps · lossless and Dolby tracks kept    change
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
| 4 | Passthrough into MP4 uses the playback answer instead of AAC 448 | `encode.py` |
| 5 | `Mode.AUDIO` + `Outcome.AUDIO_SHRINK`; decide branch for video-left-alone files; video-copy verification | `result.py`, `pipeline.py` |
| 6 | Size prediction re-prices per track | `pipeline.predict_output_bytes` |
| 6a | Container choice looks at the audio *after* conversion: `_choose_container` runs on the source before `_audio_attempts`, so under Auto a DTS-in-MKV converted to AC-3 is still steered to MKV by `keep_mkv_for_audio` | `encode.py` |
| 7 | Ledger records the audio outcome, so an audio pass over a library VTC already shrank is not skipped as *Already encoded by this tool* | `ledger.py` |
| 8 | Estimate API returns audio-only count, audio saving, unknown-bitrate count, the per-codec breakdown, and the qualifying file list | `webapp.py` |
| 9 | `RunConfig`: playback answer, shrink on/off, convert-lossless, audio-only gate | `config.py` |
| 10 | Listening samples: 30 s cut, PCM decode of the original, AAC/AC-3 encodes, export to folder | `webapp.py` preview server |
| 11 | Benchmark gains an audio-only sample for the time estimate | `bench.py` |
| 12 | UI: `M` entry, table extra, Listen deck, recap/report strings, copy deck §3.8 | `vtc_app_v3.html`, `copy-deck.md` |

## 9 · Open questions for Simon

| Question | Recommendation |
|---|---|
| Default answer when the user hasn't said | **Not sure → AC-3 640.** AAC as default drops optical users to stereo. |
| Convert lossless tracks (DTS-HD MA, TrueHD)? | **Off by default**, a Settings toggle. Someone who kept a lossless track probably meant to; the conversion is the first lossy step. |
| Audio-only gate | **At least 5% of the file.** Splash is 11%; 5% excludes tracks barely over the threshold. |
| Threshold on the optical answer | **Convert only when the source is at least 1.5× the target** (960 kbps for AC-3 640). A 768 kbps DTS track would save 128 kbps for a second lossy generation. |
| Lossy audio conversion under *Replace · delete original* | **Archive the original when a lossless track is converted**, as track drops already do. Lossy-to-lossy follows Destination. |
| Step name | **AUDIO.** The subtitle line is a readout; naming it "AUDIO & SUBS" promises a choice it does not offer. |
| 7.1 tracks at 448 kbps AAC | **Use 640 kbps for 7.1** (AAC). The facts file reports 5.1/stereo/mono only, so the library count of 7.1 tracks is unknown; probe it before deciding. |
