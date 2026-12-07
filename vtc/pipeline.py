"""The orchestrator: scan -> decide -> encode -> place -> record.

`run()` walks the scan tree, and for each file decides a Mode (shrink/transcode/
remux) or a skip Outcome, does the work, places the output and original per the
chosen source action, updates the resume ledger, and returns a FileResult per
file. Mirrors process_one / _process_one_impl in the bash script.
"""

from __future__ import annotations

import errno
import glob as _glob
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from dataclasses import dataclass, replace

from . import encode, netmove
from .config import AudioPolicy, Container, OutputMode, RunConfig, SourceAction
from .ffprobe import MediaInfo, probe
from .ledger import Ledger
from .model import HW_LANDING, SW_LANDING, OutCodec, capped_dims, classify_codec, over_target, target_kbps
from .model import CodecCategory
from .audioplan import audio_plan
from .result import EncodeResult, FileDetail, FileResult, Mode, Note, Outcome, ProgressCB

log = logging.getLogger("vtc.pipeline")

# The encode temp is LOCAL scratch, deliberately NOT on the (possibly network)
# output volume: ffmpeg writes the output incrementally, and streaming those many
# small writes over a network share is punishing — so we encode to a local disk and
# move the finished file to the destination once, in one pass. Using the OS temp dir
# (not a hardcoded "/tmp") makes that work on Windows too. The stop-flag lives there
# as well and is per-process, so two app instances can't stop each other.
TMPROOT = Path(tempfile.gettempdir()) / "vtcwork"
STOP_FILE = Path(tempfile.gettempdir()) / f"vtc_stop.{os.getpid()}"
# Two ways to stop, because "after the current file" can still mean half an hour
# of encoding: STOP lets the files in flight finish, ABORT kills them where they
# stand. Aborting is safe by construction — an encode writes to a temp file and is
# only moved into place once it succeeds, so the original is never mid-write.
ABORT_FILE = Path(tempfile.gettempdir()) / f"vtc_abort.{os.getpid()}"


def abort_requested() -> bool:
    return ABORT_FILE.exists()


# A temp only survives run_file if the app died before it could be moved into place
# or unlinked — a force-quit, a crash, a power cut. Nothing else ever cleaned these
# up, so every interrupted run left a part-encoded file (often several GB) in scratch
# forever. Sweep them at startup.
STALE_SCRATCH_AGE = 24 * 3600


def sweep_stale_scratch(max_age: float = STALE_SCRATCH_AGE) -> int:
    """Delete abandoned encode temps from scratch. Returns how many went.

    Age is the guard, not the pid: ffmpeg writes its output continuously, so a temp
    an encode is still working on always has a fresh mtime — including one belonging
    to a SECOND app instance, which a pid-based sweep would have to identify across
    platforms to avoid deleting out from under it.
    """
    if not TMPROOT.is_dir():
        return 0
    cutoff, n = time.time() - max_age, 0
    try:
        # The listing itself is inside the try: an unreadable scratch dir (made by
        # another user, a restrictive umask) raises here, and this is called before
        # the window exists — an uncollected cleanup must not stop the app opening.
        entries = list(TMPROOT.iterdir())
    except OSError:
        return 0
    for f in entries:
        try:
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink()
                n += 1
        except OSError:
            pass
    return n


def stop_requested() -> bool:
    """True for EITHER kind of stop — both mean 'start no further files'."""
    return STOP_FILE.exists() or ABORT_FILE.exists()

# A transcode may end up a whisker larger than the source at a matched bitrate
# (container/codec overhead); allow up to this much before treating it as inflation
# and keeping the original. 0.5% is negligible — the gate exists to stop the ~30%
# floor-inflation blow-ups, not to nitpick a rounding-error of overhead.
_TRANSCODE_GROW_TOLERANCE = 1.005

# Directories never descended into during a scan. (No blanket "Library" — it's a
# real media/user folder on Windows/Linux; the Apple dot-dirs are harmless elsewhere.)
_PRUNE_DIRS = {
    ".Trashes", ".Spotlight-V100", ".fseventsd", ".TemporaryItems",
    "originals", "new versions", "archived",
}

# Per-file event callback: (result). Used by the CLI/GUI for live logging.
ResultCB = Callable[[FileResult], None]


def _resolved(p: Path) -> Path:
    """path.resolve() that never raises — an unreadable dir is just itself."""
    try:
        return p.resolve()
    except OSError:
        return p


# ── Scanning ──────────────────────────────────────────────────────────────────
def iter_scan_entries(config: RunConfig):
    """Yield (path, ignore_reason) for every video file under config.src.

    `ignore_reason` is None for a file that should be processed, otherwise the
    human-readable rule that excluded it. Callers that only want the work use
    :func:`iter_video_files`; the GUI uses this one so it can also say how many
    files the user's own rules removed.
    """
    exts = {"." + e.lower() for e in config.video_exts}
    rules = config.has_ignore_rules
    need_size = config.needs_size_to_ignore
    # Never walk into this run's OWN output or archive, whatever they are called.
    # Pruning by name alone missed the default output folder ("converted"), so a
    # second run re-encoded the first run's results: a whole extra generation of
    # loss, on files the tool had already finished with. Matched by resolved path
    # rather than by name, so it cannot skip a folder that merely shares a name
    # with somebody else's media.
    skip_paths = set()
    for d in (config.output_dir, config.archive_dir or (config.src / "originals")):
        if d is None:
            continue
        try:
            skip_paths.add(d.resolve())
        except OSError:
            pass
    for root, dirs, files in os.walk(config.src):
        here = Path(root)
        dirs[:] = [d for d in dirs
                   if d not in _PRUNE_DIRS and d != REVIEW_DIR
                   and _resolved(here / d) not in skip_paths]
        for name in files:
            if name.startswith("._"):
                continue
            # A Utilities temp left by a crash (".<stem>.<tag>.part.mp4", written beside
            # the source) is not a video of the library: never queue it.
            if name.startswith(".") and ".part" in name:
                continue
            # A software result kept for the user's decision (REVIEW_TAG) is not a
            # video of the library either until they keep it.
            if REVIEW_TAG in name:
                continue
            if Path(name).suffix.lower() not in exts:
                continue
            path = Path(root) / name
            if not rules:
                yield path, None
                continue
            size = None
            if need_size:
                try:
                    size = path.stat().st_size
                except OSError:
                    size = None          # unreadable: let the size rules abstain
            yield path, config.ignore_reason(name, size)


def iter_video_files(config: RunConfig):
    """Yield the video files under config.src that the run should actually touch
    (archive/system dirs pruned, the user's ignore rules applied)."""
    for path, reason in iter_scan_entries(config):
        if reason is None:
            yield path


def _rel(config: RunConfig, path: Path) -> Path:
    try:
        return path.relative_to(config.src)
    except ValueError:
        return Path(path.name)


def output_path(config: RunConfig, src_file: Path, ext: str = ".mp4") -> Path:
    """Where the produced file goes for this source (`ext` from the container)."""
    rel = _rel(config, src_file)
    if config.output_mode == OutputMode.SEPARATE:
        assert config.output_dir is not None
        if config.output_flat:
            return config.output_dir / (rel.stem + ext)
        return config.output_dir / rel.with_suffix(ext)
    return src_file.with_suffix(ext)


# ── Decision ──────────────────────────────────────────────────────────────────
def is_software(config: RunConfig, info: MediaInfo) -> bool:
    """Will this file be encoded in software (capped CRF)?"""
    return not config.hardware or config.forces_software(info.path)


def landing_of(config: RunConfig, info: MediaInfo) -> float:
    """Where the encode is assumed to land against its target, for the decision and
    the size prediction: SW_LANDING in software, 1.0 in hardware (which spends its
    target; the whole-file gate applies HW_LANDING itself)."""
    return SW_LANDING if is_software(config, info) else 1.0


def file_target_kbps(config: RunConfig, info: MediaInfo, clamp: bool = False) -> int:
    """The tier's video target for this whole file — THE one calculation.

    decide(), the estimate and the preview panels all price a file through here, so
    a panel can never show a target the run would not use. Output frame after any
    size cap; `clamp` holds it at or under the source's own bitrate, as an encode
    does (the unclamped figure is what the convergence gate compares against).
    """
    scaled = capped_dims(info.display_width, info.display_height, config.max_short_edge)
    out_pixels = (scaled[0] * scaled[1]) if scaled else info.pixels
    return target_kbps(
        config.tier, out_pixels, info.fps, config.out_codec,
        src_kbps=info.effective_bps / 1000.0 if clamp else None,
        floor_kbps=config.bitrate_floor_kbps,
        bpp=config.bpp_for(),
        hevc=config.hevc_factors(info.path), av1=config.av1_factors(),
    )


# Picture decisions after which an audio-only job may still be worth doing.
_AUDIO_AFTER = {Outcome.SKIP_AT_TIER, Outcome.SKIP_UNDER_TIER, Outcome.SKIP_MIN_SAVING,
                Outcome.SKIP_MODERN}


