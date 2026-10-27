# Very Thoughtful Compression — status

**Last updated:** 2026-10-28 (Scout)
**Branch:** `ui-refinements`. Not pushed to GitHub; synced with `hub`.
**Installed app:** `/Applications/Very Thoughtful Compression.app`, v1.5.0, built 2026-10-27 from `2d3be21`. **Not yet built:** everything from `a4dd10b` to `29a9287` (27 Oct UI round + docs). Build when the app is idle.

This file is the single to-do list. The detailed test steps stay in `docs/TEST-PLAN.md`, accepted-but-unbuilt ideas in `docs/FUTURE-VERSIONS.md`, and the tip-jar plan in `docs/PAYMENTS-TODO.md`. Items here point to those rather than repeat them.

---

## Next tasks

0. **Utilities report fix (28 Oct): check in the real app after the next build.** Re-run Faststart on Beast Movies, tick a few, Fix selected: unticked flagged files should read "left alone · not selected", the saved report should start "Tool: Faststart · container …" and count "Fixed / left alone / needs a look". The 755 not-selected files are still there to fix. Splash MKV → MP4 now converts (SRT becomes mov_text; checked on a 30 s cut). **Your call:** MKVs with ASS/SSA or picture subtitles are refused for To MP4 (styling or tracks would be lost and Utilities keeps no archive copy); say if ASS should convert anyway. The refusal shows at fix time only: `scan_faststart` sets `blocks_mp4` but the webapp scan worker never passes it to the page (pre-existing gap), so the row is not marked before Fix selected.
1. **Real-app check of the progress window** on a folder with remuxes and jobs = 2: counter counts remuxes, finished rows turn to done, percentages climb instead of sitting at 0%.
2. **Progress window, still open:**
   - ETA prices a remux at a flat 10 s (`REMUX_S` in `webapp.py`); over the network one takes about 7 min. Price it by bytes from a measured rate.
3. **Confirm screen: show destination free space** against the largest output, so a full disk is visible before Start (the run-time banner is the fallback).
4. **Hardware preview warm-up: your call again.** You said yes on the 13 Oct finding (5 s hardware preview VMAF 64 vs 89 for the same cut from a 30 s encode). Re-measured 2026-10-25 with the shipping arguments, the lead-in made no difference: cut at 6 s, 63.2 alone vs 63.2 with 6 s of lead-in; cut at 18 s, 89.9 vs 90.3; cut at 20 s, 90.4 vs 90.8. A full 30 s encode also scores about 60 over its first 12 s. The 13 Oct files reproduce their own numbers, but their "long" clip does not match a long encode made today (VMAF 65 between them). One test separates warm-up from hard content: encode the clip twice back to back as one file and score the second pass's first 12 s. About 2 min, VideoToolbox, run when the app is idle. Not built until that answers.

6. **Look at the 27 Oct UI round in the real app** (built from the commits below): previews follow the run's codec and encoder, start on the largest file, mark "above source / left alone" tiers; side panel Sample / Encode groups; all-tiers view with the side-by-side wipe inside it; bright labels (Settings → Appearance → Labels to compare); Utilities Start scan. Mock-checked in headless Chromium only; real preview videos not yet seen.
7. **Grain (x264/x265 `tune grain`): not built.** Gated on TEST-PLAN C6: it changes psy-rd, SAO, AQ and cu-tree and needs a re-fitted CRF band before the tiers mean the same thing. Software only; VideoToolbox has no equivalent. Per-file selection idea (toggle while flicking through previews) recorded here until C6 answers.
8. **Preview sample (Simon, 27 Oct): pick from the selected folder, not exhaustively.** An Excellent/Insane-worthy file is usually above 7–14 GB. Plan: during the probe pass, as soon as a file ≥ 7 GB that `decide()` would re-encode (SHRINK/TRANSCODE, not modern) has been measured, move the previews to it once; at the end of the pass, fall back to the largest re-encodable file, then the largest overall. Code: `Api._preview_largest` in `vtc/webapp.py` (currently waits for the full pass and takes the largest file of any codec).
9. **CLI interactive menus must match the app (Simon, 27 Oct):** codec menu gains AV1; saving menu becomes 15 / 25 / 40 / Custom (1–90%). `vtc/cli.py` ~lines 193 and 227.
10. **Replace the unbacked "saves 35–50%" (25% saving option text, `vtc_app_v3.html` ~3819, and copy-deck) with the measured software-H.265 saving (Simon, 27 Oct).** The measurement exists: `/Volumes/Scout-3MacBackup/VTC-TESTING/VTC-tests-1080/results.csv` and `VTC-tests-4k/results.csv` (6 Sept, after the per-tier CRF bands `905d1d4`; libx265 arguments unchanged since). Video-stream saving vs source, libx265, 60 s clips of H.264 sources:

    | source | frame | source video | OK | GOOD | EXCELLENT | STELLAR | INSANE |
    |---|---|---|---|---|---|---|---|
    | Downfall | 1920×1080 | 11.1 Mbps | 87% | 67% | 54% | 44% | 33% |
    | Empire of the Sun | 1920×1080 | 7.7 Mbps | 84% | 62% | 43% | 30% | 10% |
    | Project Hail Mary | 1920×1080 | 8.3 Mbps | 89% | 77% | 61% | 50% | 26% |
    | Soft Skin | 3840×2160 | 79.5 Mbps | 85% | 81% | 75% | 71% | 68% |
    | Time Lapse | 3840×2160 | 60.3 Mbps | 80% | 73% | 65% | 59% | 57% |

    At 1080p the saving depends on the tier: 43–61% at EXCELLENT, 30–50% at STELLAR, 10–33% at INSANE. `VTC-tests/results.csv` (pre-band, tiers inert) also shows a lean source saving far less: Alien, 1.9 Mbps, 24%. The hardware H.265 rows in these files predate the 0.80 factor (`45e6924`) and no longer describe the shipping encoder. Next: Simon picks the wording, e.g. per tier, or "30–60% at Excellent/Stellar on a typical 1080p Blu-ray rip".


