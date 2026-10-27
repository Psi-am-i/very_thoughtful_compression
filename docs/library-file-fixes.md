# Library file fixes — detection and repair reference for VTC Utilities

VTC's **Utilities** mode has two tools, both built: engine in `vtc/utilities.py`
and `vtc/mp4index.py` (the sample-index rebuild), CLI flags `--faststart` /
`--health` / `--fix` / `--deep`, GUI calls `Api.utility_scan` / `utility_fix` /
`stop_utility`.

1. **Faststart remux** — move the index (`moov`, or MKV `Cues`) to the front,
   optionally changing container.
2. **File health** — detect faults (DRM, truncation, unreadable, sample-index
   desync, chapters past the real end, decode errors) and repair what can be
   repaired: remux, lossless index rebuild, and a re-encode at the file's own
   bitrate as the last rung.

§§0–4a and §5–6 are the reference the tools were built from: the logic proven in
four sibling tools, with provenance. §4b is what VTC ships. Where behaviour is not
established by the source, it says so.

### What a fix does to the original

**Every Utilities fix replaces the file in place. There is no archive copy, whatever
the compression run's Destination setting says.** The fixed file is written to a
hidden temp beside the source, `.{stem}.{tag}.part{ext}` (tag `faststart`, `reindex`
or `repair`; `_temp_beside`, `vtc/utilities.py`), and renamed over it. When the
extension changes (a container change, or a rebuild or re-encode that writes `.mp4`
from an `.mkv`/`.avi`), the original is deleted (`path.unlink`). An index rebuild that
recovers fewer frames than the file has (18,493 of 20,927 in the measured case below)
still replaces the original. The GUI intro states this; the CLI `--fix` help does not.

### What runs, CLI and GUI

| | CLI | GUI |
|---|---|---|
| Scan | `--faststart` or `--health`; report only, nothing changed | Choosing a tool opens its settings and starts nothing; **Start scan** runs it; every setting is locked while it runs |
| Decode census | Off; `--deep` adds a 20 s census to `--health` | *Decode*: Headers (default) · +20s · Whole file |
| Apply | `--fix` | *After the scan*: **I'll choose** (select files, press the fix button) or **Fix every file** / **Repair every file** (all fixable files selected; you still press the button) |
| Index rebuild and repair re-encode | Enabled by `--deep` together with `--fix` (`fix_health(…, allow_reencode=deep)`, `vtc/cli.py`) | **Deep repair** checkbox, off by default |
| Changing decode depth after a scan | — | Results marked out of date ("Changed — scan again to apply"); the button reads **Scan again** |

Without the rebuild/re-encode switch, `fix_health` applies only a remux and reports
any other fault as "needs a re-encode, which was not enabled". The GUI fix pass
re-scans each selected file at a 20 s census before fixing it.

Utilities run ffmpeg through their own `_run` (`subprocess.run`, 3600 s timeout),
writing beside the source on its own volume, not through the compression pipeline's
local scratch, `_run_ffmpeg` or `vtc/netmove.py`. Stop takes effect between files. A
repair re-encode that takes longer than an hour fails on the timeout and leaves the
original in place.

## Provenance — the four repos

| Repo / file | What it is | Language | Relevance to VTC Utilities |
|---|---|---|---|
| `mp4-repair/repair_mp4.py` (+ `README.md`, `repair-guide.html`) | Deep MP4 repair: rebuilds a desynchronised H.264 sample index by parsing the elementary stream directly. Pure stream copy, no re-encode. | Python 3, stdlib only (`ffmpeg`/`ffprobe` on PATH) | Best basis for the **deepest tier** of health-fix, and for the *detection* of NAL/index damage. Refuses HEVC/VFR. |
| `everything_2_faststart_mp4/everything_2_faststart_mp4.sh` (+ `README.md`, `LICENSE`) | Batch converter/remuxer to faststart MP4 across MKV/AVI/MPG/WMV/MP4, with faststart detection, subtitle sidecars, archive/delete of originals. | Bash + small inline `python3` snippets | Best basis for **Faststart remux** (tool 1): the exact faststart detection and remux/container-change commands live here. |
| `fix-stash-video-errors/fix_stash_video_errors.sh` | Batch fixer that parses a Stash debug log, classifies errors (NAL / exit-69 / unreadable / missing), and re-encodes the bad files at their existing bitrate. | Bash + inline `python3` log parser | Best basis for the **re-encode-at-existing-BPP fallback** of tool 2, and the canonical NAL / exit-69 error signatures. |
| `partyviz/` | **Not relevant.** A live webcam "entrance visuals" capture app (OpenCV + MediaPipe pose/face embedding, person cropping). Its only `ffmpeg`/`subprocess` hits are camera capture and its launcher venv; nothing about video-file error detection or repair. Mentioned here only to record that it was checked and set aside. | Python | none |

> **Updated 2026-09-02:** the local `everything_2_faststart_mp4/` was stale; the
> latest version (pulled from Atlas) adds `CHANGELOG.md` and *fixes* the faststart
> detection this doc originally described. §1a and §2 below now reflect the
> corrected **atom-walk** detection and the CHANGELOG's real-library gotchas
> (`moov` > 4 MB, MKV Cues, temp-file placement, exit-status handling). Implement
> the atom-walk, not the byte-scan.

---

## 0. ⚠️ A REMUX IS NOT ALWAYS HARMLESS

Everyone treats a stream-copy remux as free. It rewrites the container, touches no
pixels, and the output is byte-identical stream for stream — so it gets used as a
casual first move: fix faststart, change container, "try a remux and see". That
reasoning is sound for a healthy file and **wrong for a damaged one**, in a way that
is silent, permanent, and easy to cause by accident.

