# Very Thoughtful Compression — status

**Last updated:** 2026-10-25 (Scout)
**Branch:** `ui-refinements` (HEAD `2c836ea`). Not pushed to GitHub; synced with `hub`.
**Installed app:** `/Applications/Very Thoughtful Compression.app`, v1.5.0, built 2026-10-25 from `17b3512`. It does **not** yet contain `2c836ea` (disk-full handling).

This file is the single to-do list. The detailed test steps stay in `docs/TEST-PLAN.md`, accepted-but-unbuilt ideas in `docs/FUTURE-VERSIONS.md`, and the tip-jar plan in `docs/PAYMENTS-TODO.md`. Items here point to those rather than repeat them.

---

## Next tasks

1. **Rebuild and install** once the current Beast 8TB run has finished (`packaging/build_gui_app.sh` kills the running app). Puts `2c836ea` into the app.
2. **Real-app check of the disk-full banner**: run onto a small volume (e.g. a 2 GB disk image) and confirm the banner, the wait, and the resume when space is freed.
3. **Progress window fixes** (seen 2026-10-25, screenshot of a jobs = 2 run):
   - The counter stayed at `0 / 172` after two files had failed. Failures do not move it.
   - The row marked PROCESSING (Home S02E07) was not the file ffmpeg was working on (SNL S02E04), while the button said "2 files in flight". Only one row was highlighted. This is TEST-PLAN A5.2.
   - **Remuxes are not counted as work** (`_is_work` in `webapp.py` counts only SHRINK/TRANSCODE). A folder whose remaining jobs are remuxes shows "0 files to process" and the bar never moves, while each 3.4 GB remux over NFS takes about 7 min (read, write to scratch, copy back). Seen 2026-10-25 on The Celebrity Traitors – Uncloaked: queue 0 of 7, three remuxes ran.
   - Copying a finished file back to the destination shows no progress at all. A 3.3 GB copy over NFS looks like a hang.
   - ETA read 112 h for 172 files at the start of the run. Check it against the files actually encoded once the run ends.
4. **Confirm screen: show destination free space** against the largest output, so a full disk is visible before Start (the run-time banner is the fallback).
5. **Hardware preview warm-up: your call again.** You said yes on the 13 Oct finding (5 s hardware preview VMAF 64 vs 89 for the same cut from a 30 s encode). Re-measured 2026-10-25 with the shipping arguments, the lead-in made no difference: cut at 6 s, 63.2 alone vs 63.2 with 6 s of lead-in; cut at 18 s, 89.9 vs 90.3; cut at 20 s, 90.4 vs 90.8. A full 30 s encode also scores about 60 over its first 12 s. The 13 Oct files reproduce their own numbers, but their "long" clip does not match a long encode made today (VMAF 65 between them). One test separates warm-up from hard content: encode the clip twice back to back as one file and score the second pass's first 12 s. About 2 min, VideoToolbox, run when the app is idle. Not built until that answers.

## Test plan (`docs/TEST-PLAN.md`)

- **A — the 7 Oct build:** A1 toolbar, A2 walkthrough layout, A3 ignore step, A4 processing history, A5 progress window, A6 the original report. No results recorded yet.
- **B — every build:** B1–B11 smoke test (versions, replace/archive/delete/new folder, re-run converges, Stop now, quit mid-run, network drop, File health, retry in software, Windows CI build). Add **B12: destination full mid-run → banner, wait, resume.**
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
| 2026-10-25 | A full disk pauses the run with a banner (volume, free, needed) and resumes when space is freed; ENOSPC at placement keeps the encode and retries | `2c836ea` |
| 2026-10-14 | No more encoding files only to throw them away: hardware whole-file saving gate + trial memory | `3d4b087` |
| 2026-10-14 | Hardware H.265 factor 0.80 | `45e6924` |
