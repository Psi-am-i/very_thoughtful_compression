# very_thoughtful_compression

Selectively repackages and/or re-encodes your videos so that they are a sane size at the quality you want and are as compatible as you need them to be.

## Why "thoughtful"

The tool never applies one dumb rule (like "half the bitrate") to every file. It adjusts its settings for every file:

1. **Reads the source video's information density** — not just bitrate, it looks at bitrate, resolution and frame rate → giving bits per pixel per frame.
2. **Compares against an absolute tier target**, based on your quality requirement, it works out what *this* resolution/fps should cost at your chosen tier and only re-encodes a file that is **more than 10 % over** the density required for the quality you want at the resolution and frame rate you want (`SKIP: already at tier` otherwise). A file already at or under its target is left exactly as it is.
3. **Converges instead of grinding files down.** Because the target is absolute, running the tool twice is safe: once a file has been brought to its tier, a second run sees it's at target and skips it. It never shaves the same file smaller and smaller across runs — which is what normal batch processing generally does. 
4. **Leaves already-efficient codecs alone by default.** H.265/AV1/VP9 sources are remuxed, not transcoded, because a re-encode costs a generation of quality. An opt-in (`--reencode-modern`, or Settings in the app) re-encodes H.265/VP9 files that are at least 2× over their tier target.
5. **Skips encodes that cannot pay off.** A file is encoded only if its target bitrate is below the source by your minimum saving. On a hardware run the whole file (audio included) is predicted first, since hardware lands at 0.97–1.00 of its target; a file that would miss the bar is remuxed or skipped. A file already encoded once and thrown away for too small a saving is not encoded again at the same or a lower target (`.vtc_trials.log`, beside the ledger).
6. **Verifies after encoding.** The new file must probe as valid video and play for at least 95% of the source's duration. A shrink must also be smaller by the minimum saving less the re-encode tolerance (default 10%: a 25% bar keeps a file 22.5% smaller); a legacy transcode must be no more than 0.5% larger than the source. Otherwise the original stays and the file is reported.
7. **Remembers what it did.** A resume ledger (`.vtc_processed.log` at the scan root) lets a re-run skip files already handled under the same settings, so a big job you stopped picks up where it left off. A file thrown away under a stricter saving bar is tried again when the bar is lowered.
8. **Waits for disk space.** Before each encode it checks the destination and the local scratch disk for the predicted size plus 5% plus 256 MB. A full disk pauses the run with a banner and resumes when space is freed.
9. **Will never destroy subtitle tracks silently** — it embeds all subtitles if it can, writes sidecar `.srt` files for text tracks MP4 cannot embed, and switches to MKV to keep image-based tracks. It can optionally leave containers like MKV alone.
10. **Fully configurable.**


If you would like to know more details, read on...


## What actually matters: codecs vs containers

Everyone wants the same four things — **quality, small size, fast encoding, wide compatibility** — but you can't max all four at once. Understanding the two independent choices behind every video file makes the trade-offs obvious.

- **The codec** (H.264, H.265, AV1, VP9, Xvid…) does the actual compression. It decides the **file size at a given quality** and **how long encoding takes**. Nearly all the size difference between two files comes from here.
- **The container** (MP4, MKV, WebM, AVI) is just the wrapper holding the video bitstream plus its audio and subtitle tracks. It adds only rounding-error overhead to the size — what it really decides is **compatibility**, **streaming behaviour**, and **which subtitle/audio track types can ride along**.

> **Myth: "MKV is smaller than MP4."** It isn't. The same H.264 video is the same size in either container. MKV files are used because they can contain high-bitrate video with multiple audio and subtitle tracks in multiple formats. They make distribution easier but they are not as compatible as MP4, especially when they have exotic qualities. Most users only want some of what these fat MKVs contain, so we enable you to choose and move everything to a more compatible container without any quality loss. 


### An unscientific comparison of Containers and Codecs

