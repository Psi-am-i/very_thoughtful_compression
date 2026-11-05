# Test plan

Three parts, run at different times:

- **A — per build.** The changes in one build, once each: A00 for the 28 Oct – 2 Nov
  2026 builds (v1.6.0 – v1.7.7), A0 for the 27 Oct 2026 build (v1.5.0 and later
  commits), A1–A6 for the 7 Oct 2026 build.
- **B — every build.** A smoke test of the paths that lose files or hang if they break.
- **C — codec quality.** The open H.264 / H.265 / AV1 questions, in the order they
  depend on each other, each with its decision rule written before the test runs.

`pytest -q` (316 tests, including the jsdom UI harness) covers behaviour and runs
before every build. Nothing here repeats it: this plan is for what only the real app,
a real library or a viewer's eye can show.

Results that change a codec setting are also recorded in `docs/CODEC-DECISIONS.md`.

**Reference sources** for every calibration clip are kept, verified and read-only, in
`/Volumes/RAID/VTC-reference/originals/` (README and MANIFEST.tsv there). VTC never
scans a folder named `originals`, so they survive library runs; cut clips from them,
not from the library, whose copies get re-encoded.

Use a **test folder**, not the library, for anything marked *destructive*: copy 10–20
real files into e.g. `/Volumes/RAID/VTC-test-run/` so a mistake costs copies. The
originals in a "Replace" run are deleted or archived; that is the point of the run.

Mark each line `✅`, `❌` + what happened, or `–` (not run). A `❌` with no note cannot
be fixed.

---

## A00. The 28 Oct – 2 Nov 2026 builds (v1.6.0 `5aaede6` … v1.7.7)

### A00.1 Resume after quitting (v1.7.4)

| # | Do | Expect |
|---|---|---|
| A00.1.1 | Start a run, close the window while a file encodes, relaunch | "Continue previous run?" offered. ✅ 1 Nov (Simon, on a test clip) |
| A00.1.2 | Start a run, **Abort**, relaunch | No offer |
| A00.1.3 | Interrupt a run on the RAID; relaunch with the RAID unmounted | No offer, nothing lost; mount it, relaunch: offered |

### A00.2 Preview wipe lines up (v1.7.6)

| # | Do | Expect |
|---|---|---|
| A00.2.1 | Sample an **MKV** source; open the side-by-side wipe; pause and step 10 frames | Both halves change on the same frame every step |
| A00.2.2 | The same on an **MP4** source, then with H.264, and with Software | Same |
| A00.2.3 | Play the wipe for the whole clip | No half visibly behind the other |
| A00.2.4 | Any panel black, or refusing to play | ❌ with the source's name: the clips now carry their B-frame delay as negative CTS offsets with no edit list, which WKWebView has not been seen playing yet |

### A00.3 Background scan yields to the user (v1.7.7)

| # | Do | Expect |
|---|---|---|
| A00.3.1 | Pick `/Volumes/RAID/Stash/Files/A`, then at once open another folder dialog and click through a few folders | Each folder shows at normal speed (it took 30 s or more in v1.7.6) |
| A00.3.2 | Watch the previews | They appear within seconds, on a large file that shows the tiers apart; the log says `preview sample -> largest comparable file` |
| A00.3.3 | Walk the steps; Activity Monitor → Network | Received stays around a quarter of the link (~35 MB/s), not ~150 MB/s |
| A00.3.4 | Reach Start before the count finishes | "Evaluating your library…" counts up fast; Start enables only once measured; asking to start when ready works |
| A00.3.5 | Change an ignore rule mid-walkthrough | Rescans; previews move only if the chosen file changed |
| A00.3.6 | Pick a sample yourself, then change an ignore rule | Your sample stays |

### A00.4 Software landing and review copies (v1.6.0)

| # | Do | Expect |
|---|---|---|
| A00.4.1 | Software H.265 run on the test folder | A result smaller than the source but short of the saving bar is kept in an `encode review` folder beside its original, as `<name> - VTC review copy.<ext>`, with README.txt and cover.jpg; the original is untouched |
| A00.4.2 | The report | Keep new / Keep original per review file; each works; the folder goes once nothing in it is left to decide |
| A00.4.3 | A result larger than the source | Discarded, as before |

