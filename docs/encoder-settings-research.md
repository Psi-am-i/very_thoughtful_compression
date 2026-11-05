# Encoder settings — published best practice against what VTC sends

What VTC decided, setting by setting, is recorded in `docs/CODEC-DECISIONS.md`.

Researched 11 Oct 2026, before measuring hardware against software (TEST-PLAN C5), so
the measurement tests the best configuration of each encoder rather than our current
one. Everything below is **reported** (vendor documentation, published benchmarks,
encoding guides), not measured here, unless marked *measured*. Sources at the end.

## What VTC sends today

| path | arguments (from `vtc/encode.py`) | quality control |
|---|---|---|
| x264 (software) | `-crf <band> -preset medium -maxrate T -bufsize T -profile:v high -pix_fmt yuv420p` | CRF per tier, T is a ceiling |
| x265 (software) | `-crf <band> -preset medium -maxrate T -bufsize T -profile:v main\|main10 -tag:v hvc1` | CRF per tier, T is a ceiling |
| SVT-AV1 (software) | `-crf <band> -maxrate T -svtav1-params tune=0:enable-variance-boost=1:mbr-overshoot-pct=10 -preset 6 -pix_fmt yuv420p10le` | CRF per tier, T is a ceiling |
| VideoToolbox H.265 (Mac) | `-b:v T -profile:v main\|main10 -tag:v hvc1 -bf 2 -fps_mode cfr` | **bitrate only** |
| VideoToolbox H.264 (Mac) | `-b:v T -profile:v high -pix_fmt yuv420p -bf 2` | **bitrate only** |
| NVENC (NVIDIA) | `-b:v T -maxrate T -preset p5 -profile:v …` | bitrate only |
| Quick Sync (Intel), AMF (AMD) | `-b:v T -maxrate T -profile:v …` | bitrate only, encoder defaults |
| AV1 hardware (`av1_nvenc`/`av1_qsv`/`av1_amf`) | `-b:v T -maxrate T [-preset p5 on NVENC] -pix_fmt yuv420p\|yuv420p10le`, no `-profile:v` | bitrate only |

These are the SHRINK arguments (`build_video_args`, `_hw_video_args` in `vtc/encode.py`).
A TRANSCODE (legacy rescue) uses `-preset slow` on x264/x265, SVT-AV1 preset 4
(`AV1_PRESET_HQ`), and a CRF band lowered by 2 / 2 / 3 (`_TRANSCODE_OFFSET`).

`T` is the tier target: `bpp × pixels × priced_fps × codec_factor`. The H.265 factor
at HD is `HEVC_FACTOR_HD = 0.60` in software and 0.80 in hardware
(`HW_HEVC_SCALE = 0.80 / HEVC_FACTOR_HD`, `vtc/model.py`, commit `45e6924`), set after
the blind rounds of 13–14 Oct below. The CRF bands were fitted and blind-tested on the
software encoders only. Hardware H.264 and hardware AV1 have not been viewed blind at
the tiers.

*Current state (2026-10-27):* the table above is the code today. The sections that follow
are the 11 Oct research, written when hardware H.265 was still priced at 0.60.

## Hardware is less efficient per bit — by how much is the open number

| comparison | reported result | source |
|---|---|---|
| h264_videotoolbox vs x264 `veryfast` CRF 23, 4 real clips | VideoToolbox needs **×2.13–×3.87** the bitrate to match MS-SSIM, ×2.40–×4.79 for LPIPS; on two clips it **never** matched at any `-q:v` | Immich issue #162 |
| hevc_videotoolbox default vs libx265 `fast` CRF 28, 4K, M1 Pro | at similar size (3.6 vs 3.9 Mbps) VideoToolbox "noticeably hazy", x265 "sharp … no visible artifacts"; VideoToolbox needed `-q:v 50` (27.7 Mbps) to look sharp | yre.jp |
| hardware H.264 vs libx264 `slow`, same bitrate | 1–3 VMAF lower (general guidance, no data shown) | ffmpeg-cookbook |

