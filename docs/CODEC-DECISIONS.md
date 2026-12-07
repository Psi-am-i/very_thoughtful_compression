# Codec decisions

Every choice VTC makes about how a file is encoded, with its value, its date, who made
it and what it rests on. This is the record to quote when saying what the app does and
why. The detail behind each row is in the source named in its last column.

**Kinds of basis**, used in every table:

- **Measured** — decided by a test on real footage, with a rule written before the
  result was seen where the test was a blind panel.
- **Judgment** — chosen by Simon (or chosen between measured points), not itself
  measured.
- **Derived** — computed from another figure; carries that figure's uncertainty.
- **Published** — taken from published studies or vendor guidance, not measured here.
- **Default** — the encoder's own default, kept without a test.

**Adding a row:** any change to a value below gets a row (or an edit to its row, with the
old value in brackets) in the same commit as the code. Rejected and untested options go
in the last two sections, never silently out of the record.

---

## How a file's target is set

| Setting | Value | Since | By | Basis | Source |
|---|---|---|---|---|---|
| A tier is a density | bits per pixel per frame (OK / GOOD / EXCELLENT / STELLAR / INSANE) | Jul 2026, from the bash tool (`4123e8e`) | engineering | Judgment | `docs/quality-model.md`, `vtc/model.py` |
| Targets are absolute | tier bpp × pixels × priced fps × codec factor; never a fraction of the source's bitrate, so re-runs converge | Jul 2026 (`4123e8e`) | engineering | Judgment, then measured convergence | `docs/quality-model.md` |
| Frame-rate pricing | 24 × (fps / 24)^0.322, anchored at 24 fps | 12 Sep 2026 (`3e38506`) | engineering | Measured exponent; anchor is the less generous choice | `vtc/model.py` `FPS_PRICE_*` |
| Bitrate floor | 1,500 kbps | Jul 2026, from the bash tool | engineering | Judgment | `BITRATE_FLOOR_KBPS` |
| Re-encode threshold | a source is re-encoded only above 1.10 × its target | Jul 2026 | engineering | Judgment; sets the convergence gate every test is held to | `TIER_OVER_TOLERANCE` |
| Saving bar | 25% by default (from the bash tool); Custom 1–90% since 27 Oct 2026 (`2d3be21`) | Jul 2026 | Simon | Judgment | `RunConfig.min_saving_ratio` |
| Keep margin | a finished file is kept if it saves the bar less the re-encode tolerance (25% bar keeps 22.5%) | 27 Oct 2026 (`2d3be21`) | Simon | Judgment | `RunConfig.keep_ratio` |
| Software landing assumption | decisions and size predictions assume software lands at 0.80 of target; the encode's ceiling stays at the full target | 28 Oct 2026 (`87f4093`) | Simon (no sampling) | Judgment near the measured 1080p H.265 median (EXCELLENT 0.87, range 0.30–1.00) | `SW_LANDING` |
| Hardware landing assumption | 0.97 of target | 14 Oct 2026 (`3d4b087`) | engineering | Measured: lowest of 5 clips; 146 real encodes since landed 0.924–1.002 | `HW_LANDING` |
| Software result short of the bar | kept beside the original in an `encode review` folder for the user to decide; larger-than-source results discarded | 28 Oct 2026 (`394763d`) | Simon | Judgment | `PROJECT-STATUS.md` item 0c |

## Codec factors (bits relative to H.264 at equal quality)