5. **Check the 14 previously wasted encodes on the next Beast run.** Under the 10% result margin (`2d3be21`) their 23.8–24.8% savings are kept, and `Ledger.trial_would_keep` reopens them although the ledger says done. Expect 13 Superstore + Fantasmas S01E05 to be re-encoded and kept. `HW_LANDING` stays 0.97; its `model.py` comment still cites the 5-clip 11 Oct basis, while 146 real encodes landed 0.924–1.002 (median 1.000).

## Test plan (`docs/TEST-PLAN.md`)

- **A — the 7 Oct build:** A1 toolbar, A2 walkthrough layout, A3 ignore step, A4 processing history, A5 progress window, A6 the original report. No results recorded yet.
- **B — every build:** B1–B11 smoke test (versions, replace/archive/delete/new folder, re-run converges, Stop now, quit mid-run, network drop, File health, retry in software, Windows CI build). Add **B12: destination full mid-run → banner, wait, resume** (passed 2026-10-26 on this build).
- **C — codec quality, in order:** C1 bundled AV1 convergence → C9 720p → C2 H.264 vs H.265 1080p (blind) → C5 hardware vs software H.265 → C3 AV1 vs H.265 1080p → C8 AV1 pulse → C6 x265 tune grain → C7 psy-rdoq → C4 4K (blocked on 4K source material).
- Hardware H.265 factor is 0.80 at HD (`45e6924`); the 4K/8K hardware factors are carried over and unmeasured.

## Accepted, not built (`docs/FUTURE-VERSIONS.md`)

- Per-file temporal novelty, to price the `fps` term per file (accepted 2026-09-12).

## Other

- **Tip jar** (`docs/PAYMENTS-TODO.md`): Yoco payment link in About and on a landing page. Not started.
- **Known limit:** the frame-size cap cannot reach modern sources (H.265/AV1/VP9 are not transcoded by policy), so a 4K HEVC file stays 4K.

## Recently done

| Date | What | Commit |
|---|---|---|
| 2026-10-28 | Utilities report says why a flagged file was not fixed (not selected / not reached); saved report names the tool; MKV → MP4 converts SRT to mov_text, refuses ASS/picture subs up front; ffmpeg's cause shown, not its last line; fix pass logged | `8efc283` |
| 2026-10-27 | UI round: step bar not clipped (`a4dd10b`); previews follow run + largest sample + left-alone badges + panel regrouped + wipe inside all-tiers (`9871a13`); bright labels (`a9b991b`); Utilities start/lock (`afcf070`); in-app text matches engine (`841fe5c`); docs audit fixes | several |
| 2026-10-27 | Finished shrink kept within the 10% margin of the saving bar (25% keeps 22.5%); files discarded under the old rule reopen; Custom saving bar 1–90%; non-default bar in the ledger signature | `2d3be21` |
| 2026-10-25 | Copy onto the destination shows on the file's row ("copying to Beast 8TB · 40%") | `1ee5c69` |
| 2026-10-25 | Progress window: remuxes counted as work (a remux-only folder showed "0 / … files"); a finished uncounted file leaves the strip (two workers looked like four); a stats-only frame no longer resets a row to 0% | `94b201b` |
| 2026-10-25 | A full disk pauses the run with a banner (volume, free, needed) and resumes when space is freed; ENOSPC at placement keeps the encode and retries. Confirmed in the real app by Simon 2026-10-26: log shows Beast 8TB full 19:03 → room 03:43, and full 10:42 → room 10:43 | `2c836ea` |
| 2026-10-14 | No more encoding files only to throw them away: hardware whole-file saving gate + trial memory | `3d4b087` |
| 2026-10-14 | Hardware H.265 factor 0.80 | `45e6924` |
