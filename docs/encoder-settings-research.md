# Encoder settings — published best practice against what VTC sends

Researched 11 Oct 2026, before measuring hardware against software (TEST-PLAN C5), so
the measurement tests the best configuration of each encoder rather than our current
one. Everything below is **reported** (vendor documentation, published benchmarks,
encoding guides), not measured here, unless marked *measured*. Sources at the end.

## What VTC sends today

| path | arguments (from `vtc/encode.py`) | quality control |
|---|---|---|
| x264 (software) | `-crf <band> -preset medium -maxrate T -bufsize T -profile high` | CRF per tier, T is a ceiling |
| x265 (software) | `-crf <band> -preset medium -maxrate T -bufsize T` | CRF per tier, T is a ceiling |
| SVT-AV1 (software) | capped CRF, `tune=0`, 10-bit, variance boost, preset 6 | CRF per tier |
| VideoToolbox H.264/H.265 (Mac) | `-b:v T -bf 2 -profile …` | **bitrate only** |
| NVENC (NVIDIA) | `-b:v T -maxrate T -preset p5 -profile …` | bitrate only |
| Quick Sync (Intel), AMF (AMD) | `-b:v T -maxrate T -profile …` | bitrate only, encoder defaults |

`T` is the tier target: `bpp × pixels × priced_fps × codec_factor`, with
`HEVC_FACTOR_HD = 0.60`. The CRF bands were fitted and blind-tested on the software
encoders only. No hardware path has been viewed blind at the tiers.

## Hardware is less efficient per bit — by how much is the open number

| comparison | reported result | source |
|---|---|---|
| h264_videotoolbox vs x264 `veryfast` CRF 23, 4 real clips | VideoToolbox needs **×2.13–×3.87** the bitrate to match MS-SSIM, ×2.40–×4.79 for LPIPS; on two clips it **never** matched at any `-q:v` | Immich issue #162 |
| hevc_videotoolbox default vs libx265 `fast` CRF 28, 4K, M1 Pro | at similar size (3.6 vs 3.9 Mbps) VideoToolbox "noticeably hazy", x265 "sharp … no visible artifacts"; VideoToolbox needed `-q:v 50` (27.7 Mbps) to look sharp | yre.jp |
| hardware H.264 vs libx264 `slow`, same bitrate | 1–3 VMAF lower (general guidance, no data shown) | ffmpeg-cookbook |

The two measured sources disagree with the general guidance by a wide margin, and
both compare against fast software presets. Against x265 `medium` (what VTC uses)
the gap can only be wider. **VTC prices hardware H.265 at 0.60× H.264** — the
software ratio — so on Apple hardware a tier gets a fraction of the bits the same
quality needs. Consistent with Simon's observation (11 Oct): hardware H.265 INSANE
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

1. **Hardware is driven at the software bitrate.** The biggest single gap; affects
   every hardware run on every platform.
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