A remux copies samples out **according to the index**. When the index is
desynchronised from the media — the `stsz`/`stco` tables no longer describing the
bytes in `mdat` — the offsets it follows point at the wrong bytes. The payload in the
damaged span is normally *intact and recoverable*, because H.264 is self-describing;
a remux reads it through the broken map and writes the result out as the new truth.
The recoverable frames do not survive that.

Measured on a real 1.67 GB file with damage from 8:39 to 10:00:

| index rebuild run on | frames recovered | residual decode errors |
|---|---|---|
| the pristine file | **20,915** of 20,927 | **0** |
| the same file, remuxed first | 18,493 of 20,927 | 21 |

A step described as lossless destroyed 2,400 intact frames, permanently, and reported
success. Worse, the obvious verification agrees with it: the remuxed file decodes
cleanly at the head, so a bounded decode census pronounces it repaired.

**The rule.** Anything that rewrites a container checks the index first:

- `utilities.remux_faststart()` refuses a desynchronised file outright and says to
  repair it first. It does *not* quietly do something else. The check costs ~0.4s on
  a 1.67 GB file, because it reads sample headers and never the payload.
- The faststart **scan** flags such a file up front, so a batch does not stop halfway.
- The repair ladder picks its rung by the **fault**: an index fault goes straight to
  the lossless rebuild, and only other faults start with a remux.
- The main compression pipeline is not exposed — it only chooses `REMUX` for a source
  that is not already MP4, and this is an MP4 phenomenon. That is pinned by a test, so
  if the condition ever changes the guard has to follow it there.

The reason this deserves a section of its own is that the belief it contradicts is
almost universal, including in this codebase's own earlier reasoning: the first
version of the repair ladder remuxed first *precisely because* it was "cheap and
harmless", and the resulting damage looked like a success.

---

## 1. Error classes handled

Each class lists how it is **detected** and how it is **fixed**, with the exact
command and its source repo.

### 1a. moov atom not at front (not faststart)
*Provenance: `everything_2_faststart_mp4.sh` — `is_faststart()`.*

**Detect** — walk the top-level box list and see which of `moov` / `mdat` comes
first, reading only each box's 8-byte header and skipping by its declared size:

```python
# is_faststart(): walk top-level boxes (NOT a byte-scan)
#   size,typ = struct.unpack('>I4s', f.read(8))
#   size==1 → 64-bit largesize (read 8 more); size==0 → box runs to EOF
#   moov reached first → already faststart (skip); mdat first → needs the pass
```

Costs a handful of small header reads per file, regardless of size.

⚠️ **Do NOT use the old first-4 MB byte-scan** (`head.find(b'moov')` /
`b'mdat'`). The CHANGELOG documents why: in a faststart file `moov` comes first
and can be **4–8 MB** (sample tables scale with frame/packet count), so when
`moov` exceeds the 4 MB window `mdat` falls outside it, `find` returns −1, and the
file is misreported as *not* faststart — then rewritten on **every** run, forever.
Measured on a real 1,627-file library: **103 of 1,416 faststart files (7.3%)** hit
this, worst on long episodic TV; observed `moov` up to 7.68 MB. The atom-walk is
correct for any `moov` size.

**Fix (MP4)** — stream-copy remux with the faststart flag; the video map is also
optional so audio-only MP4s don't fail:

```sh
ffmpeg -i IN -map 0:v? -map 0:a? -map 0:s? -c copy -movflags +faststart -f mp4 OUT
```

**Fix (MKV)** — MKV has no `moov`/`mdat`; move the **Cues** index ahead of the
clusters in place (verified lossless — per-stream MD5 identical, chapters
preserved):

```sh
ffmpeg -i IN -map 0 -c copy -cues_to_front 1 OUT.mkv
```

The output is walked again before it replaces the source, so a pass that silently
fails to move `moov`/`Cues` is caught. In the sibling script the temp is a hidden,
extension-less `.<name>.faststart.part` **beside** the source (same filesystem →
atomic rename), outside the `*.mp4` scan glob so an in-flight temp is never picked
up as another input; ffmpeg's exit status and non-empty output are verified before
the `mv`. VTC's temp keeps the extension, `.{stem}.faststart.part{ext}`, and is deleted
on any failure. The folder walk (`iter_scan_entries`, `vtc/pipeline.py`) skips only
`._` files, so a temp left behind by a crash or kill matches the video extensions and
is picked up by the next scan.

### 1b. NAL-unit errors / desynchronised sample index
*Provenance: `mp4-repair/repair_mp4.py`, `repair-guide.html`; error strings also matched by `fix_stash_video_errors.sh`.*

The signature — from ffmpeg/VLC on decode:

```
[h264] Invalid NAL unit size (1917467621 > 77054)
[h264] Error splitting the input into NAL units
[h264] missing picture in access unit with size N
```

Meaning: an H.264 sample is a chain of length-prefixed NAL units (4-byte
big-endian length, that many payload bytes, repeat to end of sample). A wild
length like `1917467621` is ordinary payload being read as a length — the
container's `stsz` sizes / `stco` offsets no longer describe the bytes in
`mdat`. The payload is usually intact; only the map to it is wrong.

**Detect** — two levels:

- *Census / scope* (cheap, whole file). Run a full decode to null and count
  errors:

  ```sh
  ffmpeg -v error -i IN -f null -
  ```

  Lines containing `h264 @` / `aac @` are decode errors. Zero errors → nothing
  to repair.

- *Per-sample localisation* (`repair_mp4.py::chain_ok`). For every video packet
  (from `ffprobe -show_packets` giving `pos`,`size`), validate that the sample
  is a clean length-prefix chain, reading only the 4-byte headers, never the
  payload:

  ```python
  def chain_ok(mm, pos, size, nls=4):
      off = 0
      while off + nls <= size:
          L = int.from_bytes(mm[pos+off:pos+off+nls], 'big')
          if not (1 <= L <= 2_000_000) or off + nls + L > size:
              return False
          off += nls + L
      return off == size      # must land exactly on the sample end
  ```

  Consecutive failing samples are grouped into damaged byte-regions (with
  frame index, time span, and MB size reported).

