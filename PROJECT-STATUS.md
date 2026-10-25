# Very Thoughtful Compression — status

**Last updated:** 2026-10-25 (Scout)
**Branch:** `ui-refinements`. Not pushed to GitHub; synced with `hub`.
**Installed app:** `/Applications/Very Thoughtful Compression.app`, v1.5.0, built 2026-10-25 14:24 from `94b201b` (includes disk-full handling and the progress-window fixes).

This file is the single to-do list. The detailed test steps stay in `docs/TEST-PLAN.md`, accepted-but-unbuilt ideas in `docs/FUTURE-VERSIONS.md`, and the tip-jar plan in `docs/PAYMENTS-TODO.md`. Items here point to those rather than repeat them.

---

## Next tasks

1. **Real-app check of the disk-full banner**: run onto a small volume (e.g. a 2 GB disk image) and confirm the banner, the wait, and the resume when space is freed.
2. **Real-app check of the progress window** on a folder with remuxes and jobs = 2: counter counts remuxes, finished rows turn to done, percentages climb instead of sitting at 0%.
3. **Progress window, still open:**
   - Copy-back progress ("copying to Beast 8TB · 40%") is committed, NOT yet built: a run was live. Rebuild when idle.
   - ETA prices a remux at a flat 10 s (`REMUX_S` in `webapp.py`); over the network one takes about 7 min. Price it by bytes from a measured rate.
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
| 2026-10-25 | Progress window: remuxes counted as work (a remux-only folder showed "0 / … files"); a finished uncounted file leaves the strip (two workers looked like four); a stats-only frame no longer resets a row to 0% | `94b201b` |
| 2026-10-25 | A full disk pauses the run with a banner (volume, free, needed) and resumes when space is freed; ENOSPC at placement keeps the encode and retries | `2c836ea` |
| 2026-10-14 | No more encoding files only to throw them away: hardware whole-file saving gate + trial memory | `3d4b087` |
| 2026-10-14 | Hardware H.265 factor 0.80 | `45e6924` |