| Codec, encoder | ≤ 1080p | ≤ 4K | above 4K | Since | By | Basis | Source |
|---|---|---|---|---|---|---|---|
| H.264, software and hardware | 1.00 | 1.00 | 1.00 | — | — | Reference | — |
| H.265, software (libx265) | **0.70** (was 0.60) | 0.50 | 0.45 | HD: 5 Nov 2026 (`bd95f75`) | Rule (C2), hedged marks counted as "same" by Simon | HD **measured** blind: not worse than H.264 on 3 of 4 clips first at 0.70; worse on 3 of 4 at 0.60. 4K and 8K **published** | `docs/TEST-PLAN.md` C2 |
| H.265, hardware (VideoToolbox etc.) | 0.80 | 0.667 | 0.60 | 14 Oct 2026 (`45e6924`); held 5 Nov | Simon | HD **judgment** between blind points 0.75 (failed narrowly) and 0.90 (passed), measured against software at 0.60. 4K and 8K **derived** (× 1.33). Whether hardware follows software's move to 0.70 is open | `docs/encoder-settings-research.md`, `HW_HEVC_FACTORS` |
| AV1, software (SVT-AV1) | **0.525** (was 0.45) | 0.38 | 0.34 | HD: 5 Nov 2026 (`ffea421`) | Simon | **Derived**: 25% below H.265 software at every size, the conservative end of SVT-AV1's published 20–40% advantage over x265. Never measured (C3) | `AV1_FACTOR_*` |
| AV1 and H.264 hardware | software factor | | | — | engineering | Default: no hardware scale measured | `codec_factor` |

## Software H.264 and H.265 (libx264, libx265)

| Setting | Value | Since | By | Basis | Source |
|---|---|---|---|---|---|
| Rate control | capped CRF: CRF sets quality, `-maxrate` = `-bufsize` = the tier target (a 1 s VBV buffer) | 23 Jul 2026 (`12f7f91`) | engineering | Measured: a 2 × target buffer let output land ~16% over target and re-encode forever; capped at target it converges (~101% on the hardest content) | `encode.build_video_args` |
| CRF per tier (SHRINK) | x264 21 / 18 / 16 / 15 / 14; x265 24 / 21 / 19 / 18 / 16 (OK → INSANE) | 6–8 Sep 2026 | engineering | Measured: per-source fit crf = a + b·log2(bpp) on 30 s real clips, positioned at the median of sources where each tier is live; validated on SSIM where SSIM has signal | `_SHRINK_BANDS` |
| TRANSCODE CRF | 2 lower than SHRINK on x264 and x265 | 8 Sep 2026 (`08af5a0`) | engineering | Judgment (higher fidelity for the only copy that will exist), sized by the measured slopes | `_TRANSCODE_OFFSET` |
| Preset | `medium` for SHRINK, `slow` for TRANSCODE | Jul 2026 | engineering | Default presets; one step faster than archive guidance | `build_video_args` |
| Psychovisual RDOQ at medium | off (preset default) | tested 5 Nov 2026 | Rule (C7) | **Measured** +29.3% encode time against a 15% limit; declined | `docs/TEST-PLAN.md` C7 |
| Tune | none | — | — | Default; `tune grain` under test (C6) | `docs/TEST-PLAN.md` C6 |
| H.265 bit depth | mirrors the source (Main for 8-bit, Main10 for 10-bit) | 8 Sep 2026 | engineering | **Measured** blind on Downfall: 10-bit at 6.9% fewer bits ranked just below 8-bit; not worth losing Main-only devices | `_hevc_profile` |
| H.264 profile | High, yuv420p | Jul 2026 | engineering | Compatibility (10-bit H.264 is Hi10P, which consumer hardware rarely decodes) | `build_video_args` |
| H.265 tag | `hvc1` | Jul 2026 | engineering | Apple players require it | `build_video_args` |
| Two-pass | not used | Sep 2026 | engineering | Measured: no quality gain over capped CRF (+0.00002 SSIM) | `docs/encoder-comparison.md` |

## Software AV1 (SVT-AV1)

