# Very Thoughtful Compression — status

**Last updated:** 2026-10-28 (Scout)
**Branch:** `ui-refinements`. Not pushed to GitHub; synced with `hub`.
**Installed app:** `/Applications/Very Thoughtful Compression.app`, v1.5.0 (version not bumped), built and installed 2026-10-28 from `510b105`. Every item below marked "built 28 Oct" is in it, plus the preview fixes (`339979d`).

This file is the single to-do list. The detailed test steps stay in `docs/TEST-PLAN.md`, accepted-but-unbuilt ideas in `docs/FUTURE-VERSIONS.md`, and the tip-jar plan in `docs/PAYMENTS-TODO.md`. Items here point to those rather than repeat them.

---

## Next tasks

0. **Utilities report fix (28 Oct): check in the real app (built).** Re-run Faststart on Beast Movies, tick a few, Fix selected: unticked flagged files should read "left alone · not selected", the saved report should start "Tool: Faststart · container …" and count "Fixed / left alone / needs a look". The 755 not-selected files are still there to fix. Splash MKV → MP4 now converts (SRT becomes mov_text; checked on a 30 s cut). ASS/SSA subtitles now convert to mov_text for To MP4 (styling lost; Simon's call 28 Oct); picture subtitles (PGS, VobSub) are still refused. Checked 28 Oct on the real engine (cuts of Splash, Paddington 2, Leon, King of New York, Uncut Gems and an ASS file) with the results rendered through the real report: 'not selected, so not changed', 'Tool: Faststart · container mp4', and converted rows name the subtitle conversion ('ASS subtitles converted (styling dropped, every line kept)'). The window itself not yet driven: no desktop control in that session. The refusal shows at fix time only: `scan_faststart` sets `blocks_mp4` but the webapp scan worker never passes it to the page (pre-existing gap), so the row is not marked before Fix selected.
**Order (Simon, 28 Oct): 0a standardization → independent code review → 0b audio proposal (ui-designer agent) → 0c.** 0a steps, a commit after each: (1) `mrShare` field bug; (2) `_whole_file_worth` via `predict_output_bytes` (changes which files run: count flips with `--dry-run` on Beast Movies before/after); (3) `with_hardware` applied wherever a RunConfig is built (webapp, CLI, bench) so no caller can forget it; (4) `PlanRow` carries mode/target/predicted bytes/seconds/trial-skip and every consumer (estimate, picker, modern review, run ETA, CLI dry-run, previews) reads plan rows; (5) one `tier_summary` for every tier Mbps label (1080p24, stated); (6) one time convention through `encode_seconds` + measured rate; (7) delete dead/duplicate JS; (8) `tests/test_one_calculation.py` (all consumers agree to the byte) + an HTML lint test against re-implemented arithmetic. No number changes meaning here; 0c is where software landing changes.
0a. **One calculation per quantity: DONE 28 Oct, independently reviewed, findings fixed (`17cec4f`)** (`ae2b8a3`..`c67d6a5`, 345 tests). One function per quantity, every consumer reads it:
   - target: `pipeline.file_target_kbps`; decision + trial memory + predicted size + work: `pipeline.plan_file` (estimate, software picker, modern review, run clock, CLI dry-run, preview panels); encoder: `pipeline.resolve_encoder` (CLI, app, benchmark); tier labels: `pipeline.tier_rates` at 1080p24 (About, Advanced, CLI header/menu); time: `Api.rate_for` (per-stream rate; batch wall clock = sum ÷ jobs).
   - Bugs fixed on the way: modern review top-N showed "0 B back"/NaN; CLI dry-run priced hardware H.265 at the software factor; picker "−%" ignored audio; picker/modern/CLI/clock ignored trial memory; whole-file gate allowed every MKV (0 run decisions change on Beast Movies at H.264 STELLAR and H.265 GOOD).
   - Guards: `tests/test_one_calculation.py` (all front ends price a file identically; estimate and picker agree with plan rows to the byte; labels equal run targets; page pricing arithmetic only in marked mock code; page default densities equal the engine's).
   - Review findings fixed in `17cec4f`: duration-0 files were gated out and ledgered; retry-in-software used a hardware-marked config; run clock built rows before the modern shortlist; opening ETA not ÷ jobs; modern review / preview pick ignored trial memory. Run decisions on Beast Movies identical to the pre-change baseline (H.265 GOOD, H.264 STELLAR).
   - Review findings accepted, not changed: the whole-file gate now stats the file from inside `decide()`, so a hung network mount can block the estimate without a STUCK banner (`_resumed` already stats through the ledger key); a file with a per-stream video bitrate but no container bitrate is now gated on a real prediction where it was always allowed (correct behaviour, 0 such flips on Beast); `preview_verdicts` constructs a Ledger, which creates `.vtc_processed.log` in the folder as the estimate already did.
   - Left as is, by design: the Encoder question's speed meters (`CODEC_SPEED`, relative bars from the benchmark); the run clock's pre-run figure is a per-stream sum that corrects itself against the real clock; Confirm's "re-encoded" count excludes remuxes because it counts re-encodes.
0b. **Audio & subtitles step (Simon, 28 Oct): proposal.** Large audio is a big share of some files (Splash: DTS 1.5 Mbps, 15% of 8.22 GB; AAC 5.1 at 448 kbps would cut ~11% of the file with the picture untouched). Today audio policy is only in Advanced. Idea: a walkthrough step that, after the probe pass, shows how much of the library is audio by codec (DTS-HD/TrueHD/PCM/DTS) and offers keep / convert large tracks, with subtitle handling beside it. Not designed yet.
0c. **Software runs gate on the tier ceiling, but CRF lands below it** (Simon's question on Splash, 28 Oct). Both the run's skip decision and the panel sizes price software at the target; hardware spends it, software usually does not (palace: 57–58% of allowance on The Crown). So a software run can skip a file CRF would shrink. Measurable now: `out_kbps / target_kbps` on software rows of `VTC-TESTING/VTC-tests-1080` and `-4k` `results.csv`. If tight per tier, a per-tier software landing ratio fixes both; if it scatters by content, it needs a probe encode. Simon's call.
   - **Measured 28 Oct** (`VTC-TESTING/VTC-tests-1080|4k/results.csv`, 6 Sept, software, H.264 sources, 60 s clips, unclamped rows; output kbps ÷ target kbps): 1080p H.265 OK 0.30–0.50, GOOD 0.49–0.95, EXCELLENT 0.63–1.00, STELLAR 0.66–1.00, INSANE 0.83–1.00 (Downfall, Empire of the Sun, Project Hail Mary); 4K H.265 0.83–1.00 (Soft Skin, Time Lapse); H.264 0.63–1.00. The spread is content-driven, so a per-tier constant would be off by up to 2× on some films: it cannot fix the gate. Remaining options need Simon: a short software probe encode for files near the gate, or let software try files the gate skips and rely on the post-encode check + trial memory.
1. **Real-app check of the progress window** on a folder with remuxes and jobs = 2: counter counts remuxes, finished rows turn to done, percentages climb instead of sitting at 0%.
2. **Remux ETA (28 Oct, `32be5d3`, built 28 Oct):** priced by size at the rate the route (source volume → destination volume, jobs) managed on earlier runs; an unmeasured route keeps the flat 10 s until its first remux is timed. Check after the build: the second Beast run's ETA should price remuxes in minutes.
3. **Confirm free-space line (28 Oct, `024c922`, built 28 Oct):** destination and local scratch free space against the largest output; names the file and says the run will pause if short. Scout's scratch had 50 GB free on 28 Oct.
4. **Hardware preview warm-up: answered 28 Oct, nothing to build.** The 30 s History of Violence clip encoded twice back to back as one file (shipping arguments, hardware H.265 INSANE, 7,134 kbps) scores VMAF 63.5 over the second pass's first 12 s, the same as the first pass and the clip alone (per second within 0.4); seconds 18–30 score 91.7. The opening is hard content at that bitrate, not encoder warm-up. Details in `docs/encoder-settings-research.md`. Not followed up: hardware ABR at the INSANE target scoring 51–72 per second on that opening is a quality question for the hardware factor, not for the previews.

6. **Look at the 27 Oct UI round in the real app** (built from the commits below): previews follow the run's codec and encoder, start on the largest file, mark "above source / left alone" tiers; side panel Sample / Encode groups; all-tiers view with the side-by-side wipe inside it; bright labels (Settings → Appearance → Labels to compare); Utilities Start scan. Mock-checked in headless Chromium only; real preview videos not yet seen.
7. **Grain (x264/x265 `tune grain`): not built.** Gated on TEST-PLAN C6: it changes psy-rd, SAO, AQ and cu-tree and needs a re-fitted CRF band before the tiers mean the same thing. Software only; VideoToolbox has no equivalent. Per-file selection idea (toggle while flicking through previews) recorded here until C6 answers.
8. **Preview sample (28 Oct, `b6f62ef`, built 28 Oct):** previews move once, mid-probe, to the first file ≥ 7 GB a run would shrink or transcode (judged at OK, honouring the bloated-modern setting); otherwise at the end of the pass to the largest re-encodable file, then the largest. A sample you picked is never moved. Check after the build on Beast Movies.
9. **CLI menus (28 Oct, `c147bb0`): done.** Codec menu H.264 / H.265 / AV1 (H.265 default); saving 15 / 25 / 40 / Custom 1–90%.
10. **"Saves 35–50%" replaced (28 Oct): done.** The 25% option now reads "At 1080p, software H.265 saves 43–61% at Excellent, 30–50% at Stellar and 10–33% at Insane", from `VTC-TESTING/VTC-tests-1080/results.csv` (6 Sept); copy-deck updated.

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