### A00.5 Audio step (v1.7.0 – v1.7.1)

| # | Do | Expect |
|---|---|---|
| A00.5.1 | A folder with DTS / TrueHD films, reach the AUDIO step | Table of the library's soundtracks by main codec, with what this run does to each |
| A00.5.2 | *Convert lossless*, finish, Confirm | Confirm names the audio change; Start works |
| A00.5.3 | Run one such file, delete-original destination | Picture as expected; lossless track converted; the original archived, not deleted |
| A00.5.4 | Stereo switch on, a file with no stereo track | AAC 2.0 "Stereo" added; a file that has one gets none |

### A00.6 Previews (v1.7.2 – v1.7.3)

| # | Do | Expect |
|---|---|---|
| A00.6.1 | Captions on every panel | Readable on light and dark frames |
| A00.6.2 | Drag the position slider to the start and the end | Samples come from there; no button clipped |
| A00.6.3 | Move the slider twice quickly | Every tier panel fills; none reports "no packets" |

## A0. The 27 Oct 2026 build (v1.5.0: `2d3be21` … `afcf070`)

### A0.1 Saving bar and result margin

The margin a finished shrink is allowed is the **Re-encode tolerance** setting
(Settings, default 10%): a file is kept if it is at least bar × (1 − tolerance)
smaller, so a 25% bar keeps a file 22.5% smaller (`RunConfig.keep_ratio`,
`vtc/config.py`).