There are always trade-offs, so you need to decide which is the most important: file size, playback compatibility or the speed at which files can be made. 

So using a scale of 1–10 (higher is better). **Space** = how small at equal quality · **Compat** = how well does it play out-of-the-box across today's phones, TVs and browsers · **Stream** = progressive + adaptive (HLS/DASH) friendliness · **Speed** = encode speed. An asterisk (*) means *if your machine has a hardware encoder for that codec*.

To make files of the same perceptual quality this is roughly how containers and codecs perform.

| Era | Container | Codec | Space | Compat | Stream | Speed |
|-----|-----------|-------|:-:|:-:|:-:|:-:|
| **Modern standard** | MP4 | H.264 | 5.5 | 10 | 9.5 | 8 ★ |
| | MKV | H.264 | 5.5 | 7 | 4 | 8 ★ |
| **More Modern** | MP4 | H.265 | 7.5 | 8 | 8 | 5 ★ |
| | MKV | H.265 | 7.5 | 6.5 | 4 | 5 ★ |
| | WebM | VP9 | 7 | 5.5 | 7 | 3 ★ |
| **Next-gen** | MP4 | AV1 | 9 | 5.5 | 7 | 2 ★ |
| | MKV | AV1 | 9 | 5 | 4.5 | 2 ★ |
| **Legacy** | AVI | Xvid / DivX | 3 | 6 | 2 | 8 |
| | MPG | MPEG-2 | 2 | 6.5 | 3 | 9 |

