# Test plan

Three parts, run at different times:

- **A — this build.** The changes in the 7 Oct 2026 build, once each.
- **B — every build.** A smoke test of the paths that lose files or hang if they break.
- **C — codec quality.** The open H.264 / H.265 / AV1 questions, in the order they
  depend on each other, each with its decision rule written before the test runs.

`pytest -q` (282 tests, including the jsdom UI harness) covers behaviour and runs
before every build. Nothing here repeats it: this plan is for what only the real app,
a real library or a viewer's eye can show.

Use a **test folder**, not the library, for anything marked *destructive*: copy 10–20
real files into e.g. `/Volumes/RAID/VTC-test-run/` so a mistake costs copies. The
originals in a "Replace" run are deleted or archived; that is the point of the run.

Mark each line `✅`, `❌` + what happened, or `–` (not run). A `❌` with no note cannot
be fixed.

---

## A. This build (7 Oct 2026: `2086b45` … `a2fcd61`)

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
| A3.3 | Click it | Settings opens on *Ignore files* |
| A3.4 | Change *Smaller than* (e.g. 500 → 200 MB), Done | The readout shows the new value straight away; the estimate re-measures |
| A3.5 | From the Start recap, click the Ignore row, then the button, then Done | You land back on the recap |

### A4. Processing history (destructive only to the history file — use the test folder)

| # | Do | Expect |
|---|---|---|
| A4.1 | Run the test folder to completion | — |
| A4.2 | Settings → Ignore files | *N files remembered as done*, N = files, not lines |
| A4.3 | **View…** | List of files with tier · codec and a state. Lead says how many the next run would skip |
| A4.4 | Type part of a name in the filter | List narrows |
| A4.5 | Tick 2 files, **Forget selected**, click again to confirm | They vanish; count drops by 2 |
| A4.6 | Done, run again with the same settings | Those 2 are **checked** again, and left alone (already at tier, or "already encoded by this tool"). **Nothing is re-encoded** |
| A4.7 | Change tier (e.g. STELLAR → INSANE) and finish the walkthrough, open View… | Rows read **other settings**, not *skipped next run* |
| A4.8 | Open View… without finishing the walkthrough | Lead says to finish the walkthrough to see what would be skipped |
| A4.9 | During a run, Settings → View… | Read-only: lead says a run is in progress; Forget disabled with a tooltip |
| A4.10 | During a run, **Clear history** twice | Refused, and the reason appears beside it (not a dead button) |
| A4.11 | Escape on the history sheet | Back to Settings, same as Done |

### A5. Progress window (needs `jobs = 2`, Settings → Performance)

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
| B9 | Utilities → File health on the test folder | Scans; a desynchronised file is never offered a remux |
| B10 | Retry-in-software after a hardware failure (if one occurs) | Retry runs only the failed files |
| B11 | Windows build (CI artifact) | Launches; one small encode completes |

---

## C. Codec quality — the open questions

**Status today.** H.264 and H.265 software bands are measured. AV1 was misconfigured
three ways until 8 Sep (`tune=PSNR`, 8-bit, leaky VBR); all three are fixed and the AV1
band was re-fitted with variance boost on. What has **not** been measured since then is
how the three codecs compare **to each other**, which is what the efficiency factors in
`vtc/model.py` assert:

| factor | value | means | evidence today |
|---|---|---|---|
| `HEVC_FACTOR_HD` | 0.60 | H.265 needs 60% of H.264's bits at 1080p | Downfall at EXCELLENT: H.265 at exactly 0.60× was ranked **below** H.264 by eye. One clip. |
| `AV1_FACTOR_HD` | 0.45 | AV1 needs 75% of H.265's bits | Every panel predates the AV1 fixes; in them H.265 won on ~3% fewer bits |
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

- **Run:** `final.py` with the bundled `ffmpeg` on the 8 clips × 5 tiers.
- **Rule:** 40/40 inside the 1.10 gate → band stands. Any breach → re-fit
  (`grid.py` + `analyze.py`, ~25 min) before C3.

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

### C5. Hardware H.265 against software at the same target — *metric + blind, ~45 min*

You run **hardware** H.265. Its factor is the same 0.60 as software's, but VideoToolbox
is bitrate-driven, not CRF-driven, so the ceiling *is* its quality.

- **Run:** 4 clips at EXCELLENT, VideoToolbox H.265 vs libx265 at the **same output
  bitrate**. Control first: run VideoToolbox twice; it is nondeterministic (noise floor
  0.156 dB XPSNR) — judge nothing smaller.
- **Rule:** if hardware is judged worse on 3 of 4, it needs its own factor (higher
  than software's) so a hardware run reaches the tier it promises.

### C6. x265 `--tune grain` — *blind + re-fit, ~1.5 h*

Audited, never tested. It doubles psy-rd, turns SAO off, disables AQ and cu-tree, and
uses markedly more bits at the same CRF — so it cannot be switched on without a
re-fitted band (the AV1 variance-boost trap).

- **Run:** on the 2 grainiest clips, tune grain vs current at matched bitrate, blind.
- **Rule (pre-registered 8 Sep):** ship it only if it wins blind on **2+ clips** *and*
  the re-fitted band clears the 1.10 gate on all 8. Otherwise record it as tested and
  declined.

### C7. `psy-rdoq` at preset medium — *decision first, then blind*

RDOQ is off at `medium` (SHRINK) and on at `slow` (TRANSCODE), so the common path has
no psychovisual RDOQ stage and nobody chose that. Enabling it costs encode time.

- **Decide first:** is a speed cost acceptable on software H.265 at all? If no, stop.
- **Run:** `rdoq-level=2` vs current at matched bitrate, 4 clips, blind; time both.
- **Rule:** ship if it wins on 3 of 4 and costs ≤ 15% speed.

### C8. AV1's 1.3 s quality pulse — *blind viewing of motion*

SVT-AV1's mini-GOP is 32 frames (x265's is 8), a real ~1.3 s quality cycle. The packet
index cannot settle whether it is visible; at a 4 s window AV1 was steadier on 5 of 8.

- **Run:** full-motion playback (not stills) of AV1 vs H.265 at matched bitrate on
  the 2 highest-motion clips, played at normal speed.
- **Rule:** if a pulse is seen on both clips, test `--hierarchical-levels 4` (16-frame
  mini-GOP) at matched bitrate before C3's factor is adopted.

### C9. 720p row — *automated, ~20 min*

The tier × codec × resolution table is thin at 720p. Run `final.py` on 720p clips for
all three codecs; rule as C1.

### Order and effort

| order | test | needs your eyes | blocks |
|---|---|---|---|
| 1 | C1 bundled AV1 convergence | no | C3, C8 |
| 2 | C9 720p convergence | no | — |
| 3 | C2 H.264 vs H.265 1080p | **yes, ~1 h** | C3, C4 |
| 4 | C5 hardware vs software H.265 | yes, ~45 min | — |
| 5 | C3 AV1 vs H.265 1080p | yes, ~1 h | factor change |
| 6 | C8 AV1 pulse | yes, ~20 min | C3 adoption |
| 7 | C6 tune grain | yes, ~1.5 h | — |
| 8 | C7 psy-rdoq | decision, then ~45 min | — |
| 9 | C4 4K | yes, source needed | — |

C1 and C9 can run unattended; the panels for C2 onward can be built in advance and
watched in one sitting.