| # | Do | Expect |
|---|---|---|
| A0.1.1 | Step 04 Saving, *Custom*, type 30 | Hint: skipped below 30% predicted; kept if it saves at least 27%, "the bar less the 10% Re-encode tolerance" |
| A0.1.2 | Settings → Re-encode tolerance 20, back to the box | Hint reads 24% and names 20% |
| A0.1.3 | Type 95 | Held to 90% (the box's upper bound) |
| A0.1.4 | Clear the box (or type 0), finish the walkthrough | Hint says "Empty means 25%"; the run uses 25% |
| A0.1.5 | First re-run of a folder last run on v1.4 or earlier, same settings | Files thrown away then at a 22.5–25% saving are encoded again and kept, although history listed them as done (`Ledger.trial_would_keep`). Every other file is left alone |
| A0.1.6 | Run it once more | Nothing re-encoded |

### A0.2 Previews

| # | Do | Expect |
|---|---|---|
| A0.2.1 | Pick a folder, no sample chosen | Previews start on the first file, then move to the **largest** file once the folder is probed. *From v1.7.7 they start on the largest file that shows the tiers apart: see A00.3.2* |
| A0.2.2 | Answer Codec = H.264, Encoder = Software | Preview samples are H.264 and software-encoded |
| A0.2.3 | In the preview panel, switch **Hardware / Software** | Samples regenerate with that encoder; the walkthrough answers no longer move them |
| A0.2.4 | **Start over** | The previews follow the walkthrough again |
| A0.2.5 | A sample file the run would leave alone at some tiers | Those panels are marked **above source** or **left alone**; when every tier is, a note says the previews cannot show a difference and names the two densities |
| A0.2.6 | **Compare all quality tiers** | Every tier shown; **Compare two side by side** inside it opens the wipe with Left/Right pickers and a way back |
| A0.2.7 | Pick a different folder | The previous folder's sample does not carry over |

### A0.3 Labels, step bar

| # | Do | Expect |
|---|---|---|
| A0.3.1 | Fresh install | Small uppercase labels bright, values under them quieter |
| A0.3.2 | Settings → Appearance → Labels → **Quiet**, then **Bright** | Each switches at once; the choice survives a relaunch |
| A0.3.3 | Answer every step; make the window narrowest, then full screen | Each tooth's answer line is whole at every width, no glyphs cut off at the bottom |

### A0.4 Utilities

| # | Do | Expect |
|---|---|---|
| A0.4.1 | Utilities → File health (and Faststart) | The tool's settings open; **no scan starts** |
| A0.4.2 | Read the intro | It says a fix replaces the file in place with no archive copy, and a container change removes the original |
| A0.4.3 | **Start scan** | Scan runs; every setting is locked with "Locked while scanning — stop the scan to change them" |
| A0.4.4 | *After the scan: I'll choose* | Results listed; nothing fixed until you select files and press the fix button |
| A0.4.5 | *After the scan: Fix every file* (Faststart) / *Repair every file* (File health) | Every fixable file selected; you still press the button to apply |
| A0.4.6 | After a scan, change the decode depth | Results marked out of date ("Changed — scan again to apply"); the button reads **Scan again**; no scan restarts by itself |

## A1–A6. The 7 Oct 2026 build (`2086b45` … `a2fcd61`)

### A1. Toolbar

| # | Do | Expect |
|---|---|---|
| A1.1 | Open the app, pick `/Volumes/RAID/Stash/Files/July 2025` | Source pill reads `…/Files/July 2025`; hovering shows the full path |
| A1.2 | Pick `…/Files/NEW` | Pill reads `…/Files/NEW` — distinguishable from A1.1 at a glance |
| A1.3 | Compare heights | Source pill and the Compression · Utilities · Folder Actions bar are the same height |
| A1.4 | Look under the mode bar | `ENCODERS Soft ffmpeg … · Hard VideoToolbox H.264 H.265` in small type, centred |
| A1.5 | Look at the wordmark | Vertically centred in the bar, nothing under it |
| A1.6 | Switch to Dark, then Light | All of the above holds in both |
| A1.7 | Make the window as small as it goes, then full screen | Nothing overlaps; the encoders line ellipsises rather than wrapping |

### A2. Walkthrough layout

| # | Do | Expect |
|---|---|---|
| A2.1 | Step 02 Quality | Whole description, all five tiers, the meters and **Confirm/Keep** visible; no scrollbar |
| A2.2 | Step 03 Frame size, *Leave alone* | Same: button visible, no scrollbar |
| A2.3 | Step 03, *Custom height* | Max-height box appears; the area above the button scrolls (thin scrollbar); **Confirm stays visible** |
| A2.4 | Step 06 Destination, *New folder* | Same as A2.3 |
| A2.5 | Every other step | Button never under the preview deck |

### A3. Ignore step

| # | Do | Expect |
|---|---|---|
| A3.1 | Answer steps 01–06 | Step 07 Ignore opens; its tooth fills on arrival; **Start lights without another click** |
| A3.2 | Look at the step | One orange button, **Change ignore settings**; no grey button; no Continue |
| A3.3 | Click it | Settings opens on *Ignore rules* |
| A3.4 | Change *Smaller than* (e.g. 500 → 200 MB), Done | The readout shows the new value straight away; the estimate re-measures |
| A3.5 | From the Start recap, click the Ignore row, then the button, then Done | You land back on the recap |

### A4. Processing history (destructive only to the history file — use the test folder)

| # | Do | Expect |
|---|---|---|
| A4.1 | Run the test folder to completion | — |
| A4.2 | Settings → Ignore rules | *N files remembered as done*, N = files, not lines |
| A4.3 | **View…** | List of files with tier · codec and a state. Lead says how many the next run would skip |
| A4.4 | Type part of a name in the filter | List narrows |
| A4.5 | Tick 2 files, **Forget selected**, click again to confirm | They vanish; count drops by 2 |
| A4.6 | Done, run again with the same settings | Those 2 are **checked** again, and left alone (already at tier, or "already encoded by this tool"). **Nothing is re-encoded** |
| A4.7 | Change tier (e.g. STELLAR → INSANE) and finish the walkthrough, open View… | Rows read **other settings**, not *skipped next run* |
| A4.8 | Open View… without finishing the walkthrough | Lead says to finish the walkthrough to see what would be skipped |
| A4.9 | During a run, Settings → View… | Read-only: lead says a run is in progress; Forget disabled with a tooltip |
| A4.10 | During a run, **Clear history** twice | Refused, and the reason appears beside it (not a dead button) |
| A4.11 | Escape on the history sheet | Back to Settings, same as Done |

### A5. Progress window (needs `jobs = 2`, Settings → Parallel jobs)

| # | Do | Expect |
|---|---|---|
| A5.1 | Start a run with at least 3 files to encode | No horizontal scrollbar, ever — including with a 100-character filename |
| A5.2 | Watch while two encode | **Each** processing row shows `processing · N% · fps · Mbps · ×speed`; both update; neither flickers to the other's numbers |
| A5.3 | — | The single line above the list is gone |
| A5.4 | A file finishes | Its row turns to done/left alone, numbers gone; the next file picks up its own |
| A5.5 | Scroll the list mid-run | It stays where you put it for ~10 s, then re-centres |
| A5.6 | Filename containing `&` or `<` | Shown correctly, not as `&amp;` |

### A6. The original report

| # | Do | Expect |
|---|---|---|
| A6.1 | On a big folder, stop after ~50 files ("Stop after the 2 files in flight"), relaunch, same folder, same settings | Queue = previous queue minus the files that finished. Write down both numbers |
| A6.2 | If it says 0 to process | Note the **full source path**, open View…, and send me both, with the time — the log (`~/Library/Logs/VeryThoughtfulCompression.log`) is then enough to trace it |

---

## B. Every build — smoke test

| # | Do | Expect |
|---|---|---|
| B1 | About → version | Matches `vtc/__init__.py`; Finder *Get Info* agrees |
| B2 | Test folder, H.265 hardware, *Replace · archive*, run | Every replaced file plays, same length; originals in `originals/`; report totals add up |
| B3 | Same, *Replace · delete* | Originals gone only for files that verified; a left-alone file is untouched |
| B4 | Same, *New folder* | Originals untouched; tree mirrored (or flat if chosen) |
| B5 | Re-run B2 unchanged | Nothing re-encoded (history + metadata stamp) |
| B6 | **Stop now** mid-encode | Encode killed within seconds; that file untouched; no `ffmpeg` left in Activity Monitor |
| B7 | Quit the app mid-run (⌘Q) | No `ffmpeg` left running; relaunch offers to resume |
| B8 | Pull the network cable / unmount the share mid-run | STUCK banner, not a freeze; Stop honoured; reconnect → BACK |
| B9 | Utilities → File health on the test folder, **Start scan** | Scans; a desynchronised file is never offered a remux |
| B10 | Retry-in-software after a hardware failure (if one occurs) | Retry runs only the failed files |
| B11 | Windows build (CI artifact) | Launches; one small encode completes |
| B12 | Destination fills mid-run (a small volume, or fill it while a file encodes) | Yellow banner names the volume, free space and the space the next file needs; the run pauses, nothing fails. Free space → "Space freed — continuing…" and the run resumes on its own. Stop now while paused leaves that file's original untouched. Passed 2026-10-26 (Beast 8TB) |

---

## C. Codec quality — the open questions

**Status today.** H.264 and H.265 software bands are measured. AV1 was misconfigured
three ways until 8 Sep (`tune=PSNR`, 8-bit, leaky VBR); all three are fixed and the AV1
band was re-fitted with variance boost on. What has **not** been measured since then is
how the three codecs compare **to each other**, which is what the efficiency factors in
`vtc/model.py` assert:

| factor | value | means | evidence today |
|---|---|---|---|
| `HEVC_FACTOR_HD` | 0.70 (was 0.60) | Software H.265 needs 70% of H.264's bits at 1080p | C2, 5 Nov 2026: lowest rung not worse on 3 of 4 clips, blind |
| `HW_HEVC_SCALE` | 0.80 / 0.60 | Hardware H.265 gets 0.80 of H.264's bits at 1080p (0.67 at 4K, 0.60 above) | Blind 30 s panels 13 Oct: 0.75 short of the rule, 0.90 passed; 0.80 chosen between them 14 Oct and not itself viewed blind (`45e6924`) |
| `AV1_FACTOR_HD` | 0.525 (was 0.45) | AV1 needs 75% of H.265's bits | Every panel predates the AV1 fixes; in them H.265 won on ~3% fewer bits |
| `*_4K`, `*_8K` | 0.50 / 0.38 … | gains grow with resolution | AV1's are H.265's × 0.75 at every size, so the model cannot express resolution dependence |

The factors set the **bitrate ceiling** every encode is held under, so a wrong factor
does not only change file size: too low and the tier's quality is capped by the
ceiling, not by the CRF band.

**How every comparison is run** (the method is in `docs/measuring-quality.md`; the
scripts are in `tools/calibration/`):

- Real footage only: the 8-clip 1080p set from `mkclips.py` (30 s, `-c copy`). Never
  `lavfi`.
- **Matched bitrate**, by bisection (`gp2.py`); it refuses a match worse than 5%.
- **Blind**: `grainmontage.py` builds a randomised 2-up at 1:1, key withheld until you
  have written down your ranking.
- SSIM/VMAF recorded but **not** the arbiter: both were shown mute where the eye was 4/4.
- The decision rule is written below **before** the test, and not edited after.

### C1. Bundled SVT-AV1 still converges — *automated, ~40 min, run first*

The AV1 band was fitted on SVT-AV1 v4.1.0; the app ships **v4.2.0**. If the band
shifted, every AV1 tier is wrong before any comparison starts.

- **Run:** `tools/calibration/c1_bundled.py WORKDIR` (2 Nov). Not `final.py`: it writes
  its own `-svtav1-params` without `enable-variance-boost`, which ships and roughly
  doubles AV1's rate at a given CRF, so it no longer measures the shipped encoder.
  `c1_bundled.py` builds every encode with `encode.build_video_args` and the
  installed app's ffmpeg, and cuts the 8 clips itself.
- **Rule:** 40/40 inside the 1.10 gate → band stands. Any breach → re-fit
  (`grid.py` + `analyze.py`, ~25 min) before C3.
- **Result, 2 Nov 2026 (SVT-AV1 v4.2.0, the app's ffmpeg, shipped args): 50/50 inside
  the gate on 10 clips; the band stands.** Output ÷ target 0.452–0.941 (highest Twin
  Peaks at INSANE); every encode undershoots. Set changes from the 8 the band was
  fitted on: Twin Peaks S01E01 (Blu-ray, 1440×1080, grainy) replaces Red Dwarf, whose
  every episode was re-encoded by VTC on 30 Oct with the originals deleted; Westworld
  S04E06 replaces Obi-Wan (deleted); Black Mirror S07E03 (25 fps, partly black and
  white) and Curb S09E01 (7.4 Mbps) added. X-Men '97 and Curb S09E01 are VTC's remuxes
  to MP4 (stream copy: same video). Data:
  `~/vtc-calibration/C1-20261102/c1.json`, clips kept in `…/clips/`.

### C2. H.264 vs H.265 at 1080p — the anchor — *blind, ~1 h of viewing*

Every AV1 factor is expressed against H.264, so this hop is measured first. If it is
wrong, measuring AV1 against it calibrates against an error.

- **Question:** what fraction of H.264's bitrate does H.265 need to look the same, at
  EXCELLENT?
- **Run:** per clip, H.264 at the EXCELLENT target; H.265 at 0.50×, 0.60×, 0.70×,
  0.80× of that bitrate (a staircase). 2-up blind against H.264 for each rung. At least
  **4 clips** with different content (grain, dark, animation, motion).
- **Rule:** the factor is the lowest rung judged *not worse* than H.264 on at least 3
  of 4 clips. If that is 0.60 the model stands; otherwise `HEVC_FACTOR_HD` moves to it.
- **Also answers:** whether the Downfall result was one clip or a pattern.
- **Built 2 Nov 2026** by `tools/calibration/c2_panels.py` (17 panels: 16 rungs and one
  duplicate control, in `~/vtc-calibration/C2-20261102/panels/`). Clips chosen by where
  the shipped H.264 EXCELLENT encode lands against the source: Black Mirror 0.79 (dark,
  black and white), The Rehearsal 0.83 (bright documentary), X-Men '97 0.87
  (animation), Twin Peaks 0.93 (grain). The other six land at 0.95–1.01 of their source,
  re-describing their own compression. **No high-motion clip qualified** (Westworld lands
  at 0.98); a dense (≥ ~9 Mbps 1080p) high-motion original would be needed to cover it.
  H.265 rungs are plain-CRF bisections of the shipped libx265 args, accepted within 5%.
- **Result, scored by Simon 5 Nov 2026: 0.70. `HEVC_FACTOR_HD` 0.60 → 0.70.** Not worse
  than H.264 (H.265 rung, per clip; ✓ not worse, ✗ worse):

  | clip | 0.50 | 0.60 | 0.70 | 0.80 |
  |---|---|---|---|---|
  | X-Men '97 | ✓ | ✓ | ✓ | ✓ |
  | The Rehearsal | ✓ | ✗ | ✓ | ✓ |
  | Twin Peaks | ✗ | ✗ | ✓ | ✗ |
  | Black Mirror | ✗ | ✗ | ✗ | ✓ |

  Lowest rung not worse on 3 of 4: 0.70 (0.80 also 3 of 4). H.265 was judged better than
  H.264 on none of the 16 panels; the duplicate control was scored the same. Three marks
  were written "R or same" / "R same" (Rehearsal 0.70 and 0.50, Black Mirror 0.80); Simon
  defined them afterwards as "the same, perhaps leaning, cannot say", and they are counted
  S. Read as R instead, no rung passes. Twin Peaks (✓ at 0.70, ✗ at 0.80) and Rehearsal
  (✓ at 0.50, ✗ at 0.60) are not monotonic: one viewing per cell, so single cells are
  noisy. Hardware H.265 factors held at 0.80 / 0.667 / 0.60 pending Simon's decision; AV1 HD
  moved to 0.525, 25% below H.265, until C3 (Simon, 5 Nov); 4K/8K unchanged (C4).

### C3. AV1 vs H.265 at 1080p, shipping band — *blind, ~1 h*

Never done at AV1's current configuration. Depends on C1 (band valid) and C2 (anchor).

- **Run:** H.265 at its C2-corrected target; AV1 staircase at 0.60×, 0.75×, 0.90×,
  1.00× of **H.265's** bitrate. Same 4 clips, same blind 2-up.
- **Rule:** AV1's factor = H.265 factor × the lowest rung judged *not worse* on 3 of 4.
  If AV1 needs ≥ 1.00× H.265's bits, record that AV1 has no size advantage at 1080p
  at this preset, and change the codec-step copy that says otherwise.

### C4. The same two questions at 4K — *blind, blocked on source material*

**Also covers hardware at 4K (added 14 Oct).** The hardware H.265 factors above 1080p
(0.67 at 4K, 0.60 at 8K) are the 1080p ratio carried over, not measured. Run
`tools/calibration/hw_vs_sw.py` on 4K clips and the `panel_hw.py` rounds as at 1080p.
Simon is finding SDR 4K source material.

The factors claim the gain grows with resolution; at 4K that has never been tested
blind. **Blocker:** no SDR 8-bit 4K source exists outside `/Volumes/RAID/Stash` (the
iPhone clips are Dolby Vision HLG). Either use Stash material for the panel or source
a 4K SDR Blu-ray rip.

- **Run:** C2 and C3 at 2160p, 3 clips minimum.
- **Rule:** as C2/C3. If the 4K ratio is within 0.05 of the 1080p one, collapse the
  factors to one per codec; if it differs, the AV1 factors get their own resolution
  curve instead of being H.265's × 0.75.

### C5. Hardware H.265 against software — *done, 13–14 Oct 2026*

Hardware H.265 has its own factor: `HW_HEVC_SCALE = 0.80 / HEVC_FACTOR_HD`
(`vtc/model.py`, shipped in `45e6924`), so a hardware run gets 0.80 of H.264's bits at
1080p against software's 0.60. The basis is the blind panels recorded in
`docs/encoder-settings-research.md`. The 4K and 8K hardware factors are open under C4.

### C6. x265 `--tune grain` — *blind + re-fit, ~1.5 h*

Audited, never tested. It doubles psy-rd, turns SAO off, disables AQ and cu-tree, and
uses markedly more bits at the same CRF — so it cannot be switched on without a
re-fitted band (the AV1 variance-boost trap).

- **Run:** on the 2 grainiest clips, tune grain vs current at matched bitrate, blind.
- **Rule (pre-registered 8 Sep):** ship it only if it wins blind on **2+ clips** *and*
  the re-fitted band clears the 1.10 gate on all 8. Otherwise record it as tested and
  declined.
- **Panels built 3 Nov 2026, awaiting viewing:** `~/vtc-calibration/C6-20261103`
  (VIEWING.txt, SCORESHEET.txt, C6-01..03, one a duplicate control; key in a separate
  folder). Builder `tools/calibration/c6_panels.py`; reveal with `--reveal`.
  - Clips: Twin Peaks and Shadows. Measured on the 10 C1 clips (30 s, bundled ffmpeg):
    luma PSNR against a spatial-only / temporal-only hqdn3d copy, and mean YDIF. The
    temporal figure tracks motion (Rehearsal 47.32 dB at YDIF 5.49, Curb S09 47.21 at
    5.11); Twin Peaks (47.79 at 2.29) and Shadows (47.77 at 2.92) lose the most to it for
    their motion. Grain visible in both on a 1:1 crop.
  - Reference: the shipped H.265 EXCELLENT encode as it lands, CRF 19. Twin Peaks 3,782k
    against a 3,778k target (cap-bound; uncapped at CRF 19 it lands at 4,788k); Shadows
    3,380k against 4,347k (CRF-bound). Challenger: `-tune grain`, cap removed, bisected:
    CRF 23.0 on both, 3,883k (+2.7%) and 3,399k (+0.6%). `-tune grain` confirmed in the
    x265 4.0 banner: psy-rd 4.00, SAO, rskip, AQ and cu-tree off.
  - For the re-fit: tune grain's bitrate falls ~20% per CRF step at 23–24 on both clips
    (Twin Peaks 3,883k → 3,052k), against ~13% per step for the shipped x265 settings (5.21
    CRF per doubling). The band's CRF spacing would not carry over.
  - "All 8" in the rule now means the 10-clip C1 set.
  - Verified: each half of every panel is pixel-identical (PSNR inf, divider columns
    excluded) to the encode the key names, and not to the other.

### C7. `psy-rdoq` at preset medium — *decision first, then blind*

RDOQ is off at `medium` (SHRINK) and on at `slow` (TRANSCODE), so the common path has
no psychovisual RDOQ stage and nobody chose that. Enabling it costs encode time.

- **Decide first:** is a speed cost acceptable on software H.265 at all? If no, stop.
- **Run:** `rdoq-level=2` vs current at matched bitrate, 4 clips, blind; time both.
- **Rule:** ship if it wins on 3 of 4 and costs ≤ 15% speed.
- **Speed cost accepted in principle (Simon, 5 Nov 2026).** Panels built 5 Nov:
  `~/vtc-calibration/C7-20261105` (C7-01..05, one a duplicate control). Builder
  `tools/calibration/c7_panels.py` (`--reveal`, `--retime`). Challenger: shipped medium
  args + `-x265-params rdoq-level=2:psy-rdoq=1.0` (what preset slow sets; banner: "rdoq=2
  psy-rdoq=1.00"). Reference: shipped H.265 EXCELLENT at the 0.70 factor, CRF 19: Black
  Mirror 2,272k (0.38 of target), Rehearsal 4,254k (0.72), X-Men '97 3,554k (0.60), Twin
  Peaks 4,292k (0.97, cap-bound). Matched at CRF 19.5–20.0, within 2.5%.
  - **Result: tested and declined on speed, 5 Nov 2026; the panels need no viewing.**
    Encode time with RDOQ against without (shipped args, same CRF and cap), re-timed
    alternating the two, best of 3, started at load average 5.7 (10–16 during, mostly
    the encodes' own 10 x265 threads): Black Mirror +40.7%, Rehearsal +27.6%, X-Men '97
    +26.4%, Twin Peaks +21.8%; **+29.3% over the four** against the rule's 15%. The first
    timing (load 36, unalternated) gave +31%. Panels kept in case the speed limit changes.

### C8. AV1's 1.3 s quality pulse — *blind viewing of motion*

SVT-AV1's mini-GOP is 32 frames (x265's is 8), a real ~1.3 s quality cycle. The packet
index cannot settle whether it is visible; at a 4 s window AV1 was steadier on 5 of 8.

- **Run:** full-motion playback (not stills) of AV1 vs H.265 at matched bitrate on
  the 2 highest-motion clips, played at normal speed.
- **Panels built 3 Nov 2026, awaiting viewing:** `~/vtc-calibration/C8-20261103`
  (VIEWING.txt, SCORESHEET.txt, C8-01..03, one the same AV1 file on both sides; key in a
  separate folder). Builder `tools/calibration/c8_panels.py`; reveal with `--reveal`.
  The viewer marks which side pulses (L / R / both / neither), not which is better.
  - Clips: Rehearsal (YDIF 5.49) and Curb S09E01 (5.11), the highest mean YDIF of the 10
    C1 clips (next Westworld 3.98). YDIF counts cuts and noise as well as movement; both
    are handheld television, and the set has no dense high-motion clip.
  - H.265: the shipped EXCELLENT encode as it lands: Rehearsal 4,132k (0.82 of target),
    Curb S09 5,068k (1.006, cap-bound). AV1: shipped EXCELLENT arguments, cap removed
    (`-maxrate`, `mbr-overshoot-pct`), CRF bisected: Rehearsal CRF 25 → 4,016k (−2.8%),
    Curb S09 CRF 28 → 5,242k (+3.4%). Mini-GOP 32 confirmed in the SVT-AV1 v4.2.0 banner.
  - AV1 here runs above its shipped bitrate (its target is 0.75 of H.265's) with its
    ceiling off, so a pulse not seen here is the safe direction; one seen here may be
    stronger in shipping. The AV1 encode is 10-bit; the panel shows it converted to 8-bit
    by the montage.
  - Verified: each half of every panel is pixel-identical (PSNR inf after that
    conversion, divider columns excluded) to the encode the key names, and not to the other.
- **Rule:** if a pulse is seen on both clips, test `--hierarchical-levels 4` (16-frame
  mini-GOP) at matched bitrate before C3's factor is adopted.

### C9. 720p row — *automated, ~1 h*

The tier × codec × resolution table is thin at 720p. Run on 720p clips for all three
codecs; rule as C1.

- **Run:** `VTC_SET=720 VTC_CODECS=av1,h265,h264 tools/calibration/c1_bundled.py WORKDIR`
  on `mkclips.SRC_720` (chosen 2 Nov: The Wire for grain, Clone Wars for animation,
  Planet Earth II for detail at 25 fps, Clarkson's Farm at 50 fps, Halt and Catch Fire
  for dark interiors).
- **Result, 2 Nov 2026 (bundled ffmpeg, shipped software args): 75/75 inside the 1.10
  gate.** Output ÷ target, lowest–highest per codec across 5 clips × 5 tiers: H.264
  0.550–0.978 (highest The Wire at GOOD), H.265 0.428–0.921, AV1 0.593–0.921. Every
  encode undershoots; nothing indicates a re-fit at 720p. Data:
  `~/vtc-calibration/C9-20261102/c9.json`.

### Order and effort

| order | test | needs your eyes | blocks |
|---|---|---|---|
| 1 | C1 bundled AV1 convergence | no | C3, C8 · **done 2 Nov: 50/50** |
| 2 | C9 720p convergence | no | — · **done 2 Nov: 75/75** |
| 3 | C2 H.264 vs H.265 1080p | **yes, ~1 h** | C3, C4 · **done 5 Nov: 0.70** |
| 4 | C3 AV1 vs H.265 1080p | yes, ~1 h | factor change |
| 5 | C8 AV1 pulse | yes, ~15 min | C3 adoption · **panels built 3 Nov** |
| 6 | C6 tune grain | yes, ~10 min + re-fit if it wins | — · **panels built 3 Nov** |
| 7 | C7 psy-rdoq | none | — · **declined 5 Nov: +29% encode time** |
| 8 | C4 4K (incl. hardware 4K factors) | yes, source needed | — |
| — | C5 hardware vs software H.265 | done (0.80, `45e6924`) | — |

C1 and C9 can run unattended; the panels for C2 onward can be built in advance and
watched in one sitting.