def audio_only_worth(config: RunConfig, info: MediaInfo) -> bool:
    """Would converting only the soundtrack (picture copied) save at least
    config.audio_min_saving of the file? (Simon, 28 Oct: 5%.)"""
    if not info.audio:
        return False
    try:
        size = info.path.stat().st_size
    except OSError:
        size = int(info.container_bit_rate / 8.0 * (info.duration or 0.0))
    if size <= 0 or not (info.duration or 0) > 0:
        return False
    plan = audio_plan(config, info, to_mp4=encode.resolve_container(config, info) != Container.MKV)
    if not plan.converts:
        return False
    return _audio_saved_bytes(config, info, info.duration, 0.0) >= size * config.audio_min_saving


def decide(config: RunConfig, info: MediaInfo) -> tuple[Mode | None, Outcome | None, int]:
    """Return (mode, skip_outcome, encode_target_kbps). Exactly one of mode/outcome is set.

    The picture decides first (_decide_picture). A file it leaves alone, or would
    only remux, becomes an audio-only job when the AUDIO step's plan saves enough
    of the file (audio_only_worth)."""
    mode, outcome, target = _decide_picture(config, info)
    if (mode is Mode.REMUX or outcome in _AUDIO_AFTER) and audio_only_worth(config, info):
        return (Mode.AUDIO, None, 0)
    return (mode, outcome, target)


def _decide_picture(config: RunConfig, info: MediaInfo) -> tuple[Mode | None, Outcome | None, int]:
    """The picture's decision: shrink, transcode, remux, or why it is left alone."""
    category = classify_codec(info.vcodec)
    already_mp4 = info.path.suffix.lower() in (".mp4", ".m4v", ".mov")
    src_kbps = info.effective_bps / 1000.0

    # "Leave non-MP4 files alone": don't touch anything outside an MP4 container.
    if config.leave_non_mp4 and not already_mp4:
        return (None, Outcome.SKIP_NON_MP4, 0)

    # Something WE already encoded. Doing it again spends a second lossy
    # generation on a file that has nothing left to give — the very thing the
    # absolute-target design exists to avoid. We know because the file carries
    # our own tags, not because of a guess about its codec or its folder.
    if info.vtc_lossy_generation and not config.allow_second_generation:
        return (None, Outcome.SKIP_SECOND_GEN, 0)

    # A frame-size cap changes the price as well as the picture. A tier is a
    # DENSITY (bits per pixel per frame), so the target must be struck against the
    # frame we are about to write, not the one we are reading: capping a 4K source
    # at 1080p quarters the pixels and so quarters the bitrate at the SAME quality.
    # That is the whole point of the setting — pricing it off the source frame
    # would hand the smaller picture a 4K bitrate it has no use for.
    #
    # `hevc_factor` is likewise documented in terms of the OUTPUT frame, so a
    # downscaled 4K file correctly earns the HD factor rather than the 4K one.
    # Measured on the DISPLAY frame (see MediaInfo.display_height): a rotated
    # portrait clip is capped by what a viewer sees as its height, not by whichever
    # axis the file happens to be stored along. The pixel COUNT is the same either
    # way round, so the target arithmetic below is unaffected by rotation itself.
    def tgt(clamp: bool) -> int:
        return file_target_kbps(config, info, clamp)

    if category is CodecCategory.H264:
        decision_target = tgt(clamp=False) * landing_of(config, info)
        # Two gates, and a shrink has to clear BOTH:
        #   1. convergence — a file already at (or within tolerance of) its tier
        #      target is left alone, so re-runs don't keep shaving the same file.
        #   2. worth-it — the target must be far enough below the source to clear
        #      the post-encode min-saving bar. Without this, a file 10-25% over
        #      target got encoded and then thrown away by the size gate: the
        #      original was safe, but the time was spent for nothing and the
        #      estimate counted savings that could never arrive. Rampant on
        #      H.264 -> H.264, where the target sits near the source bitrate.
        worth = (over_target(src_kbps, decision_target, config.tier_over_tolerance)
                 and decision_target <= src_kbps * config.min_saving_ratio)
        if worth and not _whole_file_worth(config, info, tgt(clamp=True)):
            # The video would shrink enough; the FILE would not (audio carried over).
            if config.remux_to_mp4 and not already_mp4:
                return (Mode.REMUX, None, 0)
            return (None, Outcome.SKIP_MIN_SAVING, 0)
        if config.remux_to_mp4 and not already_mp4:
            return (Mode.SHRINK, None, tgt(clamp=True)) if worth else (Mode.REMUX, None, 0)
        if worth:
            return (Mode.SHRINK, None, tgt(clamp=True))
        # Not worth an encode — but say WHY. A source meaningfully BELOW the tier target
        # is lower quality than the tier the user picked: it's left alone (we never
        # inflate), but that's worth flagging distinctly from a file genuinely AT tier.
        # The "at tier" band is symmetric with the over-tolerance: within ±(tol-1) of the
        # target reads as at-tier (10% at the default tol), further below is under-tier.
        below_band = decision_target * (2.0 - config.tier_over_tolerance)
        if src_kbps > 0 and src_kbps < below_band:
            return (None, Outcome.SKIP_UNDER_TIER, 0)
        return (None, Outcome.SKIP_AT_TIER, 0)

    if category is CodecCategory.MODERN:
        # Normally we stop here: a modern codec is already efficient, so re-encoding
        # it usually buys a second lossy generation and very little space. Opened
        # deliberately (config.reencode_modern) for the files where that is simply
        # not true — a bad hardware encoder at a silly bitrate — and gated far more
        # strictly than H.264, because the cost per file is hours rather than
        # minutes. Both the same two gates as H.264 apply, at modern_over_tolerance
        # (2x target by default) instead of 1.10, plus the run's shortlist if a
        # per-run budget put one in force.
        #
        # Our OWN output is HEVC, so this could in principle eat the tool's own
        # work — it cannot: vtc_lossy_generation is checked above and returns
        # SKIP_SECOND_GEN before we ever get here.
        if config.modern_eligible(info.vcodec):
            decision_target = tgt(clamp=False) * landing_of(config, info)
            worth = (over_target(src_kbps, decision_target, config.modern_over_tolerance)
                     and decision_target <= src_kbps * config.min_saving_ratio
                     and _whole_file_worth(config, info, tgt(clamp=True)))
            if worth and config.picked_for_modern(info.path):
                return (Mode.SHRINK, None, tgt(clamp=True))
            if worth:
                # Qualified, but this run's budget is spent. Say so distinctly: the
                # ledger skips DEFER_MODERN, so the next run picks it up.
                return (None, Outcome.DEFER_MODERN, 0)
        if config.remux_to_mp4 and not already_mp4:
            return (Mode.REMUX, None, 0)
        return (None, Outcome.SKIP_MODERN, 0)

    if category is CodecCategory.LEGACY:
        if config.compat_transcode:
            # Rescue legacy to a modern codec at ~15% below the source bitrate. H.264
            # is far more efficient than XviD/MPEG-2, so this preserves quality while
            # actually SHRINKING the file (never inflating — the floor is only a
            # fallback when the source bitrate is unknown).
            t = int(src_kbps * 0.85) if src_kbps > 0 else config.bitrate_floor_kbps
            # A capped rescue shrinks its target with its frame, for the same
            # bits-per-pixel reason as the tier path above. Scaled DOWN only and
            # never floored back up: the floor exists to stop a target becoming
            # garbage, and applying it here could hand a small legacy file MORE
            # bitrate than the source it came from.
            scaled = capped_dims(info.display_width, info.display_height, config.max_short_edge)
            if scaled and info.pixels > 0:
                t = max(1, int(t * scaled[0] * scaled[1] / info.pixels))
            return (Mode.TRANSCODE, None, t)
        return (None, Outcome.SKIP_INCOMPATIBLE, 0)

    return (None, Outcome.SKIP_CODEC, 0)


# ── Placement (archive / delete / keep + subtitle rescue) ─────────────────────
# ── Software results kept for review (Simon, 28 Oct) ─────────────────────────
# A software (capped-CRF) encode that is smaller than its source but misses the
# saving bar is kept rather than thrown away: hours of encoding are never wasted,
# and the user decides. It goes in an "encode review" folder beside the original,
# named slightly differently, with a README and a cover.jpg that Plex/Jellyfin show
# as the folder's poster saying what it is (Simon, 28 Oct).
REVIEW_DIR = "encode review"
REVIEW_TAG = " - VTC review copy"
REVIEW_LOG = ".vtc_review.log"


def review_path(src_file: Path, ext: str) -> Path:
    return src_file.parent / REVIEW_DIR / f"{src_file.stem}{REVIEW_TAG}{ext}"