**Fix** — index rebuild by parsing the elementary stream (no re-encode). The
`repair_mp4.py` pipeline, verbatim in intent:

1. **Localise** damaged spans via `chain_ok`.
2. **Recover** — `scan_runs`/`access_units`: scan each damaged span for maximal
   chains of ≥4 valid length-prefixed NALs (a 4-deep chain effectively never
   occurs in noise), grouped into access units (one coded picture each).
3. **Re-time** — `compute_ranks`: derive each recovered frame's *display* order
   from its picture order count, parsed from the slice header
   (`parse_sps`/`parse_pps`/`parse_slice`). **This step is load-bearing** (see
   the Annex-B trap, §3).
4. **Trim the seam** — `trim_to_block`: drop the last (usually half-overwritten)
   frame before damage, then trim until display ranks form a complete `0…n-1`
   block so segment joins can't overlap timestamps.
5. **Rebuild tables** — `build_moov`: write fresh `stts`, `ctts`, `stss`,
   `stsc`, `stsz`, `co64` and an edit list around the *original* sample bytes.
   Muxed via a final stream copy:

   ```sh
   # video-only, or with rebuilt audio mapped in:
   ffmpeg -v error -i VIDEO.mp4 [-i AUDIO.aac -map 0:v -map 1:a -bsf:a aac_adtstoasc] \
          -c copy -movflags +faststart OUT.mp4
   ```

Audio: AAC in MP4 has no sync words, so audio *inside* a damaged span cannot be
recovered; the tool substitutes exactly enough silence for the next real audio
frame to land where the picture resumes (`anullsrc` → aac → adts; priming
frames skipped). `--keep-audio-gap` drops it instead (shortens file, breaks
sync). Non-AAC audio is carried through untouched.

**Verify** — a clean decode is *not* enough; ordering must be checked too:

```sh
# 1. no decode errors
ffmpeg -v error -i OUT.mp4 -f null -
# 2. timing survived — expect pts != dts and has_b_frames=1
ffprobe -v error -select_streams v:0 -read_intervals %+2 \
        -show_entries packet=pts,dts -of csv=p=0 OUT.mp4
# 3. mean inter-frame difference over an undamaged stretch matches the original
```

### 1c. Truncated / structurally-damaged container
*Provenance: `mp4-repair/repair-guide.html` diagnosis ladder; `fix_stash_video_errors.sh` "broken" class.*

These look like 1b but are **not** index-desync and are not fixable by index
rebuild — rule them out first:

| Check | Command / method | Rules out |
|---|---|---|
| size vs bitrate | `ffprobe -show_format` — `duration × bitrate` should ≈ file size | truncated download |
| atom walk | parse top-level boxes to EOF; `mdat` should end exactly at EOF (watch the 64-bit form: `size==1`, real length in following 8 bytes) | truncation / structural damage |
| sample entry | inspect `stsd`; `encv`/`senc` ⇒ encrypted (DRM), `avc1` ⇒ plain | DRM |
| error census | `ffmpeg -v error -i F -f null -` | scope; shows if audio is hit too |

`fix_stash_video_errors.sh` detects the hard case from a Stash log line
`FFProbe encountered an error with <PATH>` and classifies the file **broken**
(unreadable). Its only "fix" is to *report* and optionally delete — a
genuinely broken/incomplete file is not repairable, re-download is the honest
answer.

### 1d. ffmpeg exit status 69 / frame-extraction failures
*Provenance: `fix_stash_video_errors.sh` (Category 1/2).*

**Detect** — from a log/stderr, any of these patterns marks a file
**re-encode**:

```
Invalid NAL | missing picture in access unit | Error splitting the input into NAL
exit status 69
ffmpeg command produced no output | failed to generate marker image.*error running ffmpeg | image: unknown format
```

`exit status 69` is Stash/ffmpeg's signal that thumbnail/marker generation
failed on a bitstream it couldn't decode cleanly — the same underlying class as
the NAL errors, surfaced at the application layer.

**Fix** — re-encode video in software at the source's own bitrate cap
(faststart in one pass), audio copied if possible else AAC:

```sh
# primary: keep audio
ffmpeg -y -i IN -c:v libx264 -crf 18 -maxrate <src>k -bufsize <2×src>k \
       -c:a copy -movflags +faststart TMP
# fallback: re-encode audio
ffmpeg -y -i IN -c:v libx264 -crf 18 -maxrate <src>k -bufsize <2×src>k \
       -c:a aac -b:a 384k -movflags +faststart TMP
```

`<src>` comes from `ffprobe format=bit_rate` (kbps), falling back to the video
stream's `stream=bit_rate`, and finally to an `8000k` cap (`bufsize` = 2×
maxrate = `16000k`). On success the temp replaces the file in place (`mv -f`).
Files that fail even this are offered for deletion.