The two measured sources disagree with the general guidance by a wide margin, and
both compare against fast software presets. Against x265 `medium` (what VTC uses)
the gap can only be wider. On 11 Oct VTC priced hardware H.265 at 0.60× H.264, the
software ratio, so on Apple hardware a tier got a fraction of the bits the same
quality needs (0.80 since 14 Oct, see the blind rounds below). Consistent with Simon's observation (11 Oct): hardware H.265 INSANE
preview of a 9.0 Mbps H.264 Blu-ray clip, encoded at 7.1 Mbps, clearly worse than
the source.

## Recommended settings, per encoder

### Apple VideoToolbox (`hevc_videotoolbox`, `h264_videotoolbox`)
Options in our bundled ffmpeg 9.0 (*measured*: `ffmpeg -h encoder=hevc_videotoolbox`):
`-q:v`, `-constant_bit_rate`, `-allow_sw`, `-realtime`, `-prio_speed` (default
*auto*), `-power_efficient`, `-spatial_aq` (default *auto*), `-max_ref_frames`, `-profile`.

- **`-q:v` constant quality** (1–100, Apple Silicon only) is the only quality-led
  mode. Reported sweet spots: 45–55 (guides), 60 for 1080p (HandBrake users). Sizes
  are unpredictable — why VTC rejected it in August — but a `-q:v` with `-maxrate`
  as a ceiling would mirror the software capped-CRF design. Needs measuring.
- **`-prio_speed 0`**: asks the encoder to favour quality over speed. Its default
  is *auto*; whether auto means speed on these Macs is not documented. Needs measuring.
- **`-spatial_aq`**: VTC's August measurement found it on by default (*measured*).
- **B-frames**: `-bf 2` measured +0.4–0.9 dB in August (*measured*); kept.
- No two-pass, no lookahead, no `max_ref_frames` on this hardware (*measured*, August).

### NVIDIA NVENC (`hevc_nvenc`, `h264_nvenc`) — NVIDIA's own archive/VOD guidance
`-preset p7 -tune uhq -multipass fullres -rc vbr -b:v T -maxrate 1.5T -bufsize 4–6 s
-bf 4 -b_ref_mode each -spatial-aq 1 -aq-strength 10` (`-tune hq` and `-preset p6`
as the faster alternative; `uhq` needs Turing or later and enables lookahead and
temporal filtering). Constant-quality alternative: `-rc vbr -cq <n>`.
VTC sends `-preset p5` and nothing else.

### Intel Quick Sync (`hevc_qsv`, `h264_qsv`)
ICQ / LA-ICQ is the quality-led mode: `-global_quality 20–24 -look_ahead 1`.
Reported: `-preset` has three effective levels on hevc_qsv and little visible
effect. VTC sends plain ABR with no lookahead.

### AMD AMF (`hevc_amf`, `h264_amf`) — AMD's own archive recommendation
`-preset quality -rc vbr_peak -b:v T -maxrate 4T -bufsize 4T -vbaq true
-preencode true -preanalysis true -high_motion_quality_boost_enable true
-pa_lookahead_buffer_depth 40 -pa_taq_mode 2 -g 600` (H.264 adds
`-max_b_frames 3 -pa_adaptive_mini_gop true`). VTC sends plain ABR, default preset.

### x265 (software)
- Preset **slow** for archive (VTC: medium for SHRINK, slow for TRANSCODE).
- `aq-mode=3` for dark, detailed live action (x265 default is 2); `no-sao`
  (SAO blurs); `psy-rd 2.0` for grainy or very detailed sources. One published film
  example: `-crf 20 -preset slow -x265-params aq-mode=3:no-sao:psy-rd=2.0:psy-rdoq=15`.
- `--tune grain` sets `aq-mode 0, cutree 0, sao 0, psy-rd 4.0, psy-rdoq 10.0` and
  others; it targets even grain distribution, not grain retention. Untested here
  (TEST-PLAN C6).
- CRF 15–23 for high quality, ~18 often transparent. VTC's bands sit at 16–24.
- `psy-rdoq` is inert at `medium` (RDOQ off) — already noted, TEST-PLAN C7.

### x264 (software)
- `-preset slow -tune film` for live action; CRF 18–22 for film. VTC uses medium,
  no tune; bands 14–21.

## Where VTC departs from all of the above