| Setting | Value | Since | By | Basis | Source |
|---|---|---|---|---|---|
| Encoder | `libsvtav1` | 3 Sep 2026 (`f2fe2f0`) | engineering | libaom far slower at these presets; rav1e rarely built in | `AV1_SOFTWARE` |
| Preset | 6 for SHRINK, 4 for TRANSCODE | 3 Sep 2026 | engineering | Measured on an M4: preset 6 at 2.72× realtime against libx265 medium's 2.89×; preset 8 gives back much of AV1's efficiency | `AV1_PRESET` |
| Rate control | capped CRF, `-maxrate` = target, `mbr-overshoot-pct=10` | 8 Sep 2026 (`08af5a0`) | engineering | Measured: at the default overshoot (50) 7 of 40 cases broke the 1.10 gate (worst 1.32×); at 10, none (worst 0.97×). VBR landed at 69–86% of target on every source | `AV1_MBR_OVERSHOOT_PCT` |
| CRF per tier (SHRINK) | 32 / 28 / 24 / 21 / 19 (OK → INSANE); TRANSCODE 3 lower | 8 Sep 2026 (`9842493`) | engineering | Measured as for x264/x265, against the psychovisual settings below exactly (variance boost roughly doubles bitrate at a given CRF) | `_SHRINK_BANDS` |
| Tune | `tune=0` (subjective) | 8 Sep 2026 | engineering | Measured blind twice: ranked above the default `tune=PSNR` on 8% fewer bits | `AV1_PSY_PARAMS` |
| Variance boost | on, at its documented defaults (strength 2, curve 0) | 8 Sep 2026 (`9842493`) | engineering | Measured: won a blind matched-bitrate panel against AV1 without it. Defaults kept because a hand-tuned variant that won earlier could not be reproduced | `AV1_PSY_PARAMS` |
| Bit depth | always 10-bit, even from 8-bit sources | 7 Sep 2026 (`dca2813`) | engineering | Measured: same CRF, near-identical bitrate (1,303 vs 1,311 kbps), better by eye; 10-bit is inside AV1's Main profile | `build_video_args` |
| Film-grain synthesis | **off, and will stay off** | 8 Sep 2026 | engineering, decided explicitly | Principle: it makes the decoder invent grain that was not in the source, which breaks "never make a file worse" | `docs/measuring-quality.md` §6b |

## Hardware encoders