def _ensure_review_dir(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    from . import review_assets
    readme, cover = folder / "README.txt", folder / "cover.jpg"
    if not readme.exists():
        readme.write_text(review_assets.README, encoding="utf-8")
    if not cover.exists():
        cover.write_bytes(review_assets.cover_jpg())


def _tidy_review_dir(folder: Path) -> None:
    """Remove the review folder once it holds nothing left to decide."""
    try:
        left = [p for p in folder.iterdir()
                if p.name not in ("README.txt", "cover.jpg") and not p.name.startswith(".")]
        if left:
            return
        for p in folder.iterdir():
            p.unlink()
        folder.rmdir()
    except OSError as e:
        log.warning("could not tidy %s: %s", folder, e)


def _review_log(config: RunConfig) -> Path:
    return Path(config.src) / REVIEW_LOG


def review_pending(config: RunConfig) -> list[dict]:
    """Undecided review entries at this scan root whose review file still exists
    (one deleted in Finder is simply gone). Latest entry per review file wins."""
    entries: dict[str, dict] = {}
    try:
        for line in _review_log(config).read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            entries[e.get("review", "")] = e
    except OSError:
        return []
    return [e for e in entries.values()
            if not e.get("decided") and e.get("review") and Path(e["review"]).exists()]


def _review_append(config: RunConfig, entry: dict) -> None:
    try:
        with open(_review_log(config), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError as e:
        log.warning("could not write %s: %s", REVIEW_LOG, e)


def review_decide(config: RunConfig, entry: dict, keep_new: bool) -> list[Note]:
    """Apply the user's choice for one kept result. Keep new: place it exactly as a
    finished encode is placed (_place: the destination setting archives or deletes
    the original, sidecars travel). Keep original: delete the kept result."""
    rev = Path(entry["review"])
    src = Path(entry["src"])
    if not rev.exists():
        raise FileNotFoundError(f"{rev.name} is no longer there")
    if keep_new:
        res = EncodeResult(ok=True, out_bytes=rev.stat().st_size,
                           sidecars_made=int(entry.get("sidecars_made") or 0),
                           dropped_subs_reason=entry.get("dropped_subs_reason") or "",
                           archive_reason=entry.get("archive_reason") or "")
        # _place relocates sidecars named after the file it moves; the review copy's
        # carry REVIEW_TAG, which the output must not inherit, so move them here.
        out = Path(entry["out"])
        for sc in rev.parent.glob(_glob.escape(rev.stem) + "*.srt"):
            shutil.move(str(sc), str(out.with_name(out.stem + sc.name[len(rev.stem):])))
        notes = _place(config, src, out, rev, res)
    else:
        for sc in rev.parent.glob(_glob.escape(rev.stem) + "*.srt"):
            sc.unlink(missing_ok=True)
        rev.unlink()
        notes = []
    _tidy_review_dir(rev.parent)
    _review_append(config, {**entry, "decided": "new" if keep_new else "original",
                            "decided_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return notes


def _keep_for_review(config: RunConfig, ledger: Ledger, lkey: str, src_file: Path,
                     out: Path, tmp: Path, ext: str, res: EncodeResult, src_bytes: int,
                     target: int, notify) -> FileResult | None:
    """Move a validated software result beside its original as the review copy.
    The original is not touched. Same wait-for-room handling as placement."""
    rev = review_path(src_file, ext)
    try:
        _ensure_review_dir(rev.parent)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return FileResult(src_file, Outcome.ERROR, src_bytes=src_bytes,
                          notes=[Note("ERROR", f"could not create the “{REVIEW_DIR}” folder: {e} "
                                               f"— original left untouched")])
    while True:
        try:
            netmove.robust_move(tmp, rev, notify=notify, abort=abort_requested)
            break
        except netmove.Aborted:
            tmp.unlink(missing_ok=True)
            return None
        except OSError as e:
            if e.errno == errno.ENOSPC and tmp.exists():
                if netmove.wait_for_space(rev.parent, tmp.stat().st_size + SPACE_HEADROOM,
                                          notify=notify, give_up=stop_requested):
                    continue
                tmp.unlink(missing_ok=True)
                return None
            return FileResult(src_file, Outcome.ERROR, src_bytes=src_bytes,
                              notes=[Note("ERROR", f"could not keep the result beside the "
                                                   f"original: {e} — original left untouched")])
    for sc in tmp.parent.glob(_glob.escape(tmp.stem) + "*.srt"):
        shutil.move(str(sc), str(rev.with_name(rev.stem + sc.name[len(tmp.stem):])))
    _review_append(config, {
        "src": str(src_file), "review": str(rev), "out": str(out),
        "src_bytes": src_bytes, "out_bytes": res.out_bytes,
        "sidecars_made": res.sidecars_made, "dropped_subs_reason": res.dropped_subs_reason,
        "archive_reason": res.archive_reason,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    if ledger.enabled:
        ledger.add(lkey)
        ledger.trial_add(src_file, target, res.out_bytes, src_bytes)
    pct = round((1 - res.out_bytes / src_bytes) * 100) if src_bytes else 0
    bar = round((1 - config.min_saving_ratio) * 100)
    return FileResult(src_file, Outcome.REVIEW, src_bytes=src_bytes, out_bytes=res.out_bytes,
                      notes=[Note("NOTE", f"software result {pct}% smaller, under the {bar}% bar — "
                                          f"kept in the “{REVIEW_DIR}” folder beside the original "
                                          f"for you to keep or discard; the original is untouched")])


def _archive_dest(config: RunConfig, src_file: Path) -> Path:
    rel_parent = _rel(config, src_file).parent
    base = config.resolved_archive_dir()
    return base / rel_parent if str(rel_parent) != "." else base


def _place(config: RunConfig, src_file: Path, out: Path, tmp: Path,
           res: EncodeResult, notify: netmove.NotifyCB | None = None,
           on_copy: Callable[[float], None] | None = None) -> list[Note]:
    """Move tmp->out, relocate sidecars, and handle the original. Returns notes.

    Critical ordering: when the output lands on the SAME path as the source (an
    in-place re-encode where the extension doesn't change, e.g. h264.mp4 ->
    h265.mp4), writing the output destroys the original. So anything that must
    keep the original (archive, or delete-but-subs-were-dropped) MUST move it out
    of the way BEFORE the output is written — never after.

    Every move that can land on the (often network) output volume goes through
    netmove.robust_move: same-volume moves stay instant renames, but a cross-volume
    copy onto a stalled/missing share is watched and waited-out (via `notify`)
    instead of hanging the run. See netmove for the honest limits of `abort`.
    """
    notes: list[Note] = []
    # Anything that makes the new file lose something the original has keeps the
    # original even under delete: dropped subtitles, or a lossless soundtrack that
    # was converted (Simon, 28 Oct). Both read as one reason below.
    dropped = "; ".join(r for r in (res.dropped_subs_reason,
                                    getattr(res, "archive_reason", "")) if r)
    overwrites_source = out == src_file
    action = config.source_action
    archived_dir: Path | None = None

    def _archive_original() -> None:
        nonlocal archived_dir
        dest = _archive_dest(config, src_file)
        dest.mkdir(parents=True, exist_ok=True)
        netmove.robust_move(src_file, dest / src_file.name,
                            notify=notify, abort=abort_requested)
        archived_dir = dest

    # The original is preserved (archived) rather than discarded when: the action
    # is ARCHIVE; or subtitles were dropped (we never silently lose them, even on
    # DELETE/KEEP). If that original is about to be overwritten in place, move it
    # to the archive FIRST — this is the fix for the archive-not-happening bug.
    keep_original = (action == SourceAction.ARCHIVE) or bool(dropped)
    if overwrites_source and keep_original and src_file.exists():
        _archive_original()

    out.parent.mkdir(parents=True, exist_ok=True)
    netmove.robust_move(tmp, out, notify=notify, abort=abort_requested, on_copy=on_copy)
    # Relocate any sidecar .srt files the encoder wrote next to the (local) temp.
    # shutil.move, not Path.rename: the destination is often a different volume than
    # the local scratch, and os.rename across filesystems throws EXDEV and hangs the run.
    for sc in tmp.parent.glob(_glob.escape(tmp.stem) + "*.srt"):
        shutil.move(str(sc), str(out.with_name(out.stem + sc.name[len(tmp.stem):])))
    if res.sidecars_made:
        notes.append(Note("NOTE", f"{res.sidecars_made} subtitle track(s) written as sidecar .srt "
                                  f"(could not be embedded in the MP4)"))

    # Handle the original for the non-overwrite case (out != src_file) + notes.
    if action == SourceAction.DELETE:
        if dropped:
            if archived_dir is None and src_file.exists():
                _archive_original()      # subs dropped -> archive instead of delete
            notes.append(Note("NOTE", f"original archived to {archived_dir} instead of deleted — {dropped}"))
        elif not overwrites_source and src_file.exists():
            src_file.unlink()
    elif action == SourceAction.ARCHIVE:
        if archived_dir is None and not overwrites_source and src_file.exists():
            _archive_original()
        if dropped:
            notes.append(Note("NOTE", f"the new file lost something the original has — {dropped}; "
                                      f"the archived original still has it"))
    else:  # KEEP (only ever used with a separate output path, so never overwrites)
        if archived_dir is not None:
            notes.append(Note("NOTE", f"original moved to {archived_dir} (it was being overwritten "
                                      f"in place) — {dropped}"))
        elif dropped:
            notes.append(Note("NOTE", f"the new file lost something the original has — {dropped}; "
                                      f"the original (kept in place) still has it"))
    return notes


# ── Dry-run planning (decide without encoding) ────────────────────────────────
def _audio_saved_bytes(config: RunConfig, info: MediaInfo, dur: float,
                       other_bytes: float = 0.0) -> float:
    """Bytes the audio plan removes from this file (negative when it adds a stereo
    track). A converted track whose own bitrate was not measured is priced at its
    share of the file's measured audio total, so a lossless track with no bitrate
    tag still counts; with no measured audio at all, everything in the file that is
    not video (`other_bytes`) is taken as the audio. FLAC output is not predictable
    and counts as unchanged."""
    if not info.audio or dur <= 0:
        return 0.0
    plan = audio_plan(config, info, to_mp4=encode.resolve_container(config, info) != Container.MKV)
    known = sum(t.src_bps for t in plan.tracks if t.src_bps)
    unknown = [t for t in plan.tracks if not t.src_bps]
    total = info.audio_bps or (other_bytes * 8.0 / dur)
    share = max(0.0, total - known) / len(unknown) if unknown else 0.0
    saved = 0.0
    for t in plan.tracks:
        if t.action == "convert" and t.to_kbps:
            saved += (t.src_bps or share) - t.to_kbps * 1000
    saved -= plan.add_stereo_kbps * 1000
    return saved / 8.0 * dur


def predict_output_bytes(config: RunConfig, info: MediaInfo, size: int,
                         mode: Mode | None, target_kbps_: int, cap: bool = True,
                         landing: float | None = None) -> int:
    """Predicted output size in bytes for a file that has already been decided.

    The obvious model — scale the whole file by target/source bitrate — is wrong,
    because the target is a VIDEO bitrate while the size includes audio and
    subtitles. On a Blu-ray rip with lossless audio that is a big fraction, and
    the error flips direction depending on whether the audio is copied or
    re-encoded. So model the two parts separately:

        video out  = target x duration
        other out  = whatever is not video today (audio + subs + overhead),
                     re-priced if the audio policy is going to re-encode it

    `other` is measured from THIS file rather than assumed: the video stream's
    own bitrate gives its share, and the remainder of the file is everything
    else. When ffprobe reports no per-stream video bitrate there is nothing to
    subtract, so fall back to the old ratio — honest, and no worse than before.
    """
    if mode is None or mode is Mode.REMUX:
        return size                       # a remux is a stream copy: same bytes
    if mode is Mode.AUDIO:                # picture copied; only the soundtrack changes
        other = max(0.0, size - info.effective_bps / 8.0 * (info.duration or 0.0))
        out = size - _audio_saved_bytes(config, info, info.duration or 0.0, other)
        return int(min(size, out) if cap else out)
    dur = info.duration or 0.0
    src_kbps = info.effective_bps / 1000.0
    if dur <= 0 or target_kbps_ <= 0 or src_kbps <= 0:
        return size
    # A shrink lands where its encoder does: at the target in hardware, under it in
    # software (SW_LANDING). `landing=1.0` asks for the ceiling (space_needed).
    if landing is None:
        landing = landing_of(config, info) if mode is Mode.SHRINK else 1.0
    video_out = target_kbps_ * landing * 1000.0 / 8.0 * dur
    if info.bit_rate:                     # per-stream video bitrate known
        other = max(0.0, size - info.bit_rate / 8.0 * dur)
    elif info.audio_bps:
        # MKV rarely tags a per-stream video bitrate, but effective_bps is the
        # container rate less the measured audio, so the split still holds.
        # (Splash: DTS is 15% of the file; the ratio model scaled it as video.)
        other = max(0.0, size - src_kbps * 1000.0 / 8.0 * dur)
    else:                                 # cannot split the file: old model
        out = size * target_kbps_ / src_kbps
        return int(min(size, out) if cap else out)
    # The audio as the plan leaves it (audioplan — THE audio rule), not as it is today.
    other = other - _audio_saved_bytes(config, info, dur, other)
    # `cap`: a run never keeps an output larger than its source, so the estimate
    # caps there; the previews pass False to show a tier that would be larger.
    return int(min(float(size), video_out + other) if cap else video_out + other)


@dataclass
class PlanRow:
    path: Path
    info: MediaInfo
    mode: Mode | None          # set if the file would be processed
    outcome: Outcome | None    # set if the file would be skipped
    target_kbps: int
    size: int = 0              # bytes on disk today
    predicted: int = 0         # predict_output_bytes for what the run would do
    work: float = 0.0          # output pixel-frames to encode (0 unless encoded)
    trial_skip: bool = False   # an encode already tried and thrown away (Ledger trials)

    @property
    def encodes(self) -> bool:
        return self.mode in (Mode.SHRINK, Mode.TRANSCODE)

    @property
    def saved(self) -> int:
        return max(0, self.size - self.predicted) if self.size else 0

    @property
    def src_kbps(self) -> float:
        return self.info.effective_bps / 1000.0

    def predicted_bytes(self, config: RunConfig) -> int | None:
        """Predicted output size, or None if the file is left alone."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return None
        return predict_output_bytes(config, self.info, size, self.mode, self.target_kbps)

    def projected_saving(self, config: RunConfig | None = None) -> float | None:
        """Estimated size saving fraction for a shrink/transcode; None otherwise.

        With a config, this is the real two-part prediction (video + everything
        else). Without one it falls back to the bitrate ratio, which ignores
        audio — kept only so old callers do not break.
        """
        if self.mode is Mode.REMUX:
            return 0.0
        if self.mode not in (Mode.SHRINK, Mode.TRANSCODE):
            return None
        if config is not None:
            try:
                size = self.path.stat().st_size
            except OSError:
                size = 0
            if size > 0:
                out = predict_output_bytes(config, self.info, size, self.mode, self.target_kbps)
                return max(0.0, 1.0 - out / size)
        if self.src_kbps > 0:
            return max(0.0, 1.0 - self.target_kbps / self.src_kbps)
        return None


def encode_work(width: int, height: int, fps: float, duration: float) -> float:
    """Output pixel-frames — a better unit for encoding time than seconds of video.

    Counting the pixels the encoder has to produce is what lets a frame-size cap
    predict a faster run, and stops a 60fps file being priced like a 30fps one.

    ⚠️ IT IS NOT RESOLUTION-INDEPENDENT FOR SOFTWARE ENCODERS, and the difference
    is large. Measured across 375 encodes (docs/encoder-comparison.md), rate in
    pixel-frames per second, 1080p against 4K:

        H.264 hardware   speed x1.07 at 4K    fixed-function; bigger frames amortise
        H.265 hardware   speed x1.10 at 4K
        H.264 software   speed x0.52 at 4K
        H.265 software   speed x0.35 at 4K    a third of its 1080p rate per pixel

    So this under-predicts software 4K encoding, by up to about three times. The
    estimate is still self-correcting in flight, and the stored rate is kept per
    encoder path — but a rate learned on a 1080p library will quote a software 4K
    run far too optimistically. Fixing that properly means keying the rate on
    resolution class as well as path; until then, this is the known error.
    """
    if width <= 0 or height <= 0 or fps <= 0 or duration <= 0:
        return 0.0
    return float(width) * height * fps * duration


def encode_seconds(config: RunConfig, info, rate: float) -> float:
    """Wall-seconds to re-encode this file at `rate` output pixel-frames/second.

    THE one place a predicted encode time is worked out, so the clock during a run
    and the "this will take about N hours" quoted before one can never disagree.
    Returns 0.0 when the answer isn't knowable (no geometry, no length, no rate) —
    the caller decides what to assume, rather than this quietly inventing it.
    """
    dims = capped_dims(info.display_width, info.display_height, config.max_short_edge)
    w, h = dims if dims else (info.display_width, info.display_height)
    work = encode_work(w, h, info.fps or 0.0, info.duration or 0.0)
    return (work / rate) if work > 0 and rate > 0 else 0.0


def modern_review(config: RunConfig, probed, top_n: int = 200, trials: "Ledger | None" = None) -> dict:
    """Every file that qualifies for a modern re-encode, worst first.

    This is what the app puts in front of the user before it commits them to a
    long night: how many files, how big, how much comes back, and how much work
    it is. It deliberately reviews the FULL queue — any budget already set is
    ignored here, because the budget is the question being asked, not an input.

    `probed` is (MediaInfo, size) pairs, the shape the GUI's probe cache holds.
    `work` is in output pixel-frames (see encode_work); the caller turns that into
    a time using a rate measured on this machine, because only the caller knows
    what this machine has managed before.
    """
    open_cfg = replace(config, modern_files=frozenset(), modern_max_files=0)
    rows = []
    for info, size in probed:
        if not info.ok or not info.vcodec:
            continue
        if classify_codec(info.vcodec) is not CodecCategory.MODERN:
            continue
        r = plan_file(open_cfg, info, size, trials)
        if r.mode is not Mode.SHRINK or r.target_kbps <= 0 or r.saved <= 0:
            continue
        target, saved = r.target_kbps, r.saved
        src_kbps = info.effective_bps / 1000.0
        rows.append({
            "name": info.path.name,
            "path": str(info.path),
            "bytes": size,
            "saved_bytes": int(saved),
            "kbps": round(src_kbps),
            "over": round(src_kbps / target, 1) if target else 0.0,
            "seconds": info.duration or 0.0,
            "work": r.work,
        })
    rows.sort(key=lambda r: (-r["saved_bytes"], r["path"]))
    return {
        "files": len(rows),
        "bytes": sum(r["bytes"] for r in rows),
        "saved_bytes": sum(r["saved_bytes"] for r in rows),
        "seconds": sum(r["seconds"] for r in rows),
        "work": sum(r["work"] for r in rows),
        # Cumulative work down the ranked list, so "the top 25" can be priced
        # without the caller re-deriving it — element i is the work for the first
        # i+1 files. This is what makes a "top X" choice show its own time.
        "work_cum": list(_running_total(r["work"] for r in rows)),
        "saved_cum": list(_running_total(float(r["saved_bytes"]) for r in rows)),
        "top": [{k: v for k, v in r.items() if k != "work"} for r in rows[:top_n]],
    }


# Kept free on top of a file's own size when checking for room: a disk filled to the
# last byte misbehaves (the filesystem's own metadata, the ledger append, the report).
SPACE_HEADROOM = 256 * 1024 * 1024


def space_needed(config: RunConfig, info: MediaInfo, size: int,
                 mode: Mode | None, target_kbps_: int) -> int:
    """Bytes a volume must have free to take this file's output.

    The prediction plus 5% and a fixed headroom. It uses the full target, not where
    hardware usually lands: overestimating costs a short wait, underestimating costs
    a failed copy at the end of the encode.
    """
    # The full ceiling, never the assumed software landing: a software encode can
    # still finish at 100% of its target, and under-reserving fails the final copy.
    pred = predict_output_bytes(config, info, size, mode, target_kbps_, landing=1.0)
    return int(pred * 1.05) + SPACE_HEADROOM


def _running_total(values):
    total = 0.0
    for v in values:
        total += v
        yield total


def pick_modern_shortlist(config: RunConfig, rows: list["PlanRow"]) -> frozenset[str]:
    """The modern-source files this run should spend its budget on, worst-first.

    Ranked by predicted bytes SAVED, not by percentage and not by size: the point
    of a budget is to buy back the most disk for the hours available, and the
    biggest percentage is often a small file. Everything past the budget is left
    for a later run — the ledger records what was done, so a library gets chipped
    away a batch at a time instead of demanding one impossible overnight run.

    Returns an EMPTY set when no budget applies, which `picked_for_modern` reads
    as "no shortlist in force" rather than "nothing allowed".
    """
    if not config.reencode_modern or config.modern_max_files <= 0:
        return frozenset()
    scored: list[tuple[int, str]] = []
    for row in rows:
        if row.mode is not Mode.SHRINK:
            continue
        if classify_codec(row.info.vcodec) is not CodecCategory.MODERN:
            continue
        try:
            size = row.path.stat().st_size
            resolved = str(row.path.resolve())
        except OSError:
            continue
        saved = size - predict_output_bytes(config, row.info, size, row.mode, row.target_kbps)
        if saved > 0:
            scored.append((saved, resolved))
    # Saving descending, then path — so a tie orders the same way on every run.
    scored.sort(key=lambda t: (-t[0], t[1]))
    return frozenset(p for _saved, p in scored[:config.modern_max_files])


# ffprobe is almost pure WAITING — spawn a process, read a header, come back. On a
# network volume it is latency all the way down, so probing one file at a time
# left the machine idle: 1,155 films took ~20 minutes serially. These run
# concurrently instead. The cap is deliberately not huge — each one is a process,
# and a spinning disk or a busy share does not thank you for 64 parallel seeks.
PROBE_WORKERS = 12


class ProbeGate:
    """How many probes may run at once, decided live, for a probe pass that runs
    while someone is still using the app.

    The GUI measures the folder in the background as soon as it is picked. At full
    concurrency that pass filled the network link (1 Nov: 12 probes at ~15 MB each,
    146 MB/s into Scout), and a folder dialog opened meanwhile took 30 s or more to
    show a directory because every lookup queued behind those reads. So the pass is
    a background job: `background` probes at a time and at most one start every
    `gap` seconds, none while something the user is waiting on is running
    (`pause`/`resume`, counted, so overlapping callers nest), and full speed only
    once the user is waiting for the result itself (`hurry`, which lapses unless
    repeated, so leaving that screen ends it).

    The gap is what keeps it to a fraction of the link: one probe at a time with no
    gap still drew 128 MB/s on 1 Nov, because a probe takes ~0.1 s and reads ~15 MB
    (ffprobe's own read plus the mount's read-ahead)."""

    def __init__(self, background: int = 1, urgent: int = PROBE_WORKERS,
                 gap: float = 0.5) -> None:
        self.background, self.urgent_limit, self.gap = background, urgent, gap
        self._cv = threading.Condition()
        self._active = self._paused = 0
        self._urgent_until = 0.0
        self._next_start = 0.0
        self._closed = False      # set once, for good, by shutdown() — see below

    def _urgent(self) -> bool:
        return time.monotonic() < self._urgent_until

    def _limit(self) -> int:
        if self._urgent():
            return self.urgent_limit          # the user is waiting on this: beats a pause
        return 0 if self._paused else self.background

    def pause(self) -> None:
        with self._cv:
            self._paused += 1

    def resume(self) -> None:
        with self._cv:
            self._paused = max(0, self._paused - 1)
            self._cv.notify_all()

    def hurry(self, seconds: float = 3.0) -> None:
        with self._cv:
            self._urgent_until = max(self._urgent_until, time.monotonic() + seconds)
            self._cv.notify_all()

    def shutdown(self) -> None:
        """The app is quitting: every acquire() waiting here (or arriving from now
        on) returns False at once, instead of waiting out the background rate.

        Without this, closing the window with thousands of files still queued
        behind the gate left Python's interpreter-shutdown thread join — which
        (since 3.9) `concurrent.futures.thread` registers to run every
        ThreadPoolExecutor worker to completion regardless of daemon status —
        draining the whole backlog at 1 probe per `gap` seconds before the
        process could exit (measured: `sample` showed the main thread stuck in
        `_Py_Finalize -> wait_for_thread_shutdown -> ThreadHandle_join`; Simon,
        7 Dec). Permanent: there is one ProbeGate per app process, made once at
        startup, so it never needs to re-open."""
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def acquire(self, stale=None) -> bool:
        """Wait for a slot. False if `stale()` turns true first, or the app is
        shutting down: a superseded pass (or a closing window) must let its
        waiting workers go, not leave them parked here."""
        with self._cv:
            while True:
                if self._closed or (stale is not None and stale()):
                    return False
                urgent = self._urgent()
                wait = 0.0 if urgent else self._next_start - time.monotonic()
                if self._active < self._limit() and wait <= 0:
                    break
                # Also re-reads the limit as `hurry` lapses or a pause ends.
                self._cv.wait(min(0.25, wait) if wait > 0 else 0.25)
            self._active += 1
            if not urgent:
                self._next_start = time.monotonic() + self.gap
            return True

    def release(self) -> None:
        with self._cv:
            self._active -= 1
            self._cv.notify_all()


def probe_many(config: RunConfig, files, stale=None, workers: int = PROBE_WORKERS,
               gate: ProbeGate | None = None):
    """Probe `files` concurrently, yielding MediaInfo as each finishes.

    Order is completion order, not scan order — callers that need scan order
    should sort afterwards. `stale()` is polled so a superseded scan can stop
    early instead of finishing thousands of files nobody is waiting for. With a
    `gate`, at most the gate's current limit run at once (see ProbeGate); without
    one, `workers` do.
    """
    files = list(files)
    if not files:
        return

    def _one(f):
        if gate is None:
            return probe(f, config.ffprobe)
        if not gate.acquire(stale):
            return None                       # superseded while waiting
        try:
            return probe(f, config.ffprobe)
        finally:
            gate.release()

    n = max(1, min(workers, len(files)))
    with ThreadPoolExecutor(max_workers=n) as pool:
        futures = {pool.submit(_one, f): f for f in files}
        try:
            for fut in as_completed(futures):
                if stale is not None and stale():
                    return
                try:
                    info = fut.result()
                except Exception:  # noqa: BLE001 — one bad file must not stop the scan
                    continue
                if info is not None:
                    yield info
        finally:
            # cancel_futures (not a plain per-future .cancel() loop) also drops every
            # not-yet-started item from the pool's OWN internal queue. That queue is
            # what the interpreter's exit hook (concurrent.futures.thread._python_exit,
            # registered once per process) joins against regardless of daemon status —
            # without this, closing the window mid-scan left thousands of files still
            # in that queue, each worker thread re-entering `_one` and blocking on the
            # gate for up to `gap` seconds before the process could exit (Simon, 7 Dec).
            # wait=False: the `with` block's own exit still joins the (at most
            # `workers`) threads already running, which — once `gate.acquire` sees
            # `stale()` or ProbeGate.shutdown() — return within one poll, not `gap`.
            pool.shutdown(wait=False, cancel_futures=True)


def plan_file(config: RunConfig, info: MediaInfo, size: int | None = None,
              trials: "Ledger | None" = None) -> PlanRow:
    """What the run would do with one file, and what it would cost — THE per-file
    evaluation. The Confirm estimate, the software picker, the modern review, the
    run clock, the CLI dry-run and the preview panels all read these rows, so no
    screen can price a file differently from the run (Simon, 28 Oct).

    `trials` (a Ledger) applies the trial memory the run applies: a hardware encode
    already tried and discarded at this target is a skip, as process_file treats it.
    `config` must have its encoder resolved (resolve_encoder / with_hardware).
    """
    if size is None:
        try:
            size = info.path.stat().st_size
        except OSError:
            size = 0
    if not info.ok or not info.vcodec:
        return PlanRow(info.path, info, None, Outcome.SKIP_CODEC, 0, size=size, predicted=size)
    mode, outcome, target = decide(config, info)
    trial = False
    if mode is Mode.SHRINK and trials is not None and trials.trial_says_skip(info.path, target):
        mode, outcome, trial = None, Outcome.SKIP_MIN_SAVING, True
    predicted = predict_output_bytes(config, info, size, mode, target) if mode else size
    work = 0.0
    if mode in (Mode.SHRINK, Mode.TRANSCODE):
        dims = capped_dims(info.display_width, info.display_height, config.max_short_edge)
        w, h = dims if dims else (info.display_width, info.display_height)
        work = encode_work(w, h, info.fps or 0.0, info.duration or 0.0)
    return PlanRow(info.path, info, mode, outcome, target, size=size, predicted=predicted,
                   work=work, trial_skip=trial)


def plan(config: RunConfig, probed=None, trials: "Ledger | None" = None) -> list[PlanRow]:
    """plan_file for every file WITHOUT encoding. `probed` is (MediaInfo, size)
    pairs already measured (the GUI's cache); without it the folder is probed."""
    if probed is not None:
        return [plan_file(config, info, size, trials) for info, size in probed]
    return [plan_file(config, info, None, trials)
            for info in probe_many(config, iter_video_files(config))]


# The reference every tier label is quoted at. 24 fps is where the frame-rate curve
# is anchored (model.priced_fps), so a 1080p24 file receives exactly this figure.
TIER_REF = (1920, 1080, 24.0)


def tier_rates(config: RunConfig, tier=None) -> dict:
    """What a tier costs, in Mbps at TIER_REF, per codec and encoder path — THE
    numbers every tier label quotes (About table, Advanced editor, CLI header and
    menu). Priced through file_target_kbps on a reference file, so a label cannot
    disagree with what a run targets (28 Oct: the same tier read 6.3, 4.9 and 6.72
    Mbps H.265 in three places)."""
    tier = tier or config.tier
    w, h, fps = TIER_REF
    ref = MediaInfo(path=Path("reference.mp4"), ok=True, vcodec="h264", width=w, height=h,
                    fps=fps, duration=3600.0)
    def mbps(codec, hw):
        c = with_hardware(replace(config, tier=tier, out_codec=codec, max_short_edge=0),
                          "hw" if hw else None)
        return round(file_target_kbps(c, ref) / 1000.0, 2)
    bpp = config.bpp_for(tier)
    return {"bpp": bpp, "score": round(bpp * 1000),
            "h264": mbps(OutCodec.H264, False),
            "h265_sw": mbps(OutCodec.H265, False), "h265_hw": mbps(OutCodec.H265, True),
            "av1": mbps(OutCodec.AV1, False)}


def resolve_encoder(config: RunConfig) -> RunConfig:
    """`config` with its encoder decided — hardware if this machine has one for the
    codec and the user allows it. Every front end must pass its config through
    here (or with_hardware) before pricing a file: hardware H.265 has its own factor
    and the whole-file gate is hardware-only, so an unresolved config prices a
    different file than the run will make (28 Oct: the CLI dry-run said "shrink"
    for files the run skipped). The probe is cached."""
    return with_hardware(config, encode.select_hw_encoder(config))


def with_hardware(config: RunConfig, hw_encoder: str | None) -> RunConfig:
    """`config` marked for what will really encode it: `hardware` for any hardware
    encoder, `hevc_hardware` for H.265 pricing (see HW_HEVC_SCALE). Idempotent."""
    hw = bool(hw_encoder)
    hevc = hw and config.out_codec is OutCodec.H265
    if config.hardware == hw and config.hevc_hardware == hevc:
        return config
    return replace(config, hardware=hw, hevc_hardware=hevc)


def _whole_file_worth(config: RunConfig, info: MediaInfo, target: int) -> bool:
    """Would a HARDWARE encode at `target` clear the min-saving gate on the WHOLE file?

    The worth gate in decide() compares VIDEO bitrates, but the post-encode size gate
    compares FILES — audio and subtitles included, and copied as they are. Measured
    11 Oct: four films with 1.5-4.4 Mbps of DTS each were encoded (video -27%) and
    thrown away (file -20%, under the 25% bar), twice. Hardware lands on its target
    (HW_LANDING), so this is knowable up front. Software is not gated here: capped CRF
    often lands far below its ceiling, and a prediction would skip files that shrink —
    the trial memory (Ledger.trial_*) covers software instead.
    """
    if not config.hardware or config.forces_software(info.path):
        return True
    # The real file size (what the post-encode gate compares), and the same split
    # of video from audio/subtitles that predict_output_bytes makes. Until 28 Oct
    # this sized the file as container bitrate × duration and allowed every file
    # with no per-stream video bitrate, i.e. nearly every MKV, so the DTS films it
    # exists for still got through when they were MKVs.
    try:
        size = info.path.stat().st_size
    except OSError:
        size = int(info.container_bit_rate / 8.0 * (info.duration or 0.0))
    if size <= 0 or not (info.duration or 0) > 0 or not (info.bit_rate or info.audio_bps):
        return True                          # no length, or cannot split video from the rest: allow
    pred = predict_output_bytes(config, info, size, Mode.SHRINK, int(target * HW_LANDING))
    return pred < size * config.min_saving_ratio


# ── Per-file processing ───────────────────────────────────────────────────────
def process_file(config: RunConfig, ledger: Ledger, hw_encoder: str | None,
                 src_file: Path, progress: ProgressCB | None = None,
                 notify: netmove.NotifyCB | None = None,
                 probed: dict[Path, MediaInfo] | None = None) -> FileResult | None:
    lkey = ledger.key(src_file) if ledger.enabled else ""
    # A file thrown away under a bar that has since moved is not settled: try it again.
    if ledger.enabled and ledger.has(lkey) and not ledger.trial_would_keep(src_file):
        return FileResult(src_file, Outcome.RESUME)

    # Reuse the measurement the estimate already took for this file, if we have it —
    # the run's file walk otherwise re-probes the whole library the user just scanned.
    info = (probed.get(src_file) if probed else None) or probe(src_file, config.ffprobe)
    if not info.ok or not info.vcodec:
        # ffmpeg reads almost every codec, so a probe that fails here usually means a
        # BROKEN or unreadable file, not an exotic-but-valid one — say so, and carry the
        # raw ffprobe error for anyone who opens the file to check.
        return FileResult(src_file, Outcome.SKIP_CODEC,
                          notes=[Note("WARN", f"couldn't read this file — it may be corrupt or "
                                              f"truncated (ffprobe: {info.error or 'no video stream found'})")])

    mode, skip_outcome, target = decide(config, info)
    if skip_outcome is not None:
        r = FileResult(src_file, skip_outcome)
        # DEFER_MODERN is the one outcome that is NOT a settled answer — the file
        # qualified and simply did not fit this run's budget. Recording it would
        # tell every later run it was already dealt with.
        if ledger.enabled and skip_outcome is not Outcome.DEFER_MODERN:
            ledger.add(lkey)
        return r

    assert mode is not None
    container = encode.resolve_container(config, info)
    ext = ".mkv" if container == Container.MKV else ".mp4"
    out = output_path(config, src_file, ext)

    # Remuxing a file into the container it already lives in is a no-op.
    if mode is Mode.REMUX and out == src_file:
        if ledger.enabled:
            ledger.add(lkey)
        return FileResult(src_file, Outcome.SKIP_MODERN)
    if out.exists() and out != src_file:
        r = FileResult(src_file, Outcome.SKIP_EXISTING)
        if ledger.enabled:
            ledger.add(lkey)
        return r

    src_bytes = src_file.stat().st_size
    # Already encoded once, at a target no higher than this, and thrown away for too
    # small a saving: the same encode would come out the same. Skip it, and say when.
    if mode is Mode.SHRINK and ledger.enabled:
        tried = ledger.trial_says_skip(src_file, target)
        if tried:
            pct = round((1 - tried["out"] / tried["src"]) * 100) if tried["src"] else 0
            ledger.add(lkey)
            return FileResult(src_file, Outcome.SKIP_MIN_SAVING, src_bytes=src_bytes,
                              notes=[Note("NOTE", f"encoded on {tried['date']} and only "
                                                  f"{pct}% smaller — not tried again")])
    # Encode to LOCAL scratch, never onto the (possibly network) output volume —
    # ffmpeg writes the output incrementally and streaming those writes over a share
    # is punishing. The finished file is moved to the destination once, below.
    TMPROOT.mkdir(parents=True, exist_ok=True)
    tmp = TMPROOT / f".{out.stem}.{os.getpid()}.{id(src_file) & 0xffff}{ext}"

    # Room check, BEFORE spending the encode. The new file needs its full size on the
    # destination even when it replaces the source in place: it is copied in beside the
    # original and swapped, and the original's bytes are freed only after that. Scratch
    # needs the same while it is being written. A disk that is short waits here with a
    # banner instead of failing this file and every one after it (25 Oct: Beast 8TB at
    # 161 MB free failed each 3.3 GB remux only after it had been written).
    need = space_needed(config, info, src_bytes, mode, target)
    for d in (TMPROOT, out.parent):
        if not netmove.wait_for_space(d, need, notify=notify, give_up=stop_requested):
            return None                           # stopped while waiting: nothing written

    res = encode.run_encode(config, info, mode, src_file, tmp, target, hw_encoder, container, progress)
    if not res.ok:
        tmp.unlink(missing_ok=True)
        # An abort kills ffmpeg mid-encode, so of course it "failed" — but that is
        # the user's own doing, not a fault of the file. Reporting it as an ERROR
        # would put a red row in the report and offer to retry it in software.
        # Drop it instead: nothing was written, and the original is untouched.
        if abort_requested():
            return None
        return FileResult(src_file, Outcome.ERROR,
                          notes=[Note("ERROR", f"encode failed: {res.error}")])

    # Size-safety gate. A shrink must clear the savings bar, less the same margin the
    # convergence gate allows (config.keep_ratio). A transcode (legacy
    # rescue) must at least not INFLATE — we never replace an original with a bigger
    # file, even for compatibility, so a library can't silently grow. A 0.5% buffer
    # allows for the small container/codec overhead a modern encoder adds at a
    # matched bitrate, so a genuine same-size rescue isn't rejected. Both keep the
    # original untouched and drop the temp.
    too_big = (mode is Mode.SHRINK and res.out_bytes > src_bytes * config.keep_ratio) \
        or (mode is Mode.TRANSCODE and res.out_bytes > src_bytes * _TRANSCODE_GROW_TOLERANCE) \
        or (mode is Mode.AUDIO and res.out_bytes >= src_bytes)      # never larger
    # A SOFTWARE shrink that came out smaller but missed the bar is kept for the
    # user's decision instead (Simon, 28 Oct): software was let into the files the
    # ceiling called marginal, and hours of encoding are never thrown away. Never a
    # file that grew: "never make a file worse" still holds, and that one is dropped.
    review = (too_big and mode is Mode.SHRINK and res.out_bytes < src_bytes
              and (hw_encoder is None or config.forces_software(src_file)))
    if too_big and not review:
        tmp.unlink(missing_ok=True)
        r = FileResult(src_file, Outcome.SKIP_MIN_SAVING)
        if ledger.enabled:
            ledger.add(lkey)
            if mode is Mode.SHRINK:
                ledger.trial_add(src_file, target, res.out_bytes, src_bytes)
        return r

    # Validity gate. Placement is about to do the one irreversible thing — overwrite
    # the original in place, or delete it after the new file lands. ffmpeg USUALLY
    # exits non-zero on trouble, but a dropped share mid-write or a codec edge case
    # can leave a truncated/corrupt file behind a clean exit code. So ffprobe the file
    # we just wrote and confirm it is a real, whole video BEFORE anything touches the
    # original: a valid probe, a video stream, and a duration that matches the source
    # (a short duration is the signature of a truncated write). Fail THIS file and drop
    # the corrupt temp; the original is left exactly as it was, and the row is retryable.
    out_probe = probe(tmp, config.ffprobe)
    src_dur = info.duration or 0.0
    truncated = src_dur > 1.0 and (out_probe.duration or 0.0) < src_dur * 0.95
    if not out_probe.ok or not out_probe.vcodec or (out_probe.duration or 0.0) <= 0 or truncated:
        why = (out_probe.error or "no valid video stream") if not (out_probe.ok and out_probe.vcodec) \
            else f"only {out_probe.duration:.0f}s of {src_dur:.0f}s written (truncated)"
        tmp.unlink(missing_ok=True)
        return FileResult(src_file, Outcome.ERROR, src_bytes=src_bytes,
                          notes=[Note("ERROR", f"encoded file failed validation ({why}) "
                                               f"— original left untouched")])

    if review:
        return _keep_for_review(config, ledger, lkey, src_file, out, tmp, ext, res,
                                src_bytes, target, notify)

    # Placement moves the finished temp onto the (often network) output volume. That
    # copy can stall if the share goes unresponsive and then fail late with an OSError
    # (e.g. NFS ETIMEDOUT / Errno 60). That must fail THIS file, not escape and crash
    # the whole worker: an uncaught error here kills the run mid-queue, so "stop after
    # current file" never gets its chance and the UI freezes on the last frame with no
    # completion event. Report it as an ERROR row (retryable) and keep the encoded temp
    # in scratch so nothing that was computed is lost.
    #
    # A disk that fills anyway (the size was a prediction, and other things write to
    # the same disk) waits for room and retries rather than failing. Retrying _place is
    # safe: an original already archived on the first attempt no longer exists at its
    # path, so the retry goes straight to the move; DELETE unlinks only after a move
    # has succeeded.
    enospc_tries = 0
    # The copy onto a network share is minutes for a big file. Report it on the
    # file's own progress row, marked as the copy, so it does not read as a hang.
    copy_to = str(netmove._volume_root(out) or out.parent)
    on_copy = ((lambda frac: progress(src_file.name, frac, {"phase": "copy", "to": copy_to}))
               if progress else None)
    while True:
        try:
            notes = _place(config, src_file, out, tmp, res, notify=notify, on_copy=on_copy)
            break
        except netmove.Aborted:
            # The user aborted while the destination was stuck/waiting. Like an aborted
            # encode, that is the user's own doing, not a failed file: drop it (the temp
            # is left in scratch, the original untouched) rather than logging an ERROR.
            tmp.unlink(missing_ok=True)
            return None
        except OSError as e:
            if e.errno == errno.ENOSPC and tmp.exists():
                want = tmp.stat().st_size + SPACE_HEADROOM
                log.warning("no space for %s on %s — waiting for room", out.name, out.parent)
                have = netmove.free_bytes(out.parent)
                if have is not None and have >= want:
                    # The disk reports room it then refuses to write (a quota, or a
                    # share whose free figure is stale). Waiting would never end and
                    # never show a banner, so after a few tries this file fails.
                    enospc_tries += 1
                    if enospc_tries >= 3:
                        return FileResult(src_file, Outcome.ERROR, src_bytes=src_bytes,
                                          notes=[Note("ERROR", f"{out.parent} is full (it reports "
                                                      f"{have / 1e9:.1f} GB free but refuses the write) "
                                                      f"— original left untouched")])
                    time.sleep(netmove._SPACE_POLL_S)
                    continue
                if netmove.wait_for_space(out.parent, want, notify=notify,
                                          give_up=stop_requested):
                    continue
                tmp.unlink(missing_ok=True)       # stopped: original untouched
                return None
            return FileResult(src_file, Outcome.ERROR, src_bytes=src_bytes,
                              notes=[Note("ERROR", f"could not write output to {out.parent}: {e}")])
    outcome = {Mode.SHRINK: Outcome.SHRINK, Mode.TRANSCODE: Outcome.TRANSCODE,
               Mode.REMUX: Outcome.REMUX, Mode.AUDIO: Outcome.AUDIO_SHRINK}[mode]
    detail = _build_detail(config, info, mode, target, container, ext, src_file, res)
    r = FileResult(src_file, outcome, src_bytes=src_bytes, out_bytes=res.out_bytes,
                   notes=notes, detail=detail)
    if ledger.enabled:
        ledger.add(lkey)
    return r


# ffprobe codec name for the chosen output codec, so the record reads codec→codec.
_OUT_VCODEC = {OutCodec.H264: "h264", OutCodec.H265: "hevc", OutCodec.AV1: "av1"}


def _build_detail(config: RunConfig, info: MediaInfo, mode: Mode, target: int,
                  container: Container, ext: str, src_file: Path,
                  res: EncodeResult) -> FileDetail:
    """Assemble the one structured 'what happened' record from everything the
    per-file path already knows. This is the single place capture happens."""
    dur = info.duration or 0.0
    out_kbps = (res.out_bytes * 8 / 1000.0 / dur) if dur > 0 and res.out_bytes else 0.0
    # bpp from the VIDEO bitrate we aimed for (target for a re-encode, source for a
    # lossless remux), not the size-derived total (which includes audio/subs).
    vid_kbps = float(target) if mode in (Mode.SHRINK, Mode.TRANSCODE) else info.effective_bps / 1000.0
    # The frame we actually wrote. A REMUX is a stream copy, so a frame-size cap
    # cannot apply to it however it is set — only a re-encode can rescale.
    # Reported in DISPLAY orientation throughout, so "2160p→1080p" describes the
    # picture a person watches rather than the axis the file is stored along.
    src_w, src_h = info.display_width, info.display_height
    scaled = None if mode in (Mode.REMUX, Mode.AUDIO) else capped_dims(src_w, src_h, config.max_short_edge)
    out_w, out_h = scaled if scaled else (src_w, src_h)
    # bpp against the OUTPUT frame, or a downscale would report a density the file
    # does not have: the same bitrate over a quarter of the pixels is four times
    # the density, and that is exactly what the reader is being asked to judge.
    out_pixels = out_w * out_h
    bpp = (vid_kbps * 1000.0) / (out_pixels * info.fps) if out_pixels and info.fps else 0.0

    nsub = len(info.subtitles)
    if nsub == 0:
        subs_summary = ""
    elif container == Container.MKV:
        subs_summary = f"kept all {nsub} subtitle track(s)"
    else:
        parts: list[str] = []
        if res.subs_embedded and info.text_subs:
            parts.append(f"{len(info.text_subs)} text sub(s) embedded")
        if res.sidecars_made:
            parts.append(f"{res.sidecars_made} sidecar .srt")
        if info.image_subs:
            parts.append(f"dropped {len(info.image_subs)} image sub(s)")
        subs_summary = "; ".join(parts)

    return FileDetail(
        mode=mode.value,
        src_vcodec=info.vcodec or "",
        out_vcodec="" if mode in (Mode.REMUX, Mode.AUDIO) else _OUT_VCODEC.get(config.out_codec, ""),
        src_ext=src_file.suffix.lower(),
        out_ext=ext,
        container_reason=encode.container_reason(config, info),
        width=src_w, height=src_h,
        out_width=out_w, out_height=out_h, fps=info.fps, duration=dur,
        src_kbps=info.effective_bps / 1000.0, vid_kbps=vid_kbps, out_kbps=out_kbps, bpp=bpp,
        audio_action=res.audio_action,
        subs_summary=subs_summary,
    )


# ── Run ───────────────────────────────────────────────────────────────────────
def run(config: RunConfig, progress: ProgressCB | None = None,
        on_result: ResultCB | None = None,
        files: list[Path] | None = None,
        notify: netmove.NotifyCB | None = None,
        probed: dict[Path, MediaInfo] | None = None) -> list[FileResult]:
    """Process the scan tree (or an explicit `files` list — used to retry just the
    files that failed). Returns one FileResult per file processed."""
    hw_encoder = encode.select_hw_encoder(config)
    config = with_hardware(config, hw_encoder)       # before the ledger: it is in the signature
    ledger = Ledger(config)
    files = list(iter_video_files(config)) if files is None else list(files)
    results: list[FileResult] = []

    # Modern re-encodes are slow enough that they get a per-run budget, and a
    # budget is only worth having if it is spent WELL — so the shortlist is chosen
    # here, up front, across the whole library, rather than first-come as the run
    # walks the tree. It needs a measurement of every file to rank them; the GUI
    # hands us the estimate's probes, and only when it hasn't do we pay for a
    # probe pass (parallel, and it is work process_file would have done anyway).
    # Skipped entirely unless the option is on WITH a budget, so the normal run
    # is untouched.
    if config.reencode_modern and config.modern_max_files > 0 and not config.modern_files:
        # Prefer the estimate's measurements; probe only what they don't cover.
        cache = probed or {}
        measured = [cache[f] for f in files if f in cache]
        if len(measured) < len(files):
            measured = [i for i in probe_many(config, files) if i.ok and i.vcodec]
        rows = [PlanRow(i.path, i, *decide(config, i)) for i in measured]
        config = replace(config, modern_files=pick_modern_shortlist(config, rows))

    # Volumes this run leans on. The source library is READ from here, the resume
    # LEDGER lives on it (<src>/.vtc_processed.log), and an in-place output is written
    # BACK to it — so a dead/stale mount hangs os.stat/open forever with NO error
    # (the ledger's own `except OSError` never fires on a hang). A thread already
    # inside such a syscall can't be killed, but we CAN refuse to START a file until
    # the volume answers a bounded probe: that raises the STUCK banner and honours a
    # stop/abort instead of freezing the run silently (the S02E01 hang, reported anew
    # when a Beast 8TB SMB share dropped mid-run and "Stop after current file" looked
    # dead — the run was wedged in a ledger read on the vanished mount).
    guard_dirs = [config.src]
    if config.output_mode is OutputMode.SEPARATE and config.output_dir:
        guard_dirs.append(config.output_dir)
    _reach_stat = lambda p: netmove._reachable(p, write=False)   # stat-only: cheap, catches a dead mount
    guard_state = {"ok_until": 0.0}                              # don't re-probe a volume just confirmed up

    def _volumes_ready() -> bool:
        # During the fast skip-churn many files pass per second; probing each would be
        # needless network chatter, so a fresh confirmation is trusted for a few seconds.
        # Short enough that a mount dying is still caught within one poll window.
        if time.monotonic() < guard_state["ok_until"]:
            return True
        for d in guard_dirs:
            if not netmove.wait_reachable(d, notify=notify, give_up=stop_requested,
                                          reachable=_reach_stat):
                return False                                     # user stopped while it was unreachable
        guard_state["ok_until"] = time.monotonic() + 3.0
        return True

    # The stop check must live INSIDE the work, not just around submission: with
    # jobs=1 every file is submitted to the pool up front (submitting is instant),
    # so a guard around submit() has nothing left to stop. Checking STOP_FILE at
    # the start of each unit means the in-flight file(s) finish and every remaining
    # queued file returns None immediately -> a true "stop after current file".
    def work(f: Path) -> FileResult | None:
        if stop_requested():
            return None
        if not _volumes_ready():                     # dead/stalled mount: banner raised, stop honoured
            return None
        # A file the user picked out goes to software even on a hardware run:
        # passing no hardware encoder IS the software path (see build_video_args).
        hw = None if config.forces_software(f) else hw_encoder
        # Time every file. Beyond the report, this is the ONLY measurement of how
        # fast this machine really encodes, and every future "about N hours" is
        # built on it — so it is taken here, at the one point every return path
        # from process_file passes through, rather than at any of the dozen inside.
        t0 = time.monotonic()
        netmove.waited_reset()
        try:
            r = process_file(config, ledger, hw, f, progress, notify=notify, probed=probed)
        except Exception as e:  # noqa: BLE001 — one file must never end the whole run
            # An error escaping here used to propagate out of fut.result() below and
            # kill the run loop, leaving the window frozen on its last frame with no
            # report (8 Oct: a source vanished with its share mid-run). Record it as
            # this file's failure instead; the original is untouched, since every
            # destructive step happens after the checks that would have raised.
            log.exception("unexpected error on %s", f)
            r = FileResult(f, Outcome.ERROR,
                           notes=[Note("ERROR", f"unexpected error, original left untouched: {e}")])
        if r is not None:
            r.elapsed_s = time.monotonic() - t0
            r.waited_s = min(r.elapsed_s, netmove.waited_s())
        return r

    with ThreadPoolExecutor(max_workers=max(1, config.jobs)) as pool:
        futures = [pool.submit(work, f) for f in files]
        for fut in futures:
            r = fut.result()
            if r is None:          # skipped because a stop was requested
                continue
            results.append(r)
            if on_result:
                on_result(r)
    return results