1. **Hardware H.264 and hardware AV1 are driven at the software bitrate.** Hardware
   H.265 has had its own factor (0.80 at HD, ×1.33 the software bitrate) since
   14 Oct (`45e6924`); H.264 and AV1 hardware have no such scale (`codec_factor` in
   `vtc/model.py`, `av1_factors` in `vtc/config.py`).
2. **The VBV buffer is one second** (`-bufsize T`, chosen in August so capped CRF
   converges). Every vendor recommends 4 s or more for archive quality: a 1 s
   buffer clamps the bitrate inside hard scenes, exactly where quality is lost.
   Changing it trades against convergence and needs re-measuring with `final.py`.
3. **PC hardware runs at defaults.** None of NVIDIA's, Intel's or AMD's quality
   options are set. None can be measured on this Mac; a Windows test machine is
   needed before any of them ships.
4. **Software presets are one step faster than archive guidance** (medium, no tune).

## Sources
- [Immich issue #162 — encoder comparison, VideoToolbox vs x264](https://github.com/epheterson/immich-apple-silicon/issues/162)
- [yre.jp — M1 Pro hevc_videotoolbox vs libx265](https://yre.jp/en/post/m1mac_h265/)
- [ffmpeg-cookbook — VideoToolbox hardware encoding](https://ffmpeg-cookbook.com/en/articles/hardware-encode-videotoolbox/)
- [kcenon — Apple Silicon VideoToolbox guide](https://kcenon.github.io/video_converter/reference/03-videotoolbox-hardware-acceleration/)
- [HandBrake — adjusting quality](https://handbrake.fr/docs/en/latest/workflow/adjust-quality.html)
- [NVIDIA — Using FFmpeg with NVIDIA GPU hardware acceleration (SDK 13.1)](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.1/ffmpeg-with-nvidia-gpu/index.html)
- [AMD AMF wiki — recommended FFmpeg encoder settings](https://github.com/GPUOpen-LibrariesAndSDKs/AMF/wiki/Recommended-FFmpeg-Encoder-Settings)
- [salivity — hevc_qsv rate control and quality](https://salivity.github.io/ffmpeg/article/configure-hevc-qsv-rate-control-and-quality-in-ffmpeg)
- [Gough Lui — hevc_qsv round-up](https://goughlui.com/2023/12/28/video-codec-round-up-2023-part-7-hevc_qsv-h-265-intel-quick-sync-video/)
- [x265 documentation — presets and tunes](https://x265.readthedocs.io/en/stable/presets.html)
- [Advanced Encoding Guide — x265 settings](https://silentaperture.gitlab.io/mdbook-guide/encoding/x265.html)
- [dvaupel — x265 encoding guide](https://gist.github.com/dvaupel/9bb532715d5167239487bdc93bb1de2d)
- [slhck — CRF guide](https://slhck.info/video/2017/02/24/crf-guide.html)
- [ffmpeg.party — x264 guide](https://ffmpeg.party/guides/x264/)

## Measured, 11 Oct 2026 — VideoToolbox H.265 against shipping x265 (TEST-PLAN C5)

*Measured* on this Mac (Apple M4, bundled ffmpeg 9.0), `tools/calibration/hw_vs_sw.py`
and `hw_cq_cap.py`. Five 30 s clips cut `-c copy` from real H.264 1080p sources; VMAF
(v0.6.1, mean) against the clip each encode was made from. Results and encodes:
`/Volumes/Scout-3MacBackup/VTC-TESTING/VTC-compare/hw_vs_sw_20261011/`.

| clip (source kbps) | tier | x265 shipping kbps → VMAF | VT shipping (ABR at target) kbps → VMAF | VT ABR multiple matching x265 | VT `-q:v` at ≈ x265's kbps → VMAF |
|---|---|---|---|---|---|
| Red Dwarf (9,516) | EXCELLENT | 3,833 → 95.56 | 3,806 → 92.82 | ×2.0 (7,633 → 95.47) | ≈ 95.6 (interpolated q70–q75) |
| History of Violence (8,861) | EXCELLENT | 4,583 → 93.32 | 4,847 → 91.40 | ×2.0 (9,668 → 93.96) | ≈ 92.7 (q75: 4,544 → 92.69) |
| History of Violence | INSANE | 7,126 → 94.46 | 7,126 → 92.90 | ×1.5 (10,672 → 94.36) | ≈ 93.9 (interpolated q75–q80) |
| X-Men '97 (6,719) | EXCELLENT | 3,428 → 96.42 | 5,049 → 95.51 | ×1.25 of target (6,333 → 96.33) | q70: 2,745 → 95.25 |
| Obi-Wan Kenobi (7,152) | EXCELLENT | 2,547 → 85.24 | 4,902 → 85.24 | — (VMAF flat 82–88) | ≈ 84.7 |
| The Crown (9,448) | EXCELLENT | 1,921 → 90.11 | 4,911 → 90.54 | — (VMAF flat 86–92) | q75: 2,194 → 89.44 |

- **Bitrate mode (what VTC ships) needs ×1.5–×2.0 x265's bitrate for equal VMAF**
  on the three clips VMAF can rank. Consistent with the published ×2–×4 against x264.
- **Constant quality (`-q:v`) is within ~0.6 VMAF of x265 at equal bitrate** on the
  same clips: most of the hardware deficit is VideoToolbox's bitrate mode, not the chip.
- **`-maxrate` does not cap `-q:v`; it replaces it.** With `-maxrate T -bufsize T` every
  `-q:v` (70/80/85) produced the same file at 45–67% of T and lower VMAF. The software
  "quality setting + ceiling" design cannot be copied to VideoToolbox as is.
- **`-prio_speed 0` changed nothing** (identical output on every clip). Dropped.
- **VideoToolbox repeated byte-identically** (vt vs vt2) on every clip at these
  settings, unlike August's measurement on Atlas.
- **H.264**: h264_videotoolbox at the shipping target scored 0.1–2.1 VMAF below x264 at
  about the same bitrate (Red Dwarf 94.0 vs 96.0, History of Violence 92.1 vs 94.2).
- VMAF is flat on Crown and Obi-Wan (dark, grainy): those two are decided by eye.
  Blind panels: `…/hw_vs_sw_20261011/panels/` with the rule pre-registered in README.txt.

## Blind rounds and the decision, 13–14 Oct 2026

| round | hardware H.265 factor | clips | not worse than x265 | rule | outcome |
|---|---|---|---|---|---|
| 1 (12 s, `panels/`) | 0.60 as shipped | 4 | 1 of 4 | own treatment if worse on ≥ 3 | worse on 3 → hardware gets its own factor |
| 2 (30 s, `panels-hw075/`) | 0.75 | 6 | 3 of 6, every call "maybe" | keep if ≥ 4 | fails, narrowly |
| 3 (30 s, `panels-hw090/`) | 0.90 | 6 | 6 of 6, no call possible | keep if ≥ 4 | passes |

**Shipped: 0.80**, Simon's judgment (14 Oct), between the narrowly failing 0.75 and
the passing 0.90. Not itself viewed blind. Reported by Simon: the sources are already
compressed (Red Dwarf visibly blocky in both encodes), and differences were visible
only by pausing on still frames.

*Measured* alongside (13 Oct): the app's 5 s hardware preview is unrepresentative —
the same 5 s encoded alone scored VMAF 64.0 against 89.1 when cut from a 30 s encode
at the same target (per-second VMAF climbs 60 → 81). The 13 Oct reading was
VideoToolbox rate-control warm-up. Re-measured 25 Oct with the shipping arguments, a
6 s lead-in made no difference (cut at 6 s: 63.2 alone, 63.2 with lead-in; cut at
18 s: 89.9 vs 90.3). Separated 28 Oct: the 30 s clip encoded twice back to back as one
file (shipping arguments, `hevc_videotoolbox -b:v 7134k`, H.265 INSANE) scores VMAF 63.5
over the second pass's first 12 s, the same as the first pass and as the clip encoded
alone (63.5), per second within 0.4. Seconds 18–30 of the solo encode score 91.7. The
low opening is the content at that bitrate, not rate-control warm-up, and no warm-up
is built. Script `tools/calibration/warmup.py`; encodes and per-frame VMAF in
`VTC-compare/hw_vs_sw_20261011/seg/warmup_20261028/`; source
`VTC-compare/hw_vs_sw_20261011/HistViolence.mkv`. Since commit `9871a13` the previews follow the run's codec and
encoder until the user changes them.