| Setting | Value | Since | By | Basis | Source |
|---|---|---|---|---|---|
| Rate control | bitrate target, `-b:v` = the tier target (no CRF exists) | Jul 2026 | engineering | Converges on re-runs; landing measured 0.92–1.00 | `_hw_video_args` |
| VideoToolbox B-frames | 2 (was 0, inherited from the bash script) | 11 Aug 2026 (`1890243`) | engineering | Measured: +0.87 dB XPSNR for +1.1% size, against a 0.16 dB run-to-run noise floor | `VT_B_FRAMES` |
| VideoToolbox keyframe interval | 12 frames (ffmpeg's default; the app passes no `-g`). Software uses 250 | Jul 2026, inherited | — | Default, never chosen. Measured 7 Dec 2026 on one 1080p clip at OK: `-g 250` scores +0.41 VMAF (H.264), +0.09 (H.265) at the same bitrate | `_hw_video_args`; decisions page item 5 |
| VideoToolbox H.265 frame timing | `-fps_mode cfr` | Jul 2026, from the bash tool | engineering | Default carried over, untested | `_hw_video_args` |
| VideoToolbox two-pass, `max_ref_frames` | not used | 11 Aug 2026 | engineering | Measured: ffmpeg never wired two-pass for VideoToolbox (0-byte stats log); `max_ref_frames` is ignored by the hardware; `spatial_aq` is already on | `docs/encoder-settings-research.md` |
| NVIDIA / Intel / AMD | encoder defaults (NVENC preset p5) | Jul 2026 | engineering | Default: untestable on a Mac; needs a Windows test machine | `docs/encoder-settings-research.md` |
| Encoder order | VideoToolbox, NVENC, QSV, AMF, then software; each must pass a one-frame probe | Jul 2026 | engineering | Judgment; a broken or absent encoder falls through rather than failing files | `_HW_CANDIDATES` |
| AV1 hardware on a Mac | none (Apple has AV1 decode only) | Sep 2026 | engineering | Fact of the platform | `_HW_CANDIDATES` |
| A file hardware H.264 rejects | offered for retry in software | 25 Jul 2026 (`9485332`) | engineering | Measured: `h264_videotoolbox` fails on some valid H.264 sources | `vtc/pipeline.py` |

## Tested and declined

| Option | Result | Date | Source |
|---|---|---|---|
| H.265 software at 0.60 of H.264's bits at 1080p | Worse than H.264 on 3 of 4 clips, blind | 5 Nov 2026 | TEST-PLAN C2 |
| x265 psychovisual RDOQ at medium (`rdoq-level=2:psy-rdoq=1.0`) | +29.3% encode time against a 15% limit (re-timed, alternating) | 5 Nov 2026 | TEST-PLAN C7 |
| SVT-AV1 `--enable-tf=0` | Ranked below the default and cost 7.8% more bits | Sep 2026 | `docs/measuring-quality.md` §5 |
| Unconditional 10-bit H.265 | Gain too small to see at 1080p; costs Main-only devices | 8 Sep 2026 | `_hevc_profile` |
| SVT-AV1 at its default 50% ceiling overshoot | 7 of 40 cases past the convergence gate | 8 Sep 2026 | `AV1_MBR_OVERSHOOT_PCT` |
| Hardware H.265 at the software factor (0.60) | Worse than x265 on 3 of 4 clips, blind | 13 Oct 2026 | `docs/encoder-settings-research.md` |
| Hardware H.265 at 0.75 | Not worse on 3 of 6 clips, below the 4 of 6 the rule required | 13 Oct 2026 | `docs/encoder-settings-research.md` |
| Two-pass software encoding | No quality gain over capped CRF | Sep 2026 | `docs/encoder-comparison.md` |

## Open: built or planned, not decided

| Question | State | Source |
|---|---|---|
| Does hardware H.265 follow software to ~0.93 at 1080p? | Held at 0.80; Simon's decision (a blind test is recommended) | decisions page |
| AV1 against H.265 at 1080p (C3) | Buildable now that the H.265 factor is measured; sets `AV1_FACTOR_HD` | TEST-PLAN C3 |
| x265 `tune grain` (C6) | Panels built, awaiting viewing; untested, not declined | TEST-PLAN C6 |
| AV1's 32-frame mini-GOP pulse (C8) | Panels built, awaiting viewing | TEST-PLAN C8 |
| 4K and 8K factors, software and hardware (C4) | Published / derived; blocked on 4K SDR source material | TEST-PLAN C4 |
| VideoToolbox keyframe interval 12 → 250? | Measured small gain on one clip; Simon's decision (item 5) | codec audit 7 Dec 2026 |
| 1 s VBV buffer | Vendors advise 4 s or more for archive quality; changing it trades against convergence and needs re-measuring | `docs/encoder-settings-research.md` |
| Copy "software H.265 saves 43–61% at Excellent…" | Measured under the 0.60 ceilings; needs a re-measured matrix | `PROJECT-STATUS.md` |

## Claims that were believed and are not true

| Claim | What showed otherwise |
|---|---|
| H.265 needs 60% of H.264's bits at 1080p | C2 blind panels, 5 Nov 2026: 0.70 |
| SVT-AV1 capped CRF does not converge | It does with `mbr-overshoot-pct=10` (worst 0.97× of target over 40 cases) |
| Synthetic clips (`testsrc2`) are good enough to benchmark encoders | Hardware H.264 measured ×1.15 the speed of libx264 on `testsrc2` and ×3.0 on real episodes |
| SSIM can choose the CRF bands | SSIM was mute on noise-like content (span 0.00152 over a 3.6× bitrate range on one 4K source); bands are anchored on density |
| The weak opening seconds of a hardware preview are rate-control warm-up | The same 30 s encoded twice in one file scores the same on the second pass (VMAF 63.5); it is the content at that bitrate |

## Audio

The audio step's choices are recorded with their reasoning in
`docs/AUDIO-SUBTITLES-PROPOSAL.md`. As built (29 Oct 2026, not yet in every build): the
step's default answer is to convert lossless tracks; the engine's own default stays
passthrough; under delete-original, a file whose lossless track is converted keeps its
original in the archive; an audio-only shrink must save at least 5% of the file.