> This is the "re-encode at the file's existing bitrate/BPP" fallback the brief
> asks for — **capped-CRF at the source bitrate**, so the output cannot exceed
> the input's rate. VTC's compression path is also capped CRF, at a per-tier CRF
> band (`_SHRINK_BANDS`, `vtc/encode.py`: x264 21 → 14, x265 24 → 16, SVT-AV1
> 32 → 19 from OK to INSANE) with `-maxrate` = `-bufsize` = the tier target. VTC's
> repair re-encode (`repair_reencode`, `vtc/utilities.py`) uses this command's
> shape, not the tier bands: libx264 CRF 18, `-maxrate` = the source's container
> bitrate (else the video stream's, else 8000 kbps; never below 500), `-bufsize`
> 2× that, audio copied, else AAC 384 kbps, written as `.mp4`.

### 1e. Codec incompatible with MP4 (needs transcode to remux)
*Provenance: `everything_2_faststart_mp4.sh` — `needs_transcode_video()`.*

**Detect** — the primary video codec cannot be stream-copied into MP4:

```sh
ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 IN
# wmv1|wmv2|wmv3|vc1|msmpeg4v1|msmpeg4v2|msmpeg4v3|msmpeg4  → must transcode
```

**Fix** — re-encode video (audio to AAC) at the source bitrate cap:

```sh
ffmpeg -y -i IN -map 0:v -map 0:a -c:v libx264 -crf 18 -preset slow \
       -maxrate <src>k -bufsize <2×src>k -c:a aac -b:a 384k OUT
```

Audio-only incompatibility (video copies fine, audio codec won't go into MP4)
is handled by a two-stage fallback: try `-c copy`; if that fails, retry with
`-c:v copy -c:a aac -b:a 384k`, logged as an `AUDIO` problem.

### 1f. Chapters / markers beyond real duration
**None of the four sibling repos detects or fixes this** (absence confirmed by
reading all four). VTC implements it as `chapters_past_duration`
(`vtc/utilities.py`): chapter times against the real duration with 1 s slack,
fixed by a remux. The shape it was built from (not from source): read chapter
markers via `ffprobe -show_chapters -of json`, read true media duration via
`ffprobe -show_format`/`-show_streams`, flag any chapter `start_time`/`end_time`
past the stream duration, and drop or clamp them with a metadata remux
(`ffmpeg -i IN -map_chapters -1 -c copy OUT` to strip all chapters, or write a
corrected chapter metadata file with `-map_metadata`/`-i chapters.txt`). This is
the one class with **no proven reference implementation** here.

---

## 2. Faststart remux (VTC tool 1)
*Provenance: `everything_2_faststart_mp4.sh`.*

**Need detection** — `is_faststart()` (see §1a): **atom-walk** of the top-level
boxes, faststart iff `moov` precedes `mdat` (NOT the old first-4 MB byte-scan —
that misfires when `moov` > 4 MB). MKV uses the EBML **Cues** equivalent
(`mkv_cues_front()`). Non-MP4 inputs going to MP4 always go through remux.

**The remux command** — for an existing MP4 that isn't faststart (optional video
map so audio-only files don't fail):

```sh
ffmpeg -i IN.mp4 -map 0:v? -map 0:a? -map 0:s? -c copy -movflags +faststart -f mp4 OUT.mp4
```

**Container change** — the same tool converts other containers *into* faststart
MP4. Stream-copy is tried first; codec-driven fallbacks kick in:

| Input | Strategy (in order) |
|---|---|
| `.mkv` | `-c copy` video+audio → MP4; on failure `-c:v copy -c:a aac -b:a 384k`; on failure full libx264 transcode |
| `.avi` `.mpg` `.mpeg` | `-c:v copy -c:a aac -b:a 384k`; on failure full libx264 transcode |
| `.wmv` (and vc1/wmv3/msmpeg4 in any container) | always `-c:v libx264 -crf 18 -preset slow -maxrate <src>k -bufsize <2×> -c:a aac -b:a 384k` (cannot stream-copy into MP4) |
| `.mp4` | faststart check + fix only, never re-encoded |

In `both` mode the tool remuxes to a temp, then — **only if the temp isn't
already faststart** — runs a second `-c copy -movflags +faststart` pass
(`-map 0`). This "check the intermediate before paying for a second pass" is the
main efficiency gotcha worth carrying into VTC.

**Edge cases / gotchas** (from the script + README, since there is no CHANGELOG):

- **Optional-stream mapping.** `-map 0:a?` / `-map 0:s?` prevent video-only
  files from erroring — a real trap if VTC hard-codes `-map 0:a`.
- **Use the atom-walk detection, not a byte-scan** (see §1a): the first-4 MB
  scan misreported **7.3% of a real 1,627-file library** (`moov` > 4 MB, up to
  7.68 MB) and reprocessed them forever. The walk reads only box headers.
- **MKV faststart = Cues to front**, not a container change:
  `ffmpeg -i IN -map 0 -c copy -cues_to_front 1` (lossless stream copy). Only MP4
  uses `-movflags +faststart`. A file that fails the Cues walk is usually
  genuinely corrupt (also fails `ffprobe`), not merely unoptimised — report it.
- **Temp file must sit outside the scan glob.** Write a hidden, extension-less
  `.<name>.faststart.part` beside the source; a `*.faststart.tmp.mp4` temp gets
  swept up by the `*.mp4` `find` and reprocessed. Verify ffmpeg exit status +
  non-empty output + re-check faststart before the atomic `mv`.
- **Local temp then move.** All work happens in `/tmp/mp4work`, then `mv -f` to
  destination — built so network drives see one sequential write, not partial
  writes. VTC's compression pipeline does the same (local scratch, then
  `vtc/netmove.py`); VTC's Utilities do not: they write the temp beside the source,
  on its own volume (see *What runs, CLI and GUI* at the top).
- **Subtitle sidecars.** Text subtitle tracks (subrip/ass/ssa/webvtt/mov_text/
  text) are exported to `NAME.subNN.<lang>.srt` next to the output; image subs
  are left in place. VTC's `resolve_container`/`_select_subs` already covers
  this ground.
- **Empty-output guard.** If the output MP4 is missing/empty, the source is
  kept and a `WARN` is logged — never delete the original before confirming a
  non-empty result.

---

## 3. MP4 repair (`repair_mp4.py`) — strategy, interface, deps
*Provenance: `mp4-repair/`.*

**Scope / refusals.** H.264 video + AAC audio, **constant frame rate only**. It
explicitly `die()`s on: non-H.264 video, HEVC, variable frame rate
(`d[0] != d[-1]`), `pic_order_cnt_type 1`, unsupported NAL length size, negative
composition offsets, a non-self-contained trailing segment. These are hard
guard-rails, not silent best-effort.

**What it detects.** A sample index (`stsz`/`stco`) desynchronised from `mdat`,
localised per-sample via `chain_ok` and grouped into contiguous damaged regions
(§1b).

**Repair pipeline** (single strategy, no re-encode fallback):
localise → recover NAL runs → regroup into access units → re-time from picture
order count → trim seam → rebuild sample tables → mux with `-c copy -movflags
+faststart`. It rebuilds `moov` by hand (`build_moov` writes `ftyp`+`mdat`+`moov`
directly), then re-muxes through ffmpeg so the output is a normal faststart MP4.

**The one trap it exists to avoid** (from `repair-guide.html` §05 and the
README): do **not** route recovered video through a raw Annex-B `.h264` file and
`-c copy`. Annex-B carries no timestamps, so ffmpeg sets `pts = dts`, flattening
`ctts`, and every B-frame then displays in decode order — decodes clean, plays
*worse* than the broken original. The fix is to reconstruct display order from
the picture order count and write `ctts` yourself:

```python
delay = max(1, max(i - s['rank'] for i, s in enumerate(samples)))
for i, s in enumerate(samples):
    s['ctts'] = (s['rank'] + delay - i) * tick   # must be >= 0
```

**CLI / interface:**

```sh
python3 repair_mp4.py INPUT.mp4                 # -> "INPUT (repaired).mp4"
python3 repair_mp4.py INPUT.mp4 -o OUT.mp4
python3 repair_mp4.py INPUT.mp4 --dry-run       # diagnose only, writes nothing
python3 repair_mp4.py INPUT.mp4 --keep-audio-gap
```

The sibling script never modifies the input; refuses to write over it; writes
nothing if the file is healthy; ends with a decode pass and prints the residual
error count. VTC's rebuild (`rebuild_index`, `vtc/utilities.py`) replaces the
input in place (see *What a fix does to the original* at the top).

**Dependencies:** Python 3 **stdlib only** (`argparse, json, mmap, os, struct,
subprocess, sys, tempfile`) plus `ffmpeg`/`ffprobe` on PATH. No third-party
packages. This makes it near drop-in for VTC's Python package.

---

## 4. Batch video-error fix (`fix_stash_video_errors.sh`)
*Provenance: `fix-stash-video-errors/`.*

**What it is.** A one-shot batch fixer keyed off a **Stash debug log** (default
`~/Library/Log/Stash/stash-debug.log`). It is log-driven, not a filesystem
scan — it fixes exactly the files Stash flagged.

**Parse** (inline `python3`, ANSI-stripped, only lines containing `ERRO`):

| Category | Log signature | Action |
|---|---|---|
| re-encode | `Invalid NAL` / `missing picture in access unit` / `Error splitting the input into NAL` / `exit status 69` / `ffmpeg command produced no output` / `failed to generate marker image…` / `image: unknown format` | re-encode (§1d) |
| broken | `FFProbe encountered an error with <PATH>` | report; optional delete (unreadable — `broken` takes priority over `reencode` for the same path) |
| missing | `no such file or directory` | report only (already gone) |
| app-level | missing scene IDs, duplicate performers | ignored (not a video-file problem) |

File paths are pulled from the log with several regexes (all anchored to
`/Volumes/…`): the `ffmpeg -i` argument, angle-bracketed `-i`, quoted paths, and
the `FFProbe encountered an error with <…>` form.

**Commands it runs.** Bitrate probe then capped-CRF software re-encode, exactly
as §1d. Everything is interactive (prompts to re-encode / to delete broken /
to delete files that failed re-encode). Output replaces the source in place.
Reminder printed at the end to re-run Stash "Generate".

**Reusability.** The *classification table and error signatures* are the
valuable part for VTC — the log-parsing front-end is Stash-specific and should
be dropped. The re-encode command is directly reusable (and already mirrors
VTC's own capped-CRF path).

---

## 4a. THE INVENTORY — every check and every fix

The complete list, so nobody has to read the source to find out what this does.

### Tool 1 — Faststart

| Check | How | Remedy |
|---|---|---|
| Index after the media (MP4) | Walk top-level boxes; first of `moov`/`mdat` wins | Stream-copy remux, `+faststart` |
| Index after the media (MKV) | Walk the Segment's children; first of `Cues`/`Cluster` wins | Stream-copy remux, `-cues_to_front 1` |
| Codec cannot enter MP4 | `wmv1/2/3`, `vc1`, `msmpeg4*` | **Refused before starting**, source untouched — MKV unaffected |

An optional container change (keep / to MP4 / to MKV) rides along. Verified lossless
by per-stream MD5 on a real 1,133 MB, 32-track episode.

### Tool 2 — File health

| Check | How | Remedy |
|---|---|---|
| **DRM / encrypted** | `pssh`/`sinf`/`senc`/`encv`/`enca` inside `moov` — a header read | **None**, and saying so is the point |
| Chapters past the real end | `-show_chapters` vs duration, 1s slack | Remux |
| Truncated container | Last top-level box ends past EOF | **None** — a half-downloaded file is gone, not broken |
| Unreadable | Probe fails (DRM and truncation are checked first, so they answer instead) | None |
| **Index desynchronised from the media** | `chain_ok` over every sample — 4-byte headers only, never the payload | The ladder below |
| Bitstream damage / NAL errors | Decode census — off by default, a bounded window (20 s) or the whole file when chosen, **full once anything is found** | The ladder below |

The index check is a **default**, not a `--deep` extra, because it is both cheap and
the one that catches what sampling cannot. Measured on a real 1.67 GB, 11:38 file
whose damage begins at **8:39**: it found 2,445 bad samples in **0.4 s**, while a
30-second decode census took 1.2 s and reported the file perfectly healthy. Its cost
scales with the sample *count*, not the file size.

**Once damage is found, the whole file is checked.** A bounded census is a scanning
compromise; on a file already known to be damaged it is the wrong economy. The full
count is also the only honest "before" figure — without it there is no way to judge
whether a repair actually improved anything. On that same file: 10,954 decode errors.

### The repair ladder — chosen by the fault, not by cost

⚠️ **A remux must not precede an index rebuild.** The rebuild scans the raw bytes of
the damaged span for valid NAL chains; a remux rewrites those samples according to
the *broken* index, scrambling the recoverable payload on the way out. Measured on a
real 1.67 GB file: rebuilding the pristine file recovered **20,915 of 20,927 frames
with 0 residual errors**; rebuilding the same file after a remux recovered **18,493
with 21** — the "harmless, lossless" first step had destroyed 2,400 intact frames.
So an index fault goes straight to the rebuild; everything else starts with a remux.

### The rungs — least destructive first

The order depends on the fault (`fix_health`, `vtc/utilities.py`):

- **Index fault:** rebuild → remux (index check skipped, the rebuild has just run)
  → re-encode.
- **Any other fault that needs more than a remux:** remux → rebuild → re-encode.
- **A fault whose remedy is a remux** (chapters past the end): remux only.

1. **Remux** — seconds, lossless. Tried even when the symptom looks deeper, because
   a container-level fault often presents as a decode error.
2. **Sample-index rebuild** (`vtc/mp4index.py`) — still **no re-encode**: the payload
   is intact and self-describing, so only the container's map to it is rewritten.
   Minutes and no quality, against an hour and a generation. Opt-in with the same
   switch as the re-encode (`--deep` with `--fix`; GUI **Deep repair**), and it runs
   *before* any re-encode is considered.
3. **Re-encode** — last, because it is the only rung that spends quality. Capped-CRF
   at **the file's own bitrate**, so a repair never doubles as a shrink (settings in
   §1d).

**A rebuild beats a re-encode even when it is imperfect**, and that is not a
compromise: *a re-encode does not repair damaged frames*. It encodes whatever the
decoder managed to produce, errors included, for an hour and a generation of quality.
So a rebuild that takes a file from thousands of errors to a handful is strictly the
better outcome, and the residual is reported rather than used as grounds to spend that
hour. Rejecting any non-zero residual is what VTC did first, and on the real file it
threw away a good lossless repair in favour of an encode that could not have done
better.

**Verified end to end on a real damaged file** (`Caylian Curtis-brooken.mp4`, 1.67 GB,
11:38, damage at 8:39–10:00): scan 42 s including the full census, repair 70 s,
**10,954 decode errors → 21**, 18,493 of 20,927 frames kept, no re-encode.

**Terminal faults short-circuit the scan.** DRM and truncation explain everything
else, and a truncated file's index necessarily points at bytes that are not there —
reporting that as separate "index damage" would offer a repair for a file that cannot
be repaired.

A fault with no automatic remedy says so rather than burning an hour proving it.

### Why the index rebuild refuses some files

Two refusals, two quite different causes — worth keeping distinct:

- **HEVC / not H.264.** The damage *detection* (`chain_ok`) is container-level and
  would work for any length-prefixed codec. The **re-timing** is what is
  H.264-specific: recovered frames must be put back into display order, which means
  parsing the slice header for the picture order count, and HEVC's NAL header, SPS
  and slice syntax are a different language. It needs a second parser, not a flag.
- **Variable frame rate.** The rebuild writes a fresh `stts`, and a recovered frame's
  duration is not knowable from the elementary stream. At a constant rate every
  sample is one tick and the table is exact; at a variable one we would be inventing
  timings and calling it a repair.

Also refused: `pic_order_cnt_type 1`, unusual NAL length size, negative composition
offsets, a trailing segment that is not self-contained. Hard guard-rails on purpose —
a repair that half-works on a file the user still has is worse than a clear refusal.

**Verified:** on real index desync (a span overwritten by a differently-muxed encode
of the same title) — **364 decode errors → 0**, 470 of 546 frames recovered, input
untouched, and B-frames still in display order. That last one is the trap: routing
recovered video through raw Annex-B and `-c copy` sets `pts = dts`, flattening
`ctts`, so every B-frame displays in decode order. It decodes cleanly and plays
*worse* than the file you started with — a bug that passes any test which only asks
"does it decode".

**One fix to the vendored original:** it searched for the `avcC` record in the first
megabyte only. That works on a faststart file and fails on every other — and "index
at the back" is exactly the population needing repair, so the limit bit precisely the
wrong files. It now locates `moov` by walking the boxes and searches inside it.

### Cross-checked against the sibling tool

`everything_2_faststart_mp4.sh` had the same bug and has since been fixed the same
way, and the two implementations were compared afterwards. They agree on the atom
walk — same three box forms, same first-of-`moov`/`mdat` verdict — which is worth
something: two independent fixes converging on the same shape is better evidence
than either alone. Two differences were resolved in its favour and one against:

- **Adopted:** the nonsense-size guard compares against the *actual* header length
  (8 or 16) rather than a flat 8. In the 64-bit form a declared size of 12 would
  pass a `< 8` test and then walk backwards into the box we are standing on.
- **Adopted:** proper EBML unknown-size detection — all data bits set, at whatever
  width it was encoded. Checking only the 8-byte form misses the 1-byte `0xFF` that
  live and streamed muxers write, and the walk then covers 127 bytes and finds
  nothing.
- **Not adopted:** it treats "walked the file and found neither box" as *needs the
  pass*. VTC returns **unknown** instead. Remuxing a container we could not parse is
  the exact failure this whole exercise is about, and the safe default when we do
  not understand a file is to leave it alone.

### Files past saving

A truncated download and an unreadable file have no remedy here, so the scan marks
them `beyondRepair` and the UI offers them to the **existing** trash flow —
`Api.move_to_trash`, which is recoverable, and which already knows that a share
with no Trash (an SMB/NAS volume) has nowhere recoverable to put a file and must
ask before deleting outright. None of that was rewritten for Utilities.

**DRM is deliberately excluded**, and that is why this is its own property rather
than a check for "has no remedy". An encrypted file is perfectly intact: it plays
in whatever app it belongs to, and we simply cannot open it. Offering to bin it
because *we* had no luck would destroy something that works.

### Targeting

Both tools take **a single file** as readily as a folder. When one episode
misbehaves, being made to point at its folder and wait out a library scan is the
wrong shape of tool.

### The honest limits

- The decode census is the only check that reads the media rather than headers, so it
  is off by default and bounded when on. **A bounded read can only find damage inside
  the window it read** — a fault forty minutes into a file will not be seen by a
  twenty-second census.
- The index rebuild is H.264 + constant frame rate + MP4 only (above).
- Nothing here repairs a truncated download or an encrypted file, and both say so
  rather than offering a remedy that cannot work.

---

## 4b. IMPLEMENTED — what actually shipped, and what was verified

`vtc/utilities.py` (engine), `--faststart` / `--health` / `--fix` / `--deep` (CLI),
`Api.utility_scan` / `utility_fix` / `stop_utility` (GUI). Both tools are
**report-first**: they look at a whole library, and one that starts by rewriting
files is not one anyone can safely try.

**Faststart detection is a structural walk, and it was verified against the real
library**, because the failure mode is a false positive that rewrites a healthy
file on every run for ever:

- MP4 — walk the top-level boxes, first of `moov`/`mdat` wins. Cross-checked
  against libavformat's own parser on real episodes: agreed on every file. The
  synthetic 5 MB-`moov` case (the one the old byte-scan gets wrong) is pinned as a
  regression test — the walk says faststart, the byte-scan says it needs fixing.
- MKV — walk the Segment's children, first of `Cues`/`Cluster` wins. **A raw byte
  search for the Cues ID is NOT a valid check**: on a real 1.1 GB episode it hits
  at offset 93, which is inside the *SeekHead*, where that ID is stored as a
  pointer. The genuine `Cues` element was at byte 1,133,004,673 — after 1,044
  clusters. A scanner is fooled by the pointer; the structural walk is not.
- Anything unreadable returns **None** (unknown), never `False`. "I cannot tell"
  must not collapse into "needs fixing".

Measured on the real library: **319 of 3,717 files (8.6%)** have their index at the
back, almost all MKV WEB-DLs, which is normal for that source and exactly what
`-cues_to_front 1` addresses.

**The remux is lossless, and that was checked rather than assumed.** A real 1,133 MB
episode with 2 audio and 30 subtitle tracks: every stream byte-identical by
per-stream MD5 before and after, duration unchanged, no temp left behind. The
output is walked again before it replaces the source, so a pass that silently
fails to move the index is caught instead of shipped.

**Health checks, cheapest first**, with the honest limits stated:

| Fault | Detection | Remedy |
|---|---|---|
| DRM / encrypted | `pssh`/`sinf`/`senc`/`encv`/`enca` inside `moov`; terminal, stops the scan | **none** |
| truncated container | last top-level box ends past EOF; terminal, stops the scan | **none** — a half-downloaded file is gone, not broken |
| unreadable | probe fails (DRM and truncation are checked first, so "300 MB short" beats "unreadable") | none |
| sample index desynchronised from the media | `chain_ok` over every sample, headers only | the ladder: rebuild first |
| chapters past the real end | `-show_chapters` vs duration, 1s slack so rounding is not "damage" | remux |
| bitstream damage | decode census: off by default, 20 s or whole file when chosen; full count once anything is found | the ladder: remux first |

The faststart scan adds two more: index after the media (remedy: remux), and, for a
non-MP4 file, a codec that cannot go into MP4 (reported so the *To MP4* option is
refused up front).

The decode census is the only check that reads the media rather than the headers,
so it is **off by default** and bounded when on — and a bounded read can only find
damage inside the window it read, which is stated rather than hidden.

**The repair ladder runs past a remux only when the switch is on** (`--deep` with
`--fix` in the CLI; **Deep repair** in the GUI). With it on, the ladder runs to the
end without asking: rebuild, remux, then a re-encode at *the file's own bitrate*, so
a repair never doubles as a shrink. With it off, a fault that needs more than a remux
is reported as "needs a re-encode, which was not enabled". A fault with no automatic
remedy says so instead of burning an hour proving it.

---

## 5. Mapping the sibling tools onto VTC's Utilities

The build plan the Utilities were made from. Status as of 2026-10-27:

| Planned | Status |
|---|---|
| Atom-walk faststart detection, MKV Cues walk | Built (`is_faststart`, `vtc/utilities.py`) |
| Report-first scan across a library | Built (scan, then fix) |
| Chapters past duration | Built (`chapters_past_duration`) |
| `repair_mp4.py` index rebuild as a module | Built as `vtc/mp4index.py` |
| Run through `_run_ffmpeg` and `vtc/netmove.py` | Not done: own `_run` (`subprocess.run`, 3600 s timeout), temp beside the source |
| Reuse `resolve_container` / `_select_subs` | Not done: the remux maps streams itself |
| HEVC / VFR index repair | Not done: refused, as in `repair_mp4.py` |

### Tool 1 — Faststart remux
**Best basis: `everything_2_faststart_mp4.sh`.**
- Need-detection: port `is_faststart()` (§1a) — or, for rigour, an atom walk.
- Remux: `ffmpeg -i IN -map 0:v -map 0:a? -map 0:s? -c copy -movflags +faststart OUT`.
- Container-change variants and the codec-incompatibility fallbacks (§1e, §2)
  give VTC the "optionally changing container" half for free.
- **Planned** (status in the table above): wire it through `vtc/encode.py`'s existing `_run_ffmpeg`
  (abortable Popen, progress) and `vtc/netmove.py` (safe network move) instead
  of the bash temp/mv machinery; reuse VTC's subtitle/container logic
  (`resolve_container`, `_select_subs`) rather than the script's sidecar loop.

### Tool 2 — Health scan → remux → re-encode-at-existing-BPP fallback
A three-rung ladder, each rung from a different repo:

1. **Scan / detect** — census (`ffmpeg -v error -i F -f null -`) for scope; the
   diagnosis ladder (§1c) to separate truncation/DRM from index desync; per-
   sample `chain_ok` (from `repair_mp4.py`) to localise NAL/index damage;
   codec check (`needs_transcode_video`) for MP4-incompatibility; **new work**
   for chapters-past-duration (§1f).
2. **Remux to repair** — for faststart/moov and container faults, the §2 remux.
   For a desynchronised H.264 index, the full `repair_mp4.py` rebuild is the
   "remux/deeper-repair without re-encoding" path.
3. **Re-encode at existing BPP (fallback)** — when a remux can't fix it, the
   `fix_stash_video_errors.sh` / legacy-format command:
   `-c:v libx264 -crf 18 -maxrate <src>k -bufsize <2×>k -c:a copy|aac
   -movflags +faststart`, with `<src>` from `ffprobe format=bit_rate` (video-
   stream fallback, then an 8000k cap).

**Best basis per rung:** detection → `repair_mp4.py` + the guide's ladder;
lossless repair → `repair_mp4.py` (index) and `everything_2_faststart_mp4.sh`
(faststart/container); re-encode fallback → `fix_stash_video_errors.sh`.

**Gaps identified at planning** (status in the table above):
- **Scan-only vs scan-&-fix modes.** Only `repair_mp4.py --dry-run` has a true
  scan-only mode. VTC's health scan needs a report-first pass across a whole
  library (the bash tools are either fix-in-place or log-driven).
- **Chapters/markers past duration** — no reference implementation (§1f).
- **HEVC/VFR index repair** — `repair_mp4.py` refuses both; VTC inherits that
  limit unless it extends the parser.
- **Re-encode "at existing BPP" vs VTC tiers.** The existing tools cap at the
  *source's own bitrate* (capped-CRF), which is exactly "existing BPP." VTC
  should keep that semantics for repair (don't shrink to a tier while fixing) —
  it already has capped-CRF plumbing in `vtc/encode.py` / `docs/quality-model.md`,
  so the only new bit is feeding *source bitrate* as the cap instead of a tier
  target.

---

## 6. Reuse notes — languages, deps, licensing

| Repo | Language / deps | Drop-in for VTC (Python)? |
|---|---|---|
| `repair_mp4.py` | Python 3, **stdlib only** + ffmpeg/ffprobe | **Yes, nearly drop-in** — imported as `vtc/mp4index.py`. As shipped: `die()` raises an exception instead of exiting, and its `subprocess.run` calls carry `NO_WINDOW`/`TEXT_UTF8` from `vtc/winproc.py`; they do not go through `_run_ffmpeg`. |
| `everything_2_faststart_mp4.sh` | Bash + inline `python3` | **Adapt, don't port line-for-line.** The *logic* (faststart detection, remux command ladder, codec-incompatibility table, empty-output guard) transfers cleanly to `vtc/encode.py`; the bash orchestration (xargs `-P`, `/tmp` temp, `mv`, interactive prompts, `find` pruning) is replaced by VTC's pipeline/netmove. `is_faststart` becomes a small Python function. |
| `fix_stash_video_errors.sh` | Bash + inline `python3` | **Reuse the signatures, drop the shell.** The error-classification table (§4) and the capped-CRF re-encode command port directly; the Stash-log front-end is not wanted. |
| `partyviz/` | Python (OpenCV/MediaPipe) | **Not applicable** — unrelated to video-file repair. |

**Shared ffmpeg/ffprobe conventions already in VTC** (so new code should match):
- `vtc/ffprobe.py::probe()` runs one `ffprobe -v error -show_streams
  -show_format -of json` per file into a `MediaInfo` dataclass, never raising
  (errors land in `.ok`/`.error`). Health-scan detection should extend this
  rather than re-shell ffprobe ad hoc.
- `vtc/encode.py::_run_ffmpeg` runs ffmpeg via a registered abortable `Popen`
  (so a run can be cancelled), and VTC already emits `-movflags
  +faststart+use_metadata_tags` on MP4 output — the faststart flag is native to
  the codebase.
- All ffmpeg/ffprobe invocations go through `winproc.NO_WINDOW`/`TEXT_UTF8` on
  Windows.

**Licensing.** `everything_2_faststart_mp4/LICENSE` is **MIT, © 2026 Simon
Davis**, with a note that it invokes FFmpeg as an external process but does not
bundle it — so no GPL/LGPL entanglement from linking. `repair_mp4.py` and
`fix_stash_video_errors.sh` carry no in-file licence header on this machine;
they are the same author's work in the same `~/projects` tree, so reuse inside
VTC is unencumbered, but if VTC ships them it should add an explicit MIT header
to match. As long as ffmpeg stays an external binary (as it already is in VTC),
there is no copyleft obligation on VTC's own code.