*(Scores are rough calibration for guidance, not precise benchmarks. Space efficiency is a property of the **codec** — it's identical across containers on the same row.)*

Reading it: **H.264** is the "just works everywhere" baseline, but the least space-efficient modern codec. **H.265** roughly halves the size and still plays on most 2015-and-newer hardware. **AV1** is smaller again, but hardware *decoding* is only on very recent devices. **Legacy** codecs (Xvid, MPEG-2) are both bigger *and* older — almost always worth replacing.

### What do you actually want?

Pick what matters for *your* library — the tool can't guess it:

1. **Compatibility** — must it play on anything you own (→ MP4 + H.264), or is a modern-device-only library fine (→ H.265 / AV1)? Planning to **archive or re-edit** the footage? Consider working in **lossless** first (below) and only making a lossy copy for final delivery.
2. **Space saving** — as small as possible · a modest trim · keep the quality and only shave obvious fat · size doesn't matter.
3. **Encode speed** — as fast as possible (→ hardware encoder) · roughly real-time is fine · time is no object (→ software, best quality-per-bit).

### Platform sweet-spots

- **macOS** — MP4 with H.264 or H.265. Almost every Mac has a *hardware* encoder for one or both, so they're fast *and* high quality: choose H.264 for maximum compatibility, or H.265 when size matters more. Hardware AV1 encoding doesn't exist on Apple silicon yet.
- **Windows / Linux** — depends on your GPU. Recent NVIDIA / Intel / AMD chips add hardware **H.265** and often **AV1** (sometimes VP9), shifting the sweet-spot toward those for much smaller files at similar speed. Without a supported GPU, hardware H.264 or software H.265 is the practical choice.

## Quality tiers

A Quality Tier is **information density**, not a fixed bitrate. Density means **bits per pixel per frame** (bpp) — `bitrate ÷ (pixels × frame-rate)` — which is what actually decides how a file *looks*, because a bitrate only means something once you know the resolution and frame rate it's paying for. 8 Mbps is lavish at 720p, fine at 1080p, and starved at 4K; bits/pixel/frame folds all three into one number.

What Quality to Expect
To make it obvious what quality to expect, we compare to Netflix with full HD videos at 30fps, then extrapolate the 'bpp' that implies. Because bpp is normalised for resolution *and* frame rate, that one anchor scales to any file automatically — a 4K clip gets ~4× the 1080p bitrate, with no per-resolution rules. Frame rate is the one term that is not a straight multiplication: a frame costs *more* bits at a lower frame rate, so it is priced on a measured curve and a 60 fps clip gets ~1.25× the 30 fps bitrate, not 2×.

| Tier | 1080p30 H.264 | bpp | …as H.265 @1080p | What it's for |
|------|--------------|-----|------------------|---------------|
| **OK** | 6.0 Mbps | 0.096 | ~3.6 Mbps | Space-first. Fine for phones, tablets and softer/older content; visible softening on detailed 1080p. |
| **GOOD** | 8.0 Mbps | 0.129 | ~4.8 Mbps | Solid streaming quality you see on the web. |
| **EXCELLENT** *(default)* | 10.5 Mbps | 0.169 | ~6.3 Mbps | Matches the top streaming rung you would get with Netflix or Amazon - with some headroom for a home encoder. The safe default. |
| **STELLAR** | 13.0 Mbps | 0.209 | ~7.8 Mbps | Above streaming, heading toward Blu-ray-lite — for films or grainy/high-motion material you want kept crisp and good for projectors. |
| **INSANE** | 15.5 Mbps | 0.249 | ~9.3 Mbps | Near-transparent for anything sourced from streaming / WEB-DL. Past this, you may as well keep the original. |

*Mbps shown are the tier's reference density, quoted H.264 at 1080p30; the tool derives the real target for every file from its own resolution and frame rate. Frame rate is priced on a measured curve rather than multiplied straight in, so a 1080p30 file lands at 86% of the figure above (9.03 Mbps at EXCELLENT), and a 1080p24 file at exactly the curve's anchor. The H.265 column is the software (libx265) factor, ×0.60; a hardware H.265 run gets ×0.80 at 1080p (EXCELLENT: 8.4 Mbps at the 1080p30 reference). These figures are generated from `Tier` and `HW_HEVC_SCALE` in `vtc/model.py`.*

### What the codec choice changes

The **tier** fixes the quality; the **output codec** fixes how many bits that quality costs.

- **H.265 / HEVC** *(default)* — reaches the same quality as H.264 at less bitrate, the advantage growing with resolution: software (libx265) targets **40 / 50 / 55% less** at ≤1080p / ≤4K / above; hardware (VideoToolbox) targets **20 / 33 / 40% less**, because blind tests showed it needs more bits for the same picture. Plays on essentially all 2015-and-newer hardware. Pick this unless you have a specific reason not to.
- **AV1** — software only on a Mac (SVT-AV1, preset 6). Targets 55 / 62 / 66% below H.264 at ≤1080p / ≤4K / above. The least widely playable of the three: decoding needs recent hardware.
- **H.264 / AVC** — the universal baseline that direct-plays on virtually anything, but ~2× larger at the same quality and increasingly wasteful above 1080p. If you are streaming to many people or all sorts of devices, this offers maximum compatibility (all modern equipment, old TVs, projectors, ancient phones).

EXCELLENT at 1080p24: about 8.4 Mbps in H.264, 5.0 Mbps in software H.265, 6.7 Mbps in hardware H.265.

### How the target is computed
```
target_kbps = tier_bpp × pixels × priced_frame_rate × codec_factor ÷ 1000
priced_frame_rate = 24 × (frame_rate / 24) ** 0.322
```

- **codec_factor** is `1.0` for H.264. For software H.265 it is **×0.60 ≤1080p, ×0.50 ≤4K, ×0.45 above** (a 40 / 50 / 55 % saving); hardware H.265 multiplies these by 0.80/0.60 (`HW_HEVC_SCALE`), giving ×0.80 / ×0.667 / ×0.60. For AV1 it is ×0.45 / ×0.38 / ×0.34.
- Clamped to a **floor of 1500 kbps**, and **never set above the source** — a file is only ever shrunk, never inflated.
- The target is **absolute** — a function of the tier and the file's own pixels/fps, *not* a fraction of the file's current bitrate. This is what makes repeated runs safe (see [Why "thoughtful"](#why-thoughtful)).

**Sanity anchors** (at the 24 fps anchor, where the encoder bands were calibrated): EXCELLENT @1080p → 8.4 Mbps H.264 / ~5.0 Mbps software H.265; EXCELLENT @4K software H.265 → ~16.8 Mbps. A 30 fps file gets 7% more than these, a 50 fps file 27% more, a 60 fps file 34% more.

**Honesty notes.** "Quality" assumes typical film/TV at 24–30 fps; very grainy material may want a tier up. 50/60 fps material is now priced on its own curve rather than linearly (a frame costs more bits at a lower frame rate), anchored at 24 fps where the encoder settings were calibrated. Software (libx264/libx265) uses quality-targeted capped-CRF and often lands below its ceiling. Hardware (VideoToolbox) has no CRF: it encodes at the target bitrate, and at the software H.265 target it scored 1.5–2.8 VMAF lower, which is why hardware H.265 gets ×1.33 the bits. Hardware is far faster. Streaming services hit their numbers with per-shot encoders you don't have, so these anchors sit a little above theirs on purpose. The full derivation lives in [`docs/quality-model.md`](docs/quality-model.md).


## What gets encoded

The scan covers `.mkv`, `.mp4`, `.mov`, `.avi`, `.webm`, `.m4v`, `.ts`, `.wmv`, `.flv`, recursively. Each file is sorted by its **video codec** into one of four actions:

| Source codec | Action |
|---|---|
| **H.264** (`h264`/`avc`) | **Shrink** if it's fat and worth it (see below). If it's already efficient but sits in a non-MP4 container, it's **remuxed** to MP4 instead - so you get better compatibility and no loss of quality. |
| **H.265 / AV1 / VP9** (modern, efficient) | **Not transcoded** by default — re-encoding these costs a generation of quality. If in a non-MP4 container they're **remuxed** losslessly into MP4; if already MP4, left alone. Opt-in: bloated H.265/VP9 files (≥2× over target) can be re-encoded, worst first, with an optional per-run file budget. |
| **Legacy / MP4-incompatible** (MPEG-2, VC-1, Xvid/DivX, WMV, MS-MPEG4, …) | **Transcoded** to your chosen codec at a higher-fidelity setting (CRF two below the tier's band, three for AV1, preset slow), capped at **85% of the source's bitrate** rather than at a tier target. Written as MP4, or MKV when a track needs it. |
| **Mezzanine / other** (ProRes, DNxHD, FFV1, raw, …) | Left untouched. |

The last two behaviours are opt-in, asked once at startup:

- *"If possible, convert files into MP4 for maximum compatibility with NO loss of quality?"* — the lossless **remux** (a fast `-c copy`, no re-encode; also fixes MP4 faststart). Default yes.
- *"If a file uses a codec incompatible with MP4, transcode it with maximum fidelity and convert it to MP4?"* — the legacy **transcode**. Default yes.

The **minimum saving** (default **25 %**; the app offers 15 %, 25 %, 40 % or a custom 1–90 %) is applied twice. Before encoding, a file whose target is not below the source by the bar is not encoded. After encoding, a shrink is kept only if it is smaller by the bar less the re-encode tolerance (default 10 %, so a 25 % bar keeps a file 22.5 % smaller). The app suggests 15 % for H.264 (a trim) and 25 % for H.265/AV1. A remux (lossless) is kept regardless of size; a compatibility transcode is kept unless it is more than 0.5 % larger than the source.

At the end of the run a **space-saved** summary reports the total original size, new size, and bytes/percent saved across every file replaced.

## Streams: video, audio, subtitles

**Video profiles.** H.265 output uses the `main` profile — or `main10` when the source is 10-bit — tagged `hvc1` so Apple players recognise it. AV1 output is always 10-bit, even from an 8-bit source — 10-bit is part of AV1's Main profile so it costs nothing in compatibility — and runs SVT-AV1's subjective tune with variance boost, capped-CRF like the H.26x paths. Film-grain synthesis is deliberately **off**: it has the decoder invent a noise pattern that was never in the source, and this tool's first rule is never to make a file worse — fabricating detail is a different act from keeping it. H.264 output forces 8-bit `yuv420p` + High profile for maximum player compatibility.

**Audio.** By default (passthrough) all audio tracks are stream-copied untouched. When a track can't go into MP4 cleanly (DTS, TrueHD, PCM), the automatic container keeps the file as MKV so the audio is copied; with MP4 forced and that exception switched off, the audio is converted to AAC at 256 kbps (≤2 channels) or 448 kbps (more). Other policies: AAC, AC-3, or FLAC (FLAC forces MKV).

**Subtitles.**

- **Text tracks** (SRT, ASS/SSA, WebVTT — typical in MKVs) are embedded into the MP4 as `mov_text`, all of them.
- If embedding fails, each text track is **extracted to a sidecar `.srt`** next to the output (`Name.eng.srt`, or `Name.1.eng.srt`, `Name.2.ger.srt`… when there are several) — Plex, VLC and Infuse pick these up automatically.
- **Image-based tracks** (PGS from Blu-ray, DVD/DVB bitmaps) can't exist in MP4 and can't become `.srt` without OCR. By default the output is written as MKV so they are kept. With MP4 forced and that exception off (`--container mp4 --drop-image-subs`) they are dropped from the output, **and the original file is then archived instead of deleted, even if you chose "delete originals"** (to the archive folder, `<scan root>/originals` unless you set another), so nothing is irrecoverably lost.
- **Subtitle filters** (app Settings): keep only chosen languages and/or kinds (normal, forced, hearing-impaired).
- Every one of these events is explained in the run report at the end.

## Two ways to run it

The engine is one Python package (`vtc`); everything drives it. There are exactly
two front-ends:

1. **The desktop app** (GUI) — a windowed Mac/Windows app with folder pickers and
   a guided flow. Python, the engine, the interface and a static ffmpeg/ffprobe are
   all bundled, so recipients install nothing.
2. **The CLI** (`vtc`) — the same engine for scripts and servers.

> The original `very_thoughtful_compression.sh` has been retired — the Python CLI
> supersedes it. Its history remains in git.

## Requirements

- The **app** bundles everything — no requirements for end users (see below).
- To run from source you need [`ffmpeg`](https://ffmpeg.org/download.html) and
  `ffprobe` with `libx265` / `libx264` support, and `python3` ≥ 3.11 (the engine and
  CLI are standard-library only; the GUI additionally needs `pywebview`).
- macOS uses VideoToolbox hardware encoding when present; otherwise (and on
  Linux/Windows) it uses `libx265` / `libx264`.

## The desktop app

> ### ⚠️ Windows is experimental — testers welcome
>
> **macOS (Apple Silicon) is the supported build.** It is the platform this is
> developed and tested on, and every release is run against a real library there.
>
> The Windows build compiles and CI produces it, but it is **not yet verified end
> to end** and should be treated as buggy. Known and suspected gaps:
>
> - The interface was rebuilt recently and has only been looked at in WKWebView
>   and Chrome. **WebView2 has no HEVC decoder**, so the quality previews fall
>   back to H.264 there — and the full-screen 1:1 comparison has never been seen
>   on Windows at all.
> - Hardware encoding via **NVENC / QuickSync / AMF** is implemented and probed
>   at runtime, but has not been exercised on real hardware. It falls back to
>   software if the probe fails, so the worst case should be *slow*, not *wrong*.
> - Long-path, permission and network-share behaviour differ from macOS. The
>   engine writes to local scratch and moves the finished file once, which is the
>   safe shape, but it has not been proven against a Windows network volume.
>
> **Nothing about the safety model is platform-specific**: a source is only ever
> replaced after the new file verifies, and originals are archived by default. So
> testing is welcome and low-risk — please open an issue with the log from
> `%LOCALAPPDATA%\VeryThoughtfulCompression\VeryThoughtfulCompression.log`.

Grab `VeryThoughtfulCompression-macos.zip` / `-windows.zip` from the project's
Releases, or build them yourself — see [`packaging/BUILD.md`](packaging/BUILD.md)
(macOS builds locally with `packaging/build_gui_app.sh`; both are also produced by
CI on a version tag, with per-platform code-signing/notarization instructions).
Recipient install + first-launch notes live in
[`packaging/APP_README.txt`](packaging/APP_README.txt).

In the window: choose a media folder, answer the seven questions on the left
(codec, quality tier, frame size, minimum saving, encoder, destination, ignore
rules), and when every section is set the finished configuration comes to the
centre — click any setting there to change it, then Start. Nothing is written until
you do. How non-MP4 files are handled is asked after the scan when the folder
contains any, and lives in Settings. The quality previews encode a sample of the
largest file with the run's codec and encoder; tiers that would leave that file
alone are marked.

**Utilities** (File health, Faststart) scan a folder and fix what they find.
**A fix replaces the file in place, with no archive copy**, whatever the
Destination setting says; a fix that changes the container deletes the original.

## The CLI

```bash
pip install .           # or: pipx install .   (exposes `vtc` and `vtc-gui`)
vtc [SRC] [options]     # or, from source: python -m vtc.cli [SRC]
```

`SRC` is the directory to scan recursively; omit it (or pass `-i`) for the
interactive prompts. The main settings are flags (subtitle filters, audio bitrates,
the keep-format and leave-non-MP4 options, and the Video tuning numbers are app-only):

**Quality** — `--codec {h265,h264,av1}` · `--tier {ok,good,excellent,stellar,insane}` ·
`--min-saving 0.25` (fraction a shrink must save; kept down to 22.5 % at 0.25) · `--bpp 0.12`
(retune the chosen tier's density — see [the quality model](docs/quality-model.md)) ·
`--max-height 1080` (cap the output frame's short edge; nothing is upscaled).
**Bloated modern sources** — `--reencode-modern` · `--modern-over 2.0` ·
`--modern-codec hevc` (repeatable; default hevc, vp9) · `--modern-max N`.
**Ignore rules** — `--ignore-under MB` · `--ignore-over MB` · `--ignore-ext .avi` ·
`--ignore-name sample` (both repeatable). An ignored file is left out of the scan
entirely: it is never probed, counted, estimated or reported.
**Compatibility** — `--no-remux` · `--no-transcode` · `--container {auto,mp4,mkv}` ·
`--audio {passthrough,aac,ac3,flac}` · `--drop-image-subs`.
**Execution** — `--encoder {auto,hardware,software}` · `--jobs N` ·
`--software-file PATH` (repeatable: encode just these files in software even on a
hardware run — the GUI offers this as a tick-list after the scan).
**Destination** — `--output DIR` (mirror the tree) · `--flat` ·
`--originals {archive,delete,keep}` · `--archive-dir DIR`.
**Other** — `--dry-run` (decide + report, encode nothing) · `--no-ledger` /
`--ledger-file` · `--clear-history` (empty the resume ledger first) ·
`--ffmpeg` / `--ffprobe` (override the binaries) · `--version`.
**Utilities** — `--faststart` / `--health` (report only) · `--fix` (repair in place,
no archive) · `--deep` (with `--health`: decode 20 s of each file; with `--fix` it
also allows an index rebuild and a re-encode). **Benchmark** — `--benchmark`
· `--benchmark-samples 2` · `--benchmark-seconds 30`.

Run `vtc --help` for the full list and defaults.

### Stopping a run

In the app, **Stop after current file** (with parallel jobs, **Stop after the N files in flight**) finishes those and skips the rest; **Stop now**
kills the encodes in flight (their originals are untouched). In the CLI, Ctrl-C
interrupts the run. Either way the ledger lets the next run continue where this
one stopped.

## Bitrate model (the maths)

```
tier_bpp     = ref_mbps × 1e6 ÷ (1920 × 1080 × 30)          # per-tier constant
codec_factor = 1.0 (H.264)
             | 0.60 ≤1080p / 0.50 ≤4K / 0.45 >4K (software H.265; hardware ×0.80/0.60)
             | 0.45 / 0.38 / 0.34 (AV1)
target_kbps  = tier_bpp × pixels × priced_frame_rate × codec_factor ÷ 1000
target_kbps  = min(source_kbps, max(BITRATE_FLOOR, target_kbps))   # floored; never inflate
```

A source is re-encoded **only when** `source_kbps > target_kbps × TIER_OVER_TOLERANCE` (default `1.10`); otherwise it's left at tier. The target depends only on the tier and the file's own resolution/frame rate — never on the file's current bitrate — so repeated runs converge instead of shrinking a file again and again.

The video bitrate is taken from the stream, else from the container total less the audio. If no bitrate is known at all, the file is not shrunk (it is still remuxed if it sits in a non-MP4 container). The full rationale, calibration and validation live in [`docs/quality-model.md`](docs/quality-model.md).

## Encoding strategy

Attempts are ordered so a normal file takes exactly one pass. MP4: embed text subs with the audio policy's first attempt → the AAC fallback → (only if subtitles were the problem) the same without embedded subs, followed by sidecar `.srt` extraction. MKV: every kept track is mapped in and only the audio attempts vary.

On macOS, VideoToolbox hardware encoding is used when available. Otherwise — or with `--encoder software` — `libx265` / `libx264` runs `preset=medium` at **the CRF band measured for that tier** (x265 24 / 21 / 19 / 18 / 16 and x264 21 / 18 / 16 / 15 / 14, from OK to Insane; a TRANSCODE pass sits two lower still, at `preset=slow`). SVT-AV1 runs preset 6 (4 for a transcode) at 32 / 28 / 24 / 21 / 19, with `mbr-overshoot-pct=10`. All are quality-targeted but capped **at** the tier target with a tight `-maxrate` / `-bufsize` (≈1 s). Capping at the target rather than above it is what lets a software re-encode land at tier and be recognised as done on the next run, so repeated runs converge.

MP4 output always includes `-movflags +faststart` so files are immediately streamable.

## Run report

At the end of each run the CLI prints a consolidated report of anything that needs your attention:

```
══════════════════════════════════════════════════════════
 RUN REPORT — 2 file(s) with notes, warnings or errors
   NOTE  = informational (e.g. why an original was archived)
   WARN  = worth a manual check
   ERROR = file could not be converted; source untouched
══════════════════════════════════════════════════════════
  [NOTE: original archived to /Volumes/NAS/Movies/originals instead of deleted — 2 image-based subtitle track(s) (hdmv_pgs_subtitle) cannot be carried into MP4]
    /Volumes/NAS/Movies/BluRayRip.mkv

  [ERROR: encoded file failed validation (only 1840s of 2710s written (truncated)) — original left untouched]
    /Volumes/NAS/Movies/Problematic.mp4

══════════════════════════════════════════════════════════
```

| Label | Meaning |
|-------|---------|
| `NOTE` (subtitles) | Subtitle tracks couldn't all be carried over; explains where the original went (archived, kept) or that sidecar `.srt` files were written. |
| `NOTE` (not tried again) | Encoded on an earlier run and too small a saving; not encoded again at the same target. |
| `WARN` (unreadable) | ffprobe could not read the file; it may be corrupt or truncated. |
| `ERROR` | The encode failed, the new file failed validation, the destination refused the write, or an unexpected error occurred. The source file was left untouched. |

## License

[MIT](LICENSE) — see the license file for the FFmpeg compatibility note.
