"""pywebview desktop shell — loads the HTML design and drives the real engine.

    pip install pywebview
    python -m vtc.webapp [/path/to/vtc_app_v3.html]

The design HTML stays a self-contained mockup (opening it in a browser runs on
mock data). When it runs *inside* this shell, a small JS bridge is injected that
feature-detects `window.pywebview` and swaps the three mock seams for real engine
calls:

    gate folder-pick   -> Api.pick_folder()  (native dialog + real scan)
    drawEstimate()      -> Api.estimate(answers)  (pipeline.plan math on probed files)
    the run             -> Api.run(answers)   (pipeline.run streamed back per file)

The engine (pipeline/model/config) is untouched and UI-agnostic.
"""

from __future__ import annotations

import atexit
import datetime as _dt
import hashlib
import time as _time
from dataclasses import replace
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import logging
import logging.handlers
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from . import __version__, bench, encode, netmove, pipeline, utilities
from .config import AudioMode, AudioPolicy, Container, Encoder, OutputMode, RunConfig, SourceAction
from .ffprobe import probe
from .model import OutCodec, Tier, capped_dims, target_kbps
from .result import Mode, Outcome
from .winproc import NO_WINDOW, TEXT_UTF8, reconfigure_std_streams


# ── debug log ────────────────────────────────────────────────────────────────
# A packaged app has no console, so everything of interest goes to a rotating-ish
# file the user can hand back when something misbehaves. Path is logged on startup.
log = logging.getLogger("vtc.app")


def _log_path() -> Path:
    if sys.platform == "darwin":
        d = Path.home() / "Library" / "Logs"
    elif os.name == "nt":
        d = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VeryThoughtfulCompression"
    else:
        d = Path.home() / ".local" / "state" / "vtc"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path(tempfile.gettempdir())
    return d / "VeryThoughtfulCompression.log"


def _session_path() -> Path:
    """Where the in-progress run is remembered so a crash / force-quit / reboot mid-run
    can be resumed. Sits next to the log (a persistent dir, NOT temp — it must survive
    a reboot)."""
    return _log_path().with_name("vtc_session.json")


# Set the moment the app starts shutting down (window closed / process exiting). A
# shutdown aborts the run through the same flag the Abort button uses, so the run
# worker cannot tell the two apart from the pipeline alone — and quitting mid-run is
# not "I'm finished with this run". The worker checks this before forgetting the
# resume session.
_APP_CLOSING = threading.Event()

# The one Api instance's probe gate, so _kill_children() (which has no `self`: it
# runs from a bare window event and from atexit) can shut it down on the way out.
# See ProbeGate.shutdown for why that matters.
_PROBE_GATE: "pipeline.ProbeGate | None" = None


def _setup_logging() -> Path:
    path = _log_path()
    if not log.handlers:
        log.setLevel(logging.DEBUG)
        try:
            # Rotating, because this log is the first thing anyone asks for when
            # something goes wrong and it must not have grown into something
            # nobody can open. Three generations keeps the run before last, which
            # is usually where the interesting bit is.
            fh = logging.handlers.RotatingFileHandler(
                path, maxBytes=4_000_000, backupCount=3, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(message)s"))
            log.addHandler(fh)
        except OSError:
            log.addHandler(logging.NullHandler())
    return path


def _install_crash_handlers(log_path: Path) -> None:
    """Capture the ways the app can die that the normal logger misses: uncaught
    exceptions on the main thread and on worker threads, and native faults
    (segfaults / fatal signals) via faulthandler. Without these, a crash just ends
    the log with no reason — which is exactly what we saw."""
    def _main_hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb); return
        log.critical("UNCAUGHT (main thread)", exc_info=(exc_type, exc, tb))
    sys.excepthook = _main_hook

    def _thread_hook(args):
        if issubclass(args.exc_type, SystemExit):
            return
        log.critical("UNCAUGHT (thread %s)", getattr(args.thread, "name", "?"),
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    try:
        threading.excepthook = _thread_hook
    except Exception:  # noqa: BLE001
        pass

    # native faults -> a Python traceback dumped to a sidecar file (kept open)
    try:
        import faulthandler
        fault_path = log_path.with_name("VeryThoughtfulCompression-crash.log")
        global _FAULT_FILE
        _FAULT_FILE = open(fault_path, "a", encoding="utf-8")   # noqa: SIM115 — must stay open
        _FAULT_FILE.write(f"\n=== faulthandler armed ===\n")
        _FAULT_FILE.flush()
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
        log.info("crash handlers installed (faults -> %s)", fault_path)
    except Exception as e:  # noqa: BLE001
        log.warning("faulthandler unavailable: %s", e)


_FAULT_FILE = None


def _log_environment() -> None:
    """Record what the app resolved to. Cheap — no subprocesses, so it cannot
    delay the window (see _log_tools for the part that spawns ffmpeg)."""
    log.info("=== Very Thoughtful Compression starting ===")
    log.info("python %s on %s (%s)", platform.python_version(),
             platform.platform(), platform.machine())
    log.info("frozen=%s  resource_base=%s", bool(getattr(sys, "_MEIPASS", None)), _resource_base())


def _log_tools() -> None:
    """Record the ffmpeg/ffprobe versions and whether hardware encoding is real.

    Five ffmpeg/ffprobe spawns (two -version, one -encoders, two 1-frame test
    encodes). This USED to run before the window was created, so nothing appeared
    on screen until it finished — cheap when the binaries are warm, but on a
    freshly-unzipped bundle every spawn pays macOS's first-exec check on an ~80 MB
    static binary and the app looked hung. It runs on a background thread now; the
    probes are cached, so the page's own hw_capabilities call reuses this work.
    """
    t0 = time.monotonic()
    for label, tool in (("ffmpeg", FFMPEG), ("ffprobe", FFPROBE)):
        ver = "?"
        try:
            ver = subprocess.run([tool, "-version"], capture_output=True, text=True,
                                 timeout=15, **TEXT_UTF8, **NO_WINDOW).stdout.splitlines()[0]
        except Exception as e:  # noqa: BLE001
            ver = f"<could not run: {e}>"
        log.info("%s -> %s  [%s]", label, tool, ver)
    log.info("hardware encoders: %s  (probed in %.2fs)",
             encode.hardware_report(FFMPEG), time.monotonic() - t0)


# ── bundle-aware resource + tool resolution ──────────────────────────────────
# The packaged app (PyInstaller) ships the HTML and a static ffmpeg/ffprobe
# beside the executable; a source / `pip install` run finds the HTML next to
# this module and ffmpeg/ffprobe on PATH. One resolver covers both.
def _resource_base() -> Path:
    base = getattr(sys, "_MEIPASS", None)          # set only inside a frozen app
    return Path(base) if base else Path(__file__).resolve().parent


def _resolve_tool(name: str, env_var: str) -> str:
    """bundled binary -> $ENV override -> PATH -> bare name (dev fallback)."""
    exe = name + (".exe" if os.name == "nt" else "")
    bundled = _resource_base() / exe
    if bundled.exists():
        return str(bundled)
    override = os.environ.get(env_var)
    if override and Path(override).exists():
        return override
    return shutil.which(name) or name


def _bundled_html() -> Path:
    return _resource_base() / "vtc_app_v3.html"


FFMPEG = _resolve_tool("ffmpeg", "FFMPEG_BINARY")
FFPROBE = _resolve_tool("ffprobe", "FFPROBE_BINARY")


def _ffmpeg_version() -> str:
    """Short ffmpeg version for the toolbar readout, e.g. '8.1.2'. Best-effort."""
    try:
        out = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=5,
                             **TEXT_UTF8, **NO_WINDOW).stdout
        m = re.search(r"ffmpeg version (\S+)", out)
        if m:
            return m.group(1).split("-")[0]
    except Exception:  # noqa: BLE001
        pass
    return "?"


# ── preview server: serve generated sample encodes to the webview <video>s ────
# A tiny loopback HTTP server with Range (206) support — WKWebView will not play
# a <video> without it. Rooted at a temp dir the previews are written into.
import functools
import http.server
import socketserver

_preview_dir: Path | None = None
_preview_port: int | None = None


class _RangeHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):  # noqa: N802
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            self.send_error(404)
            return
        size = os.path.getsize(path)
        ctype = self.guess_type(path)
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            try:
                s, e = rng[6:].split("-", 1)
                start = int(s) if s else 0
                end = int(e) if e else size - 1
            except ValueError:
                start, end = 0, size - 1
            start = max(0, start)
            end = min(end, size - 1)
            length = max(0, end - start + 1)
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break
                    remaining -= len(chunk)
        else:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(path, "rb") as f:
                try:
                    shutil.copyfileobj(f, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass


def _part(path: Path) -> Path:
    """Where a preview clip is written before it is complete. Each write gets its
    own file and is renamed into place, so no worker ever reads (or serves) a clip
    another one is still writing."""
    return path.with_name(f".part{uuid.uuid4().hex[:8]}_{path.name}")


def _land_part(part: Path, path: Path, returncode: int) -> None:
    try:
        if returncode == 0 and part.exists() and part.stat().st_size > 0:
            os.replace(part, path)
        else:
            part.unlink(missing_ok=True)
    except OSError:
        pass


# How every preview clip (source and tiers) is written: with NO edit list. A copy cut
# carries one to hide the frames before the cut, and a B-frame encode carries one for
# its reorder delay (VideoToolbox H.265: 2 frames). Players differ on edit lists, so
# each clip's first shown frame differed by the list's length and the wipe sat a
# frame or two off (Simon, 1 Nov; measured: tiers 0.083 s late with the list ignored,
# source 0). Without a list, negative CTS offsets carry the reorder delay, and every
# player and ffmpeg (which encodes the tiers from the source clip) see the same
# frames from 0.
# NOT -avoid_negative_ts make_zero: with no edit list the muxer then delays every
# frame by the reorder delay and stretches only the first back to 0, so each frame
# after the first sat 2-4 frames late (1.7.5; measured on Crown S01E01/E02).
_PREVIEW_MUX = ["-use_editlist", "0", "-movflags", "+faststart+negative_cts_offsets"]


def _keyframe_at_or_before(path: Path, t: float, window: float = 15.0) -> float:
    """Time of the last video keyframe at or before `t` (looking back `window`
    seconds), or `t` itself if none is found — a stream-copy cut there needs no
    mid-frame edit list."""
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-read_intervals", f"{max(0.0, t - window):.3f}%{t + 0.01:.3f}",
             "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            **TEXT_UTF8, **NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return t
    best = None
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                pts = float(parts[0])
            except ValueError:
                continue
            if pts <= t + 1e-6:
                best = pts
    return best if best is not None else t


def _ensure_preview_server() -> tuple[Path, int]:
    global _preview_dir, _preview_port
    if _preview_dir is not None and _preview_port is not None:
        return _preview_dir, _preview_port
    _preview_dir = Path(tempfile.mkdtemp(prefix="vtc_prev_"))
    handler = functools.partial(_RangeHandler, directory=str(_preview_dir))
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    _preview_port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("preview server on 127.0.0.1:%s -> %s", _preview_port, _preview_dir)
    return _preview_dir, _preview_port


# The variations shown side by side: the untouched SOURCE, then each quality tier.
_PREVIEW_PANELS = [
    ("source", "Source", None),
    ("ok", "OK", Tier.OK),
    ("good", "Good", Tier.GOOD),
    ("excellent", "Excellent", Tier.EXCELLENT),
    ("stellar", "Stellar", Tier.STELLAR),
    ("insane", "Insane", Tier.INSANE),
]


# ── mockup answer-index -> engine value (mirrors the M model in the HTML) ─────
_CODECS = [OutCodec.H264, OutCodec.H265, OutCodec.AV1, None]   # 3=VVC, still unsupported
# Default codec for the PREVIEW samples (independent of the chosen OUTPUT codec):
# the mac webview plays H.265, but Windows WebView2 has no HEVC decoder, so preview
# in H.264 there or the tier panels are black. The output codec is unaffected.
_PREVIEW_CODEC = OutCodec.H265 if sys.platform == "darwin" else OutCodec.H264
# The preview file is looked for among this many of the folder's largest files,
# probed one at a time, before the background pass measures the rest. (A file worth
# showing at Excellent/Insane is usually above 7–14 GB: Simon, 27 Oct.)
PREVIEW_SEARCH_MAX = 40
# Below this many lines (720p), a preview sample shows nothing worth comparing:
# the bitrate floor sits above most SD sources, so every tier is the same file.
PREVIEW_MIN_LINES = 720
_TIERS = [Tier.OK, Tier.GOOD, Tier.EXCELLENT, Tier.STELLAR, Tier.INSANE]
# The progress list finds the CURRENT file inside the queue it was given, so a
# truncated queue means everything past the cut-off loses its "processing" row and
# its upcoming files. Ship the whole queue, but in chunks — one evaluate_js call
# carrying 20k filenames is a megabyte-plus string.
_QUEUE_CHUNK = 2000
_QUEUE_MAX = 50_000                     # backstop for an absurd library
_PX_1080P = 1920 * 1080                 # the frame the encoder speeds are quoted at
# ×realtime at 1080p30 when nothing has been measured on this machine (M-series
# hardware 6.0×, libx264/x265 preset medium 0.82×). Only Api.rate_for reads these.
_FALLBACK_SPEED = {"hw": 6.0, "sw": 0.82}
_SAVING = [0.15, 0.25, 0.40]
# Index 3 is "Custom", whose percentage lives in ADV.savingCustom. Keep in step with
# the `saving` question's `opts` order in vtc_app_v3.html.
_SAVING_CUSTOM = 3
_SAVING_MIN, _SAVING_MAX = 1, 90          # percent, the custom box's own bounds


def _min_saving(a: dict, adv: dict) -> float:
    """The minimum saving for this run, as a fraction (0.25 = 25%).

    Custom with no usable number falls back to 25%, the bar the walkthrough
    recommends for H.265 and AV1, rather than to "keep everything".
    """
    idx = int(a.get("saving", 1))
    if idx != _SAVING_CUSTOM:
        return _SAVING[idx]
    try:
        n = float(adv.get("savingCustom") or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return 0.25
    return min(_SAVING_MAX, max(_SAVING_MIN, n)) / 100.0
_ENCODER = [Encoder.HARDWARE, Encoder.SOFTWARE]
# non-MP4 policy: ADV.format -> the four container flags. Convert = to MP4 (remux +
# transcode legacy); Remux = lossless to MP4 only; Shrink-keep = apply the quality
# shrink but keep the source container; Leave = don't touch non-MP4 containers.
#             format          remux, transcode, keep_container, leave_non_mp4
_FORMAT = {
    "convert":     (True,  True,  False, False),
    "remux":       (True,  False, False, False),
    "shrink_keep": (False, False, True,  False),
    "leave":       (False, False, False, True),
}


# FRAME SIZE — the walkthrough's `resize` answer as a cap on the OUTPUT HEIGHT in
# vertical pixels (the "p" in 1080p). Index 5 is "Custom height", whose number
# lives in ADV.resizeCustom. Keep in step with the `resize` question's `opts`
# order in vtc_app_v3.html.
_RESIZE_HEIGHTS = {0: 0, 1: 2160, 2: 1440, 3: 1080, 4: 720}
_RESIZE_CUSTOM = 5
# The UI's own bounds on the custom box, re-applied here: a number that arrives
# from anywhere other than that box (a hand-edited session file, an older build)
# still cannot ask for a 12-pixel-tall library.
_RESIZE_MIN, _RESIZE_MAX = 120, 8192


def _frame_cap(a: dict, adv: dict) -> int:
    """The frame-size cap for this run, or 0 for "leave the frame alone".

    A MISSING `resize` answer is 0, not a default cap: a session saved before the
    question existed — a crash-resume, say — must come back and finish encoding
    the library it started, not silently begin rescaling it halfway through.
    """
    choice = a.get("resize")
    if choice is None:
        return 0
    try:
        idx = int(choice)
    except (TypeError, ValueError):
        return 0
    if idx != _RESIZE_CUSTOM:
        return _RESIZE_HEIGHTS.get(idx, 0)
    try:
        n = int(float(adv.get("resizeCustom") or 0))
    except (TypeError, ValueError):
        return 0
    return min(_RESIZE_MAX, max(_RESIZE_MIN, n)) if n > 0 else 0


def build_config(src: Path, a: dict) -> RunConfig:
    """Map the mockup's `answers` (question id -> chosen index) to a RunConfig."""
    codec = _CODECS[a["codec"]]
    if codec is None:
        raise ValueError("that output codec is not supported by the engine yet")
    adv = a.get("adv") or {}
    remux, transcode, keep_container, leave = _FORMAT.get(adv.get("format"), _FORMAT["convert"])
    dest = a["dest"]  # 0 archive, 1 delete, 2 new folder
    if dest == 2:
        # New folder: use the folder the user picked, else <src>/converted.
        chosen = a.get("outputDir")
        out_dir = Path(chosen) if chosen else src / "converted"
        output_mode, source_action, output_dir = OutputMode.SEPARATE, SourceAction.KEEP, out_dir
    else:
        output_mode, output_dir = OutputMode.INPLACE, None
        source_action = SourceAction.ARCHIVE if dest == 0 else SourceAction.DELETE
    cfg = RunConfig(
        src=src, out_codec=codec, tier=_TIERS[a["quality"]],
        min_saving_ratio=1.0 - _min_saving(a, adv),
        # The AUDIO step: 0 passthrough, 1 convert lossless, 2 convert high-bitrate.
        # Unanswered (an older answers object) keeps passthrough: nothing changes.
        audio_mode=[AudioMode.PASSTHROUGH, AudioMode.LOSSLESS, AudioMode.HIGH][
            max(0, min(2, int(a.get("audio", 0))))],
        remux_to_mp4=remux, compat_transcode=transcode,
        keep_source_container=keep_container, leave_non_mp4=leave,
        encoder=_ENCODER[a["encoder"]],
        output_mode=output_mode, output_dir=output_dir, source_action=source_action,
        ffmpeg=FFMPEG, ffprobe=FFPROBE,
    )
    # Destination sub-options (engine already supports both):
    #  - New folder: mirror the source subfolder tree, or write everything flat.
    #  - Archive: where the replaced originals go (blank = <src>/originals at the root).
    if dest == 2:
        cfg.output_flat = bool(adv.get("outFlat"))
    elif dest == 0:
        archive = adv.get("archiveDir")
        if archive:
            cfg.archive_dir = Path(archive)
    # Files the user ticked for the slow encoder. Sent as resolved paths, so the
    # engine can match them without re-deriving anything.
    picked = a.get("softwareFiles")
    if isinstance(picked, list):
        cfg.software_files = frozenset(str(p) for p in picked if p)
    # Subtitle policy from Advanced settings: language and kind are independent
    # filters (see RunConfig.sub_langs / sub_kinds).
    langs = adv.get("subLangs")
    if isinstance(langs, list):
        cfg.sub_langs = tuple(str(x) for x in langs)
    kinds = adv.get("subKinds")
    if isinstance(kinds, list):
        valid = {"normal", "forced", "hoh"}
        picked = tuple(str(k) for k in kinds if str(k) in valid)
        # All three ticked is the same as no filter; store it as the empty
        # "keep every kind" rather than an explicit list, so the engine's
        # meaning stays obvious in logs and in the ledger.
        cfg.sub_kinds = () if len(picked) == len(valid) else picked
    _apply_advanced(cfg, adv)
    # Frame size LAST, and only when the walkthrough actually asked: the answer is
    # the source of truth, and it overrides the mirrored `resizeHeight` that
    # _apply_advanced just read. That mirror exists solely so the tier previews
    # encode at the frame size the run will produce — the preview worker only ever
    # sees the settings dict, never the walkthrough's answers.
    if "resize" in a:
        cfg.max_short_edge = _frame_cap(a, adv)
    # Hardware H.265 is priced on its own factor; decided here so the estimate, the
    # history signature and the run all agree (the probe is cached).
    return pipeline.resolve_encoder(cfg)


_AUDIO_POLICY = {"passthrough": AudioPolicy.PASSTHROUGH, "aac": AudioPolicy.AAC,
                 "ac3": AudioPolicy.AC3, "flac": AudioPolicy.FLAC}
_CONTAINER = {"auto": Container.AUTO, "mp4": Container.MP4, "mkv": Container.MKV}


def _clear_stop_flags() -> None:
    """Start a run unstopped. BOTH flags must go — a leftover abort flag would make
    the next run drop every file it touched as 'cancelled' without saying why."""
    pipeline.STOP_FILE.unlink(missing_ok=True)
    pipeline.ABORT_FILE.unlink(missing_ok=True)
    encode.clear_abort()


def _apply_advanced(cfg: RunConfig, adv: dict) -> None:
    """Overlay the Advanced Settings modal's tunables onto a base RunConfig.

    Each value is optional and clamped to a sane range — a malformed or missing
    key leaves the engine default untouched. `tol` is entered as a percent over
    target (10 -> 1.10 ratio); everything else maps one-to-one.
    """
    def _num(key, cast, lo, hi):
        v = adv.get(key)
        if v is None or v == "":
            return None
        try:
            return max(lo, min(hi, cast(v)))
        except (TypeError, ValueError):
            return None

    if (v := _num("floor", int, 200, 20000)) is not None:
        cfg.bitrate_floor_kbps = v
    if (v := _num("tol", float, 0.0, 100.0)) is not None:
        cfg.tier_over_tolerance = 1.0 + v / 100.0
    if (v := _num("hevcHd", float, 0.2, 1.0)) is not None:
        cfg.hevc_factor_hd = v
    if (v := _num("hevc4k", float, 0.2, 1.0)) is not None:
        cfg.hevc_factor_4k = v
    if (v := _num("hevc8k", float, 0.2, 1.0)) is not None:
        cfg.hevc_factor_8k = v
    # The AV1 equivalents. These existed on RunConfig and were honoured by the model
    # (pipeline passes config.av1_factors() alongside the HEVC ones) but had no control
    # at either front end — the mirror image of the bug these tests were written for:
    # not a control that reaches nothing, but engine behaviour nobody could reach.
    if (v := _num("av1Hd", float, 0.2, 1.0)) is not None:
        cfg.av1_factor_hd = v
    if (v := _num("av1_4k", float, 0.2, 1.0)) is not None:
        cfg.av1_factor_4k = v
    if (v := _num("av1_8k", float, 0.2, 1.0)) is not None:
        cfg.av1_factor_8k = v
    if (v := _num("abStereo", int, 64, 640)) is not None:
        cfg.audio_bitrate_stereo = v
    if (v := _num("abMulti", int, 128, 1024)) is not None:
        cfg.audio_bitrate_multichannel = v
    if "forceMkvSubs" in adv:
        cfg.mkv_if_text_subs = bool(adv["forceMkvSubs"])
    if (v := _num("jobs", int, 1, 16)) is not None:
        cfg.jobs = v
    if isinstance(adv.get("audio"), str):
        cfg.audio_policy = _AUDIO_POLICY.get(adv["audio"], cfg.audio_policy)
    if isinstance(adv.get("container"), str):
        cfg.container = _CONTAINER.get(adv["container"], cfg.container)
    if "imageSubs" in adv:
        cfg.keep_image_subs = bool(adv["imageSubs"])
    if "keepMkvAudio" in adv:
        cfg.keep_mkv_for_audio = bool(adv["keepMkvAudio"])
    # The AUDIO step's Advanced defaults (Settings → Audio; vtc/audioplan.py).
    if adv.get("audioSurroundCodec") in ("ac3", "eac3", "aac"):
        cfg.audio_surround_codec = adv["audioSurroundCodec"]
    if (v := _num("audioSurroundKbps", int, 192, 1536)) is not None:
        cfg.audio_surround_kbps = v
    if (v := _num("audioStereoKbps", int, 96, 320)) is not None:
        cfg.audio_stereo_kbps = v
    if (v := _num("audioHighKbps", int, 192, 4000)) is not None:
        cfg.audio_high_kbps = v
    if "audioAddStereo" in adv:
        cfg.audio_add_stereo = bool(adv["audioAddStereo"])
    if (v := _num("audioAddStereoKbps", int, 96, 320)) is not None:
        cfg.audio_add_stereo_kbps = v
    if "audioStereoFirst" in adv:
        cfg.audio_stereo_first = bool(adv["audioStereoFirst"])
    if "audioKeep71" in adv:
        cfg.audio_keep_71 = bool(adv["audioKeep71"])
    if "ledger" in adv:
        cfg.ledger_enabled = bool(adv["ledger"])

    # Bloated modern sources. An expert setting, and off unless explicitly turned
    # on: it spends a second lossy generation and hours per file, so it belongs in
    # Settings rather than in the guided flow where it could be armed by accident.
    if "reencodeModern" in adv:
        cfg.reencode_modern = bool(adv["reencodeModern"])
    if (v := _num("modernOver", float, 1.0, 20.0)) is not None:
        cfg.modern_over_tolerance = v
    if (v := _num("modernMax", int, 0, 10000)) is not None:
        cfg.modern_max_files = v
    if isinstance(adv.get("modernCodecs"), list):
        valid = {"hevc", "vp9", "av1"}
        picked = tuple(c for c in (str(x).strip().lower() for x in adv["modernCodecs"])
                       if c in valid)
        # An empty list means "none eligible", which is the same as off — say so
        # plainly rather than silently falling back to the default pair.
        cfg.modern_codecs = picked
        if not picked:
            cfg.reencode_modern = False
    # The frame-size cap mirrored from the walkthrough (see _frame_cap). build_config
    # overrides this from the answer itself; it is read here so the paths that only
    # have the settings dict — the tier previews above all — match the real run.
    if (v := _num("resizeHeight", int, 0, _RESIZE_MAX)) is not None:
        cfg.max_short_edge = v if v >= _RESIZE_MIN else 0

    # Per-tier quality density. Only tiers the user actually retuned are carried
    # across, so an untouched tier keeps its anchored default rather than being
    # pinned to whatever the UI last rounded it to.
    bpp = adv.get("bpp")
    if isinstance(bpp, dict):
        picked: dict[str, float] = {}
        for name, raw in bpp.items():
            try:
                tier = Tier.from_name(str(name))
                val = float(raw)
            except (ValueError, TypeError):
                continue
            val = max(0.005, min(1.0, val))
            if abs(val - tier.bpp) > 1e-9:
                picked[tier.name] = val
        cfg.tier_bpp = picked

    # Ignore rules. Sizes arrive from the UI in MB; the engine works in bytes.
    if (v := _num("ignUnderMb", float, 0.0, 1_000_000.0)) is not None:
        cfg.ignore_under_bytes = int(v * 1e6)
    if (v := _num("ignOverMb", float, 0.0, 1_000_000.0)) is not None:
        cfg.ignore_over_bytes = int(v * 1e6)
    if isinstance(adv.get("ignExts"), list):
        cfg.ignore_exts = tuple(
            str(x).strip().lstrip(".").lower() for x in adv["ignExts"] if str(x).strip())
    if isinstance(adv.get("ignNames"), list):
        cfg.ignore_name_contains = tuple(
            str(x).strip() for x in adv["ignNames"] if str(x).strip())


# ── the JS bridge, injected after the page loads (only takes effect in-shell) ──
_BRIDGE_JS = r"""
(function(){
  if(!window.pywebview || !window.pywebview.api){ return; }   // standalone file: keep mock
  const api = window.pywebview.api;

  // ── the interface reports its own failures ────────────────────────────────
  // Before this, a JavaScript exception was invisible: the window stopped
  // responding, the log ended mid-sentence with nothing wrong in it, and the only
  // evidence was someone saying "it froze". Most of this app's behaviour now
  // lives in the page, so that was the biggest blind spot in the whole
  // diagnostic story. Everything here is defensive — a reporting path that can
  // itself throw would be worse than none.
  const uiLog = (level, msg, detail) => {
    try { api.log_ui(level, String(msg||''), String(detail||'')); } catch(e){}
  };
  window.addEventListener('error', (e)=>{
    try {
      const where = e.filename ? ` (${String(e.filename).split('/').pop()}:${e.lineno}:${e.colno})` : '';
      uiLog('error', (e.message||'script error') + where,
            e.error && e.error.stack ? e.error.stack : '');
    } catch(_){}
  });
  // A rejected promise that nobody catches is the shape most of the async work
  // here fails in — a scan, a fix, a benchmark — and it never reaches onerror.
  window.addEventListener('unhandledrejection', (e)=>{
    try {
      const r = e.reason;
      uiLog('error', 'unhandled promise rejection: ' + ((r && r.message) || r),
            (r && r.stack) || '');
    } catch(_){}
  });
  // console.error too: the page uses it for conditions it has already handled but
  // that are still worth seeing in a log when someone reports odd behaviour.
  try {
    const ce = console.error.bind(console);
    console.error = function(){
      try { uiLog('warn', Array.from(arguments).map(String).join(' ')); } catch(_){}
      return ce.apply(console, arguments);
    };
  } catch(e){}
  uiLog('info', 'interface ready');

  // Restore the user's saved Advanced settings on launch (they persist to disk, so
  // they survive quitting the app and reinstalling it).
  try {
    Promise.resolve(api.saved_adv && api.saved_adv()).then(saved=>{
      if(saved && window.__vtcApplySavedAdv) window.__vtcApplySavedAdv(saved);
    }).catch(()=>{});
  } catch(e){}

  // Check the machine's real hardware ability ON LOAD and make the ENCODER
  // question tell the truth — disable Hardware if nothing works here, else name
  // the actual encoder (videotoolbox / nvenc / qsv / amf).
  // Tier labels: the engine's figures from the start (tierNums / pipeline.tier_rates).
  try { if(typeof tierSummaryRefresh==='function') tierSummaryRefresh(); } catch(e){}
  api.hw_capabilities().then(cap=>{
    window.__vtcHW = cap;
    // Toolbar readout: real ffmpeg version + real hardware encoder for this machine.
    // The readout states what the PROBE found, per codec — not a guess and not a
    // single family name. AV1 belongs here now, and it is the case that breaks the
    // old one-family assumption: a PC can perfectly well have Intel QuickSync for
    // H.264/H.265 and an NVIDIA card doing AV1, so the families are collected per
    // codec and only collapsed into one name when they genuinely all agree.
    const famMap = {videotoolbox:'VideoToolbox', nvenc:'NVENC', qsv:'QuickSync', amf:'AMF'};
    const famOf = (e)=>{ for(const k in famMap){ if(e && e.indexOf(k)>=0) return famMap[k]; } return e ? 'hardware' : ''; };
    const hwList = [['H.264', cap&&cap.h264], ['H.265', cap&&cap.h265], ['AV1', cap&&cap.av1]]
                     .filter(x=>x[1]);
    const fams = [...new Set(hwList.map(x=>famOf(x[1])))];
    const hwCodecs = hwList.map(x=>x[0]).join(' ');
    const fam = fams.length === 1 ? fams[0] : '';
    // Mixed families: name each, because "VideoToolbox H.264 H.265 AV1" would be a
    // lie about which chip is doing what.
    const hwText = fam ? `<b>${fam}</b> ${hwCodecs}`
                       : hwList.map(x=>`${x[0]} <b>${famOf(x[1])}</b>`).join(' · ');
    // Software: ffmpeg always brings x264/x265, but SVT-AV1 is a build option and
    // can genuinely be missing — the one software gap worth stating.
    const softText = `<b>ffmpeg ${(cap&&cap.ffmpeg_version)||'?'}</b>`
                   + (cap && cap.av1_software === false ? ' <span class="cap-sep">· no AV1</span>' : '');
    // The version is written into the HTML for the standalone mock; in the app it
    // comes from the package, so the two can never disagree.
    if(cap && cap.file_manager) window.__vtcFileMgr = cap.file_manager;   // "Finder"/"Explorer"/"Files"
    if(cap && cap.app_version){
      const pv = document.querySelector('.pv-ver'); if(pv) pv.textContent = 'v'+cap.app_version;
      const av = document.querySelector('.about-ver');
      if(av) av.textContent = av.textContent.replace(/Version [\d.]+/, 'Version '+cap.app_version);
    }
    const rv = document.getElementById('rig-v');
    // `available` covers H.264/H.265 only; a machine with ONLY hardware AV1 still
    // has hardware worth naming, so the readout keys off what was actually found.
    if(rv) rv.innerHTML = `Soft ${softText} · `
      + (hwList.length ? `Hard ${hwText}` : `no hardware encoder`);
    // Where HEVC won't play in the webview (Windows), default previews to H.264.
    if(cap && cap.preview_codec === 'h264' && typeof pvCodec!=='undefined'){
      try { pvCodec='h264'; document.querySelectorAll('#pv-codec button').forEach(b=>b.classList.toggle('on', b.dataset.c==='h264')); } catch(e){}
    }
    const q = (typeof M!=='undefined') && M.find(x=>x.id==='encoder');
    if(!q) return;
    if(!cap || !cap.available){
      q.opts[0].disabled = true;
      q.opts[0].tag = 'not available on this machine';
      q.sub = 'No working hardware encoder was detected on this machine, so software is the only option here.';
    } else {
      const name = (cap.h265 || cap.h264 || 'hardware').replace(/_/g,' ');
      q.opts[0].tag = name + ' · default';
      q.sub = 'A working hardware encoder (' + name + ') was detected on this machine, so you get the choice.';
    }
    if(typeof step!=='undefined' && M[step] && M[step].id==='encoder' && typeof render==='function') render();
  }).catch(()=>{});

  // Real mode has no "recent folders": Start goes straight to the native picker.
  try { FOLDERS.length = 0; } catch(e){}
  document.getElementById('picks').innerHTML =
    '<button class="pick" data-f="-1"><b>Browse…</b><span>choose a media folder</span></button>';
  document.getElementById('start').onclick = ()=> pickFolder(-1);

  // Folder pick -> native dialog returns the PATH instantly; the count runs in the
  // background so the deck flips to a "Scanning…" state right away instead of the
  // gate button sitting frozen. __vtcScanDone fills in the real totals.
  window.pickFolder = async ()=>{
    const s = await api.pick_folder();
    if(!s) return;                                  // cancelled
    SRC = { k:s.k, files:0, tb:0, nonmp4:0, scanning:true };
    document.getElementById('src-v').textContent = SRC.k;
    document.getElementById('readout').classList.add('slid');
    document.getElementById('unit').classList.remove('off');
    document.getElementById('unit').classList.add('on');
    render(); setTimeout(paintCorpse, 80);
  };
  window.__vtcScanDone = (info)=>{                   // library counted
    if(!SRC || SRC.k !== info.k) return;             // a newer pick superseded it
    SRC.files = info.files; SRC.tb = info.tb; SRC.nonmp4 = info.nonmp4; SRC.scanning = false;
    SRC.ignored = info.ignored || 0;                 // removed by the user's ignore rules
    drawEstimate();
    if(window.maybeAskCompat) maybeAskCompat();       // ask the non-MP4 policy, now that we know
    if(window.maybeAskModern) maybeAskModern();       // …and how much of the bloated-modern
                                                      // queue to take on, now that we can count it
  };
  document.querySelectorAll('#picks .pick').forEach(b=> b.onclick = ()=> pickFolder(+b.dataset.f));

  // The brow "SOURCE" control changes the folder. In real mode that's one native
  // dialog — go straight to it instead of first revealing a one-item "Browse…" list.
  var srcBtn = document.getElementById('src');
  if(srcBtn) srcBtn.onclick = ()=> pickFolder(-1);

  // Estimate -> real per-file plan math (measured once files are probed).
  const baseEstimate = window.drawEstimate;
  window.drawEstimate = ()=>{
    if(!SRC) return;
    if(SRC.scanning){                                // count not in yet
      // ONE animated status (no stale "Choose a folder", no orange "—" on the right).
      document.getElementById('now-v').innerHTML = '<span class="ba-busy">Counting your library…</span>';
      document.getElementById('now-n').textContent = '';
      document.getElementById('est').innerHTML = '<span class="ba-busy" style="font-size:.7em">·&#8202;·&#8202;·</span>';
      const ed = document.getElementById('est-d'); if(ed) ed.textContent = '';
      const en = document.getElementById('est-n'); if(en) en.textContent = '';
      gateStart();                                   // still gate Start on the answers so far
      return;
    }
    // Until the estimate lands, show the folder total; the estimate then narrows the
    // headline to the files ACTUALLY worked on (see below).
    document.getElementById('now-v').innerHTML = tbHTML(SRC.tb);
    document.getElementById('now-n').textContent = `${SRC.files.toLocaleString()} files`
      + (SRC.ignored ? ` · ${SRC.ignored.toLocaleString()} ignored by your rules` : '');
    if(answers.codec === undefined){ return baseEstimate(); }   // not enough set yet
    // The real app never shows the standalone mock's MODELLED estimate: it is built on an
    // assumed library (a fixed skip share, a typical 0.16 bpp source) and once read
    // "852 to be re-encoded · −0%" over a folder still being measured on a slow share.
    // Measured or absent: "probing" is the measuring state; any other error says so.
    const noProjection = (why)=>{
      document.getElementById('est').innerHTML = '—<span>TB</span>';
      document.getElementById('est-d').textContent = '';
      document.getElementById('est-n').textContent = why ? `No projection: ${why}` : 'No projection yet.';
      gateStart();
    };
    api.estimate(Object.assign({adv: window.ADV||{}, outputDir: window.__outputDir||''}, answers)).then(e=>{
      window.__vtcLastEst = e;                       // the AUDIO step's table reads it
      try { if(typeof renderAudioExtra==='function') renderAudioExtra(); } catch(_e){}
      if(!e){ return noProjection(''); }
      if(e.error === 'probing'){ e = { measured: false }; }
      else if(e.error){ return noProjection(e.error); }
      window.__lastEst = e;
      // Headline = the worked cohort, not the whole folder (files left alone weigh the
      // same before and after, so counting them just dilutes the saving). AND no
      // projected number until the library is actually measured — an unfinished probe
      // shouldn't advertise a saving it hasn't confirmed.
      if(e.measured){
        const workNow = e.work_bytes || 0, workOut = e.work_out_bytes || 0;
        document.getElementById('now-v').innerHTML = tbHTML(workNow / 1e12);
        document.getElementById('now-n').textContent =
          `${e.work_files.toLocaleString()} of ${SRC.files.toLocaleString()} files to re-encode · ${tbStr(SRC.tb)} folder`
          + (SRC.ignored ? ` · ${SRC.ignored.toLocaleString()} ignored` : '');
        document.getElementById('est').innerHTML = tbHTML(workOut / 1e12);
        document.getElementById('est-d').textContent = `−${e.work_saved_pct}% · ${bytesStr(e.work_saved_bytes)} back`;
        document.getElementById('est-n').textContent =
          `${e.work_files.toLocaleString()} to be re-encoded · ${e.skipped.toLocaleString()} already at tier, left alone. Measured.`;
      } else {
        document.getElementById('now-v').innerHTML = tbHTML(SRC.tb);
        document.getElementById('now-n').textContent =
          `${SRC.files.toLocaleString()} files · measuring which to re-encode`;
        document.getElementById('est').innerHTML = '<span class="ba-busy" style="font-size:.6em">Working…</span>';
        document.getElementById('est-d').textContent = '';
        document.getElementById('est-n').textContent = 'Reading each file — no projection until it is measured.';
      }
      gateStart();
    }).catch(()=>noProjection(''));
    gateStart();
  };
  window.__vtcProbeProgress = (done)=> {                 // refine estimate as files are probed
    window.__vtcProbed = done;                          // ...and let the confirm screen show its working
    if(SRC) drawEstimate();
    if(window.confirmProbeTick) confirmProbeTick();
  };
  window.__vtcProbesReady = ()=> { if(SRC) drawEstimate(); };   // final: fully measured

  // Run -> real pipeline.run streamed back per file, with LIVE progress, then the report.
  const acc = [];
  window.__vtcRunStart = (total, est, files)=> pgStart(total, est, files);   // engine: run begins
  window.__vtcQueueMore = (files)=> pgQueueMore(files);                       // engine: rest of the queue
  window.__vtcETA = (sec)=> pgSetETA(sec);                                    // engine: work-based ETA
  window.__vtcEncodeProgress = (name, frac, stats)=> pgFile(name, frac, stats);  // current file
  window.__vtcStop = ()=> { try { api.stop_run(); } catch(e){} };        // Stop button
  window.__vtcAbort = ()=> { try { api.abort_run(); } catch(e){} };      // Stop NOW button
  window.__vtcRegenPreviews = (codec, start, encoder)=> { try { api.regenerate_previews(codec||'h265', start, encoder||null); } catch(e){} };
  window.__vtcRetryFailed = ()=> {
    // Retry MERGES into the existing report: the retried files are updated in place and
    // every other file (the hundreds already done) stays. Show the working screen at
    // once, but do NOT wipe the report — losing that record was the bug.
    window.__vtcRetrying = true;
    try { pgStart(0, 0); } catch(e){}
    try { api.retry_failed_software(); } catch(e){}
  };
  window.__vtcReveal = (p)=> { try { api.reveal_in_finder(p); } catch(e){} };
  window.__vtcReview = (p, keep)=> api.review_decide(p, keep);   // Keep new / Keep original   // show a file in Finder/Explorer
  window.__vtcTrash = (paths)=> { try { return Promise.resolve(api.move_to_trash(paths)); } catch(e){ return Promise.resolve({results:[],trashed:0,no_trash:0,failed:0}); } };
  window.__vtcDeleteForever = (paths)=> { try { return Promise.resolve(api.delete_permanently(paths)); } catch(e){ return Promise.resolve({deleted:0,failed:[]}); } };
  // Two-phase save: ask for the path FIRST (nothing but a filename crosses the
  // bridge, so the native dialog opens immediately), then build the log text and
  // ship it. Passing a builder means a huge report isn't assembled at all if the
  // user cancels. A plain string still works.
  window.__vtcSaveLog = (build)=> {
    try {
      Promise.resolve(api.pick_save_path('vtc-run-report.txt')).then(r=>{
        if(!r || !r.path) return;                                  // cancelled
        api.write_text_file(r.path, typeof build==='function' ? build() : String(build));
      });
    } catch(e){}
  };
  window.__vtcOnResult = (r)=>{                                          // r: {name,t,d,sev,work}
    if(window.__vtcRetrying){
      const i = r.path ? acc.findIndex(x=>x.path===r.path) : -1;   // update the retried row in place
      if(i>=0) acc[i]=r; else acc.push(r);
    } else {
      acc.push(r);                                   // every file lands in the report
    }
    // ...but only the files being WORKED ON move the progress bar. The rest are
    // instant skips; counting them made the bar race to 90% and then crawl.
    if(r.work !== false) pgDone1({ f:r.name, t:r.t, sev:r.sev, problem:r.problem, detail:r.detail });
    else if(PG && PG.flight && PG.flight[r.name] !== undefined){
      // Not counted, but it was in flight: take it off the strip, or its row says
      // "processing" for the rest of the run.
      delete PG.flight[r.name]; delete PG.stats[r.name]; if(PG.copy) delete PG.copy[r.name];
      PG.tags[r.name] = {t:r.t, sev:r.sev, star:false, detail:r.detail||r.d||''};
      pgRenderList();
    }
  };
  window.__vtcOnDone = (summary)=>{
    pgFinish();
    const rows = acc.map(r=>({ f:r.name, path:r.path||'', t:r.t, d:r.d, sev:r.sev,
                               detail:r.detail||'', problem:!!r.problem, sbytes:r.sbytes||0, obytes:r.obytes||0 }));
    // A retry's backend summary counts ONLY the retried files, so recompute the totals
    // from the FULL merged report — otherwise the headline collapses to "5 processed"
    // and the whole run's record looks lost.
    let done, skip, fail, failedRetryable, tb;
    if(window.__vtcRetrying){
      done = rows.filter(r=>r.t==='ok').length;
      skip = rows.filter(r=>r.t==='skip').length;
      fail = rows.filter(r=>r.t==='fail').length;
      failedRetryable = rows.filter(r=>r.t==='fail' && r.sev==='err').length;
      tb = rows.filter(r=>r.t==='ok').reduce((s,x)=>s+Math.max(0,(x.sbytes||0)-(x.obytes||0)),0)/1e12;
      window.__vtcRetrying = false;
    } else {
      done=summary.done; skip=summary.skip; fail=summary.fail;
      failedRetryable=summary.failed_retryable||0; tb=summary.tb;
    }
    RUN = { rows, done, skip, fail, failedRetryable, tb, mins: summary.mins, stopped: !!summary.stopped,
            crashed: summary.crashed || '' };
    // A new report is a clean slate for the trash controls — clear any stale banner
    // and disarm the bulk button.
    try { trashStatus = null; trashArmed = false; } catch(e) {}
    drawReport(); openSheet('#report-sheet');
  };
  window.runNow = ()=>{
    shutSheet('#confirm-sheet');
    acc.length = 0;
    pgStart(0, 0);               // show the working screen IMMEDIATELY — scanning a big
                                 // library can take a moment, and a blank pause looks broken
    api.run(Object.assign({adv: window.ADV||{}, outputDir: window.__outputDir||'',
                           softwareFiles: window.__softwareFiles||[]}, answers));
  };
  // "New folder" destination: let the user pick where outputs go. Returns the dir
  // (or '' if cancelled — build_config then falls back to <src>/converted).
  window.__pickOutputDir = async ()=>{
    try { const d = await api.pick_output_folder(); if(d && d.dir){ window.__outputDir = d.dir; return d.dir; } }
    catch(e){}
    return window.__outputDir || '';
  };

  // ── Network-volume banner ───────────────────────────────────────────────────
  // The output library is often a network share. When placing a finished file the
  // engine tells us if that share goes missing or stalls (__vtcVolumeStuck) and when
  // it returns (__vtcVolumeBack). Surface it loudly: a stalled move is the one thing
  // that can make a healthy run look frozen. The run continues on its own the moment
  // the share is back — the user just has to reconnect it.
  function volBanner(){
    let el = document.getElementById('vtc-volbar');
    if(!el){
      el = document.createElement('div');
      el.id = 'vtc-volbar';
      el.style.cssText = 'position:fixed;left:0;right:0;top:0;z-index:99999;'
        + 'font:600 14px/1.4 system-ui,-apple-system,sans-serif;padding:11px 18px;'
        + 'text-align:center;color:#1a1200;box-shadow:0 2px 10px rgba(0,0,0,.35);'
        + 'transition:transform .2s ease;transform:translateY(-100%)';
      document.body.appendChild(el);
    }
    return el;
  }
  window.__vtcVolumeStuck = (path)=>{
    const el = volBanner();
    const name = String(path||'the output volume').replace(/\/+$/,'').split('/').pop() || path;
    el.style.background = 'linear-gradient(#ffd257,#f4b41a)';
    el.innerHTML = '⚠️ The output volume <b>'+name+'</b> appears missing or stuck — '
      + 'reconnect it and the run will continue on its own. '
      + '<span style="opacity:.7">(or use Stop now to give up)</span>';
    el.style.transform = 'translateY(0)';
    clearTimeout(el._hideT);
  };
  window.__vtcVolumeBack = (path)=>{
    const el = volBanner();
    el.style.background = 'linear-gradient(#b8f0c0,#7fd897)';
    el.innerHTML = '✓ Output volume reconnected — continuing…';
    el.style.transform = 'translateY(0)';
    clearTimeout(el._hideT);
    el._hideT = setTimeout(()=>{ el.style.transform = 'translateY(-100%)'; }, 3200);
  };

  // A volume too full for the next file. The run waits rather than failing every
  // file in turn; freeing space lets it continue on its own.
  window.__vtcVolumeFull = (path, d)=>{
    const el = volBanner();
    const name = (d&&d.name) || String(path||'the output volume').replace(/\/+$/,'').split('/').pop() || path;
    const gb = b => (Number(b||0)/1e9).toFixed(1)+' GB';
    el.style.background = 'linear-gradient(#ffd257,#f4b41a)';
    el.innerHTML = '⚠️ <b>'+name+'</b> is full — '+gb(d&&d.free)+' free, the next file needs '
      + gb(d&&d.need)+'. Paused: free up space and the run continues on its own. '
      + '<span style="opacity:.7">(or use Stop now — this file’s original is untouched)</span>';
    el.style.transform = 'translateY(0)';
    clearTimeout(el._hideT);
  };
  window.__vtcVolumeRoom = ()=>{
    const el = volBanner();
    el.style.background = 'linear-gradient(#b8f0c0,#7fd897)';
    el.innerHTML = '✓ Space freed — continuing…';
    el.style.transform = 'translateY(0)';
    clearTimeout(el._hideT);
    el._hideT = setTimeout(()=>{ el.style.transform = 'translateY(-100%)'; }, 3200);
  };

  // ── Resume an interrupted run ────────────────────────────────────────────────
  // If a previous run was cut off mid-flight (crash / force-quit / reboot — e.g. the
  // only way out of a fully-hung network move), offer to continue it. The ledger makes
  // resume cheap: it re-runs the same settings and every already-done file is skipped
  // instantly, so only the interrupted file (and the rest of the queue) is processed.
  function askResume(src){
    const wrap = document.createElement('div');
    wrap.style.cssText = 'position:fixed;inset:0;z-index:99998;display:flex;'
      + 'align-items:center;justify-content:center;background:rgba(0,0,0,.55)';
    const name = String(src).replace(/\/+$/,'').split('/').pop() || src;
    wrap.innerHTML =
      '<div style="max-width:460px;background:#1c1c22;color:#eee;border:1px solid #333;'
      + 'border-radius:14px;padding:26px 26px 20px;font:14px/1.5 system-ui,sans-serif;'
      + 'box-shadow:0 18px 60px rgba(0,0,0,.6)">'
      + '<div style="font-size:17px;font-weight:700;margin-bottom:8px">Continue previous run?</div>'
      + '<div style="opacity:.85">A run over <b>'+name+'</b> didn’t finish last time. '
      + 'Resume it? Files already done are skipped — it picks up where it stopped.</div>'
      + '<div style="opacity:.55;font-size:12px;margin:6px 0 18px">'+String(src)+'</div>'
      + '<div style="display:flex;gap:10px;justify-content:flex-end">'
      + '<button id="vtc-res-no" style="padding:9px 16px;border-radius:9px;border:1px solid #444;'
      + 'background:#26262d;color:#ddd;font-weight:600;cursor:pointer">Not now</button>'
      + '<button id="vtc-res-yes" style="padding:9px 16px;border-radius:9px;border:0;'
      + 'background:#f4b41a;color:#1a1200;font-weight:700;cursor:pointer">Resume</button>'
      + '</div></div>';
    document.body.appendChild(wrap);
    wrap.querySelector('#vtc-res-no').onclick = ()=>{
      try { api.discard_session(); } catch(e){}
      wrap.remove();
    };
    wrap.querySelector('#vtc-res-yes').onclick = ()=>{
      wrap.remove();
      try { pgStart(0, 0); } catch(e){}          // flip to the working screen at once
      try { api.resume_session(); } catch(e){}
    };
  }
  try {
    Promise.resolve(api.pending_session()).then(r=>{ if(r && r.src) askResume(r.src); }).catch(()=>{});
  } catch(e){}
})();
"""


def _settings_path() -> Path:
    """Where the Advanced settings persist between runs AND app updates — deliberately
    OUTSIDE the app bundle, so rebuilding/reinstalling the app never erases them."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "VeryThoughtfulCompression"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home()) / "VeryThoughtfulCompression"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "vtc"
    return base / "settings.json"


class _NoVolumeTrash(Exception):
    """The file's volume has no system Trash (common on SMB/NAS mounts). Such a file
    CANNOT be trashed recoverably — the only way to remove it is a permanent delete,
    so the UI asks the user before doing that (exactly like Finder on a network drive)."""


def _looks_like_no_volume_trash(msg: str) -> bool:
    # macOS: "…because the volume "X" doesn't have one." The system message uses a
    # TYPOGRAPHIC apostrophe (U+2019) in "doesn't", so normalise curly quotes to ASCII
    # before matching — otherwise a plain "doesn't have" test silently misses it and the
    # network-drive delete prompt never fires. "have one" is the apostrophe-free tail and
    # a reliable catch on its own (this only runs after a trash attempt already failed).
    m = (msg or "").lower().replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    return ("doesn't have" in m or "does not have" in m or "have one" in m
            or "no trash" in m or "trash is unavailable" in m or "unsupported" in m
            or ("no such" in m and "trash" in m))


def _win_is_recyclable(p: Path) -> bool:
    """True only for a FIXED local drive, where the Recycle Bin is real and recoverable.
    Network (UNC / mapped) and removable drives have no dependable Recycle Bin, so those
    are treated as 'no trash' and routed to the app's explicit delete prompt instead of
    being silently permanent-deleted by SHFileOperation."""
    import ctypes  # noqa: PLC0415
    s = os.fspath(p)
    if s.startswith("\\\\") or s.startswith("//"):
        return False                                   # UNC network path — no Recycle Bin
    drive = os.path.splitdrive(os.path.abspath(s))[0]  # e.g. "C:"
    if not drive:
        return False
    DRIVE_FIXED = 3
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_FIXED
    except Exception:  # noqa: BLE001 — if we can't tell, don't risk a silent hard delete
        return False


def _os_trash(p: Path) -> None:
    """Move one file to the OS Trash / Recycle Bin (recoverable). Native per platform —
    no third-party dependency (the app is deliberately dependency-free). Raises on
    failure so the caller can report which files couldn't be trashed; raises
    _NoVolumeTrash when the volume simply has no Trash (SMB/NAS)."""
    if sys.platform == "darwin":
        try:
            # pyobjc's Foundation is bundled in the built app (the window uses AppKit).
            # NSFileManager moves to the user's Trash with no Finder-automation prompt.
            from Foundation import NSURL, NSFileManager  # noqa: PLC0415
            url = NSURL.fileURLWithPath_(str(p))
            ok, _res, err = NSFileManager.defaultManager()\
                .trashItemAtURL_resultingItemURL_error_(url, None, None)
            if not ok:
                msg = str(err.localizedDescription()) if err else "trashItemAtURL failed"
                raise (_NoVolumeTrash if _looks_like_no_volume_trash(msg) else OSError)(msg)
        except ImportError:
            # No pyobjc (e.g. a bare dev venv) — fall back to Finder via osascript,
            # which also moves the file to the Trash, recoverably.
            script = ('tell application "Finder" to delete '
                      f'(POSIX file {json.dumps(str(p))} as alias)')
            r = subprocess.run(["osascript", "-e", script],
                               capture_output=True, text=True, **NO_WINDOW)
            if r.returncode != 0:
                msg = (r.stderr or "osascript trash failed").strip()
                raise (_NoVolumeTrash if _looks_like_no_volume_trash(msg) else OSError)(msg)
    elif os.name == "nt":
        # The Recycle Bin only exists on a FIXED local drive. On a network (UNC/mapped)
        # or removable drive there is none, and SHFileOperation with FOF_NOCONFIRMATION
        # would SILENTLY permanent-delete — exactly the thing we must never do without
        # asking. So route those to _NoVolumeTrash, and the app prompts first (same as
        # macOS on an SMB share). Only a genuine fixed drive gets the recycle path.
        if not _win_is_recyclable(p):
            raise _NoVolumeTrash("this drive has no Recycle Bin")
        # SHFileOperationW with FOF_ALLOWUNDO sends to the Recycle Bin (recoverable).
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        class _SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                        ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        FO_DELETE = 3
        FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 0x40, 0x10, 0x04, 0x400
        op = _SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = str(p) + "\0\0"                          # pFrom is double-null-terminated
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0:
            raise OSError(f"SHFileOperation failed (code {rc})")
    else:
        r = subprocess.run(["gio", "trash", str(p)], capture_output=True,
                           text=True, **NO_WINDOW)
        if r.returncode != 0:
            msg = (r.stderr or "gio trash failed").strip()
            raise (_NoVolumeTrash if _looks_like_no_volume_trash(msg) else OSError)(msg)


def _load_settings() -> dict:
    try:
        p = _settings_path()
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001 — bad/absent settings must never block launch
        log.warning("could not read saved settings: %s", e)
    return {}


def _save_settings(adv: dict) -> None:
    try:
        p = _settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(adv or {}, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("could not save settings: %s", e)


# ── how fast this machine encodes ─────────────────────────────────────────────
# Predicting "about 46 hours" is only worth saying if the number came from
# somewhere real, so it is MEASURED rather than assumed: every run reports what it
# managed, in output pixel-frames per second of wall clock (see
# pipeline.encode_work for why that unit and not "minutes of video").
#
# Rates are kept per hardware/software path and per output codec, because those
# differ by an order of magnitude and averaging them would make every estimate
# wrong. A machine that has never encoded anything has no rate, and the app says
# so plainly instead of inventing one.
_RATES_KEY = "encodeRates"          # measured by real runs — trusted first
_BENCH_KEY = "benchRates"           # measured by the benchmark, on real library files
_SAMPLE_RATES_KEY = "sampleRates"   # measured by a 5s preview clip — rough, labelled
_BENCH_META = "benchmark"           # when it ran, on what, and what it found

# Keys the ENGINE owns. They live in the same settings file as the user's
# preferences, but they are MEASUREMENTS, not settings: the UI displays them and
# never edits them. They are therefore taken from our own state on every save and
# never from the incoming payload — otherwise a UI that simply doesn't know about
# them (an older build, a partial push) silently deletes an hour of benchmarking
# the first time someone nudges a checkbox.
_REMUX_RATES_KEY = "remuxRates"    # source bytes per second a remux managed, per route
_ENGINE_OWNED = (_RATES_KEY, _BENCH_KEY, _SAMPLE_RATES_KEY, _BENCH_META, _REMUX_RATES_KEY)


def _rate_key(config: RunConfig, hw: bool) -> str:
    """Rates are per hardware/software path, per codec, AND per parallelism.

    The first two differ by an order of magnitude. The third matters because the
    rate is measured PER STREAM (from each file's own wall time): four encodes at
    once contend for the same silicon, so each one is slower than it would be
    alone. A rate learned at jobs=1 would make a jobs=4 run look four times
    faster than it is. Keying on it means a measurement is only ever reused for
    the concurrency it was taken at.
    """
    return f"{'hw' if hw else 'sw'}|{config.out_codec.value}|j{max(1, config.jobs)}"


def _utility_row(rep, tool: str) -> dict:
    """One scanned file, in the shape the Utilities list renders.

    `needs`/`detail`/`fix` rather than a raw fault list: the UI shows one line per
    file and the user picks an action, so the engine states the verdict plainly
    instead of making the front end reason about severity.
    """
    detail = "; ".join(f.detail for f in rep.faults)
    if not detail:
        detail = "already faststart" if tool == "faststart" else "no faults found"
    if tool == "faststart" and rep.faststart is None:
        detail = "not a container whose index position can be read"
    fix = rep.fix
    return {
        "f": rep.path.name, "path": str(rep.path),
        "size": round(rep.size / 1e6, 1), "ext": rep.path.suffix.lstrip("."),
        "needs": rep.needs, "detail": detail,
        "kind": (rep.faults[0].kind if rep.faults else ""),
        "fix": fix,
        # Only files that are genuinely past saving get offered to the bin. The UI
        # hands these to the EXISTING move_to_trash flow, which is recoverable and
        # already knows that a share with no Trash has to ask before deleting.
        "beyondRepair": rep.beyond_repair,
        # Pre-arm only what can actually be repaired, so "fix everything" never
        # queues a file whose fault has no automatic remedy.
        "action": fix if fix != "none" else None,
    }


def _jobs_agnostic(key: str) -> str:
    """The same rate key at one job at a time.

    The benchmark runs its encodes sequentially, so everything it learns is filed
    under j1. Someone who then runs four at a time would otherwise find nothing
    and fall back to the shipped constants — worse than a real measurement of
    their own machine taken at a different concurrency. Used only as a fallback,
    after the exact key has been tried, and the in-run correction closes the rest
    of the gap.
    """
    return re.sub(r"\|j\d+$", "|j1", key)


def _observed_rate(results: list) -> float | None:
    """Output pixel-frames per wall-clock second, over this run's re-encodes.

    Remuxes are excluded: a stream copy is nearly instant and would inflate the
    rate into a promise no encode could keep.
    """
    work = elapsed = 0.0
    for r in results:
        d = getattr(r, "detail", None)
        worked = r.elapsed_s - getattr(r, "waited_s", 0.0)    # not time blocked on space
        if not d or d.mode not in ("shrink", "transcode") or worked <= 0:
            continue
        w = pipeline.encode_work(d.out_width or d.width, d.out_height or d.height,
                                 d.fps, d.duration)
        if w > 0:
            work += w
            elapsed += worked
    return (work / elapsed) if work > 0 and elapsed > 0 else None


def _volume_of(path: Path | None) -> str:
    """The volume a path lives on, as a name: '/Volumes/Beast 8TB', or 'local'."""
    parts = Path(path).parts if path else ()
    return "/".join(parts[:3]).replace("//", "/") if len(parts) >= 3 and parts[1] == "Volumes" \
        else "local"


def _remux_key(config: RunConfig) -> str:
    """A remux is a copy, so its speed is the ROUTE's: read from the source volume,
    write to local scratch, copy to the destination volume. Over the network that
    is minutes for a film; on one local disk, seconds. Keyed per route and jobs."""
    dest = config.output_dir if config.output_mode is OutputMode.SEPARATE else config.src
    return f"{_volume_of(config.src)}>{_volume_of(dest)}|j{max(1, config.jobs)}"


def _observed_remux_rate(results: list) -> float | None:
    """Source bytes per wall-clock second over this run's remuxes (copy back included)."""
    size = elapsed = 0.0
    for r in results:
        worked = r.elapsed_s - getattr(r, "waited_s", 0.0)
        if r.outcome is not Outcome.REMUX or worked <= 0:
            continue
        b = r.src_bytes
        if not b:
            try:
                b = r.path.stat().st_size
            except OSError:
                continue
        size += b
        elapsed += worked
    return (size / elapsed) if size > 0 and elapsed > 0 else None


def _blend_rate(old, new: float) -> float:
    """Fold a new measurement into the stored one rather than replacing it.

    A single run on unusual content is not the machine's speed, but it is
    evidence — so weight it at a third and let the estimate converge over a few
    runs instead of lurching after each one.
    """
    try:
        prev = float(old)
    except (TypeError, ValueError):
        prev = 0.0
    return new if prev <= 0 else prev * 0.67 + new * 0.33


class Api:
    """Exposed to JS as `window.pywebview.api.*`. All methods return JSON-able data."""

    def __init__(self) -> None:
        self.window = None
        self._src: Path | None = None
        self._probes: list[tuple] = []     # [(MediaInfo, size_bytes)]
        self._probed_for: Path | None = None
        self._total_files = 0
        self._total_tb = 0.0
        self._ignored = 0                  # files the user's ignore rules removed
        # Last Advanced-settings payload the UI pushed. Needed OUTSIDE a run,
        # because the ignore rules change what a scan even counts and the tier
        # bpp changes what the preview panels encode. Seeded from disk so the user's
        # settings survive quitting the app (and rebuilding it).
        self._adv: dict = _load_settings()
        self._bench_stop = False           # set by stop_benchmark, polled between encodes
        self._util_stop = False            # same, for a Utilities scan or fix
        self._util_rows: dict = {}
        self._scan_gen = 0
        self._probe_gen = 0
        # The background probe pass runs while the user is still choosing, so it
        # yields: one probe at a time, none while a file dialog is open or previews
        # are encoding, full speed only while the start step waits for it.
        self._probe_gate = pipeline.ProbeGate()
        # One Api per process: _kill_children() (window-closed / quit) reaches this
        # gate through the module global below to shut it down, so a probe pass
        # queued behind thousands of files doesn't hang the interpreter's exit
        # (see ProbeGate.shutdown).
        global _PROBE_GATE
        _PROBE_GATE = self._probe_gate
        # Held while the probe results or the automatic preview file are checked and
        # written, so a superseded pass can't write between its stale() check and
        # the newer pass clearing them, and a folder change can't interleave with a
        # preview move (review, 2 Nov).
        self._probe_lock = threading.Lock()
        self._runs_active = 0             # run workers alive; the history is not edited under them
        self._run_lock = threading.Lock()
        self._preview_gen = 0              # bumped whenever previews are (re)requested;
        self._preview_start = 0.0         # a running worker aborts if its gen is stale
        self._preview_seg = 5.0           # sample length (seconds)
        self._preview_codec = _PREVIEW_CODEC   # codec the panels are currently in
        # "hw" or "sw": which encoder the panels use. Hardware where this machine has
        # one, like the run's own default; the page flips it to follow the Encoder step.
        self._preview_encoder = "hw"
        # The file previews sample when none was picked: the LARGEST in the folder once
        # the probe pass has measured them all (big files are the ones a run shrinks
        # most, and a first-in-the-walk file is often a tiny extra).
        self._auto_sample: Path | None = None
        self._preview_answers: dict = {}      # the walkthrough's answers, for panel verdicts
        self._pv_ctx = None                   # (src, info, size, codec, hw) of the panels shown
        self._sample: Path | None = None       # explicitly chosen preview sample
        self._last_config: RunConfig | None = None   # last run's config (for retry)
        self._last_failed: list[Path] = []           # files that ERRORed last run

    # -- Advanced settings pushed from the UI ------------------------------------
    def _scan_config(self, src: Path) -> RunConfig:
        """A bare config for WALKING a folder, carrying the current ignore rules."""
        cfg = RunConfig(src=src, ffmpeg=FFMPEG, ffprobe=FFPROBE)
        _apply_advanced(cfg, self._adv)
        return cfg

    @staticmethod
    def _ignore_key(adv: dict) -> str:
        """The part of Advanced settings that changes what a scan sees."""
        return json.dumps({k: adv.get(k) for k in
                           ("ignUnderMb", "ignOverMb", "ignExts", "ignNames")}, sort_keys=True)

    def saved_adv(self):
        """The persisted Advanced settings, for the UI to restore on launch."""
        return self._adv or {}

    def set_adv(self, adv: dict):
        """Take the Advanced-settings object from the UI, and react to the two
        parts of it that invalidate work already done: the ignore rules (which
        change what the library even contains) and the tier densities (which
        change what the preview panels are showing)."""
        incoming = dict(adv or {})
        # Whatever the UI sends, the engine's own measurements are carried across
        # from here rather than from the payload. See _ENGINE_OWNED: these are
        # things we measured, not things the user set, and the UI has no business
        # being their source of truth.
        for key in _ENGINE_OWNED:
            incoming.pop(key, None)
            if key in self._adv:
                incoming[key] = self._adv[key]
        old, self._adv = self._adv, incoming
        _save_settings(self._adv)                 # persist every change, folder or not
        if self._src is None:
            return {"ok": True}
        rescanned = previews = False
        if self._ignore_key(old) != self._ignore_key(self._adv):
            log.info("ignore rules changed -> rescanning %s", self._src)
            self._rescan(self._src)
            rescanned = True
        if json.dumps(old.get("bpp") or {}, sort_keys=True) != \
                json.dumps(self._adv.get("bpp") or {}, sort_keys=True):
            log.info("tier bpp changed -> regenerating previews")
            self._preview_gen += 1
            threading.Thread(target=self._preview_worker,
                             args=(self._src, self._preview_codec, self._preview_gen),
                             daemon=True).start()
            previews = True
        return {"ok": True, "rescanned": rescanned, "previews": previews}

    def _rescan(self, src: Path, previews: bool = False) -> None:
        """Recount and re-probe `src` under the current rules: walk the folder, find
        the preview file, then measure the rest in the background. In that order,
        on one thread: the walk is all directory lookups, which a probe pass running
        alongside it would starve. Both stages carry a generation so an older pass
        can't publish over a newer one's results. `previews`: start them (a new
        folder) even if the search finds no candidate."""
        with self._probe_lock:
            self._probed_for, self._probes = None, []   # "unmeasured" before "empty"
            self._scan_gen += 1
            self._probe_gen += 1
        threading.Thread(target=self._scan_and_probe,
                         args=(src, self._scan_gen, self._probe_gen, previews),
                         daemon=True).start()

    def _hurry_probes(self) -> None:
        """Full speed for the probe pass while a screen is waiting on its result. Each
        call holds it for 10 s, so a screen asking every second or so keeps it and
        leaving that screen ends it; 10 s rather than 3 covers an estimate that takes
        a few seconds to compute between asks on a large library."""
        if self._src is not None and self._probed_for != self._src:
            self._probe_gate.hurry(10.0)

    def _scan_and_probe(self, src: Path, scan_gen: int, probe_gen: int, previews: bool) -> None:
        files = self._scan_folder(src, scan_gen)
        if files is not None:
            self._warm_probes(src, probe_gen, files, previews)

    def history_info(self):
        """Entry count + path of the processing history for the current folder.

        Built with the ledger force-enabled: the history file exists on disk
        whether or not the toggle is on, and "Clear history" must be able to see
        and empty it either way.
        """
        if self._src is None:
            return {"entries": 0, "path": ""}
        led = pipeline.Ledger(RunConfig(src=self._src, ledger_enabled=True))
        # Files, not lines: one file done under two settings is two lines, and the
        # list this opens shows one row per file — the two numbers must agree.
        return {"entries": len({e["path"] for e in led.entries()}), "path": str(led.path or "")}

    def clear_history(self):
        """Empty the processing history for the current folder, so every file is
        considered again on the next run."""
        if self._src is None:
            return {"error": "no folder"}
        if self._runs_active:
            return {"error": "a run is in progress — the history can be changed when it ends"}
        led = pipeline.Ledger(RunConfig(src=self._src, ledger_enabled=True))
        n = led.clear()
        log.info("processing history cleared: %d entr%s from %s",
                 n, "y" if n == 1 else "ies", led.path)
        return {"cleared": n, "entries": 0, "path": str(led.path or "")}

    def history_entries(self, answers=None):
        """Every file the current folder's history remembers, one row per file.

        An entry skips a file only when its settings signature is the one the
        current choices produce AND its path, size and timestamp still match. So
        each row gets a `state`:
          "skip"      — the next run with these settings skips it;
          "other"     — the file is unchanged, but the entry was made under
                        different settings, so the next run checks it again;
          "changed"   — the file was replaced or edited since (inert record);
          "missing"   — the file is gone (inert record).
        Without complete `answers` there is no current signature to compare, and
        "skip"/"other" collapse into "unchanged"; `judged` says which happened.
        `settings` names the tier · codec each entry was made under.
        """
        if self._src is None:
            return {"error": "no folder", "rows": []}
        sig = None
        if answers:
            try:
                sig = build_config(self._src, answers).settings_signature()
            except (ValueError, KeyError, TypeError) as e:
                log.info("history_entries: no current signature (%s)", e)
        led = pipeline.Ledger(RunConfig(src=self._src, ledger_enabled=True))
        by_path: dict[str, dict] = {}
        for e in led.entries():
            row = by_path.setdefault(e["path"], {"path": e["path"], "settings": [], "keys": []})
            tag = " · ".join(e["sig"].split("|")[:2])
            if tag not in row["settings"]:
                row["settings"].append(tag)
            # "|sw" marks a file forced to software; it is the same settings otherwise
            row["keys"].append((e["sig"].removesuffix("|sw"), e["size"], e["mtime"]))

        def _state(row):
            try:
                st = os.stat(row["path"])
            except OSError:
                return "missing"
            disk = (st.st_size, int(st.st_mtime))
            same = [k for k in row["keys"] if (k[1], k[2]) == disk]
            if not same:
                return "changed"
            if sig is None:
                return "unchanged"
            return "skip" if any(k[0] == sig for k in same) else "other"

        rows = list(by_path.values())
        # Stat in parallel: the history lives beside a library that is usually on a
        # network share, where thousands of serial stats would take a while.
        with ThreadPoolExecutor(max_workers=16) as pool:
            states = list(pool.map(_state, rows))
        out = []
        # The ledger stores RESOLVED paths, so compare against the resolved folder.
        bases = [self._src]
        try:
            bases.insert(0, self._src.resolve())
        except OSError:
            pass
        for row, state in zip(rows, states):
            p = Path(row["path"])
            rel = str(p)
            for base in bases:
                try:
                    rel = str(p.relative_to(base))
                    break
                except ValueError:
                    continue
            out.append({"path": row["path"], "rel": rel, "name": p.name,
                        "state": state, "settings": row["settings"]})
        out.sort(key=lambda r: r["rel"].lower())
        return {"rows": out, "path": str(led.path or ""), "running": bool(self._runs_active),
                "judged": sig is not None}

    def forget_history(self, paths):
        """Drop every history line for the given files, so the next run checks them
        again. Checking is not encoding: a file still at its tier is left alone again,
        and one VTC already encoded is still refused by its own metadata stamp."""
        if self._src is None:
            return {"error": "no folder"}
        if self._runs_active:
            return {"error": "a run is in progress — the history can be changed when it ends"}
        led = pipeline.Ledger(RunConfig(src=self._src, ledger_enabled=True))
        try:
            n = led.forget(set(paths or []))
        except OSError as e:
            log.error("forget_history failed: %s", e)
            return {"error": f"could not rewrite the history: {e}"}
        log.info("processing history: forgot %d line(s) for %d file(s) in %s",
                 n, len(paths or []), led.path)
        return {"removed": n, "entries": len({e["path"] for e in led.entries()})}

    # -- folder pick + fast scan -------------------------------------------------
    def _file_dialog(self, *args, **kwargs):
        """A native file dialog, with the background probe pass held while it is open:
        the dialog lists folders on the same network share, and every lookup it makes
        queued behind the probes' reads (1 Nov: 30 s or more to show a directory)."""
        self._probe_gate.pause()
        try:
            return self._file_dialog_now(*args, **kwargs)
        finally:
            self._probe_gate.resume()

    def _file_dialog_now(self, *args, **kwargs):
        """Show a native file dialog safely across platforms.

        js_api methods run on pywebview's MTA worker thread (so a slow bridge call
        can't freeze the UI), but the Windows picker is the Vista COM
        ``IFileDialog`` and showing a COM dialog off the STA GUI thread hangs
        outright. Marshal onto the owning form's thread — the same mechanism
        pywebview uses internally. macOS/Linux have no such requirement, and if the
        winforms host isn't present we just call through. (WINDOWS-GOTCHAS.md #2)"""
        if sys.platform != "win32":
            return self.window.create_file_dialog(*args, **kwargs)
        try:
            from System import Action                       # pythonnet
            from webview.platforms.winforms import BrowserView
        except Exception:  # noqa: BLE001 — not the winforms backend; call directly
            return self.window.create_file_dialog(*args, **kwargs)
        form = BrowserView.instances.get(self.window.uid)
        if form is None:                                    # fall back rather than hang
            return self.window.create_file_dialog(*args, **kwargs)
        box: dict = {}
        def _on_gui_thread():
            box["result"] = self.window.create_file_dialog(*args, **kwargs)
        form.Invoke(Action(_on_gui_thread))                 # blocks until the STA call returns
        return box.get("result")

    def pick_sample_file(self):
        """Choose which file the previews are cut from.

        Opens in the folder being processed and picks a FILE — the old Select
        reused the folder picker, so changing the sample meant re-choosing a
        whole library and still getting whatever file happened to be first.
        """
        import webview
        if self._src is None:
            return {"error": "no folder"}
        # pywebview requires the filter's extensions SEMICOLON-separated; a space
        # separated list is rejected as invalid and the dialog silently never opens
        # (which is exactly why both Select buttons appeared to do nothing).
        exts = ";".join("*." + e for e in RunConfig(src=self._src).video_exts)
        try:
            picked = self._file_dialog(
                webview.OPEN_DIALOG, directory=str(self._src),
                allow_multiple=False, file_types=(f"Video ({exts})", "All files (*.*)"))
        except Exception as e:  # noqa: BLE001 — a dialog failure must not kill the app
            log.error("sample dialog failed: %s", e)
            return {"error": str(e)}
        if not picked:
            return {"cancelled": True}
        path = Path(picked[0] if isinstance(picked, (list, tuple)) else picked)
        self._sample = path
        self._preview_start = 0.0            # a new file: sample from its middle again
        log.info("preview sample -> %s", path)
        self._preview_gen += 1
        threading.Thread(target=self._preview_worker,
                         args=(self._src, self._preview_codec, self._preview_gen),
                         daemon=True).start()
        return {"name": path.name, "path": str(path)}

    def pick_output_folder(self):
        """Native folder picker for the 'New folder' destination. Returns {dir} or
        None (cancelled) — does not scan; just the path the outputs should go to."""
        import webview
        picked = self._file_dialog(webview.FOLDER_DIALOG)
        if not picked:
            return None
        return {"dir": str(Path(picked[0]))}

    def pick_folder(self):
        import webview
        log.info('pick_folder: opening native folder dialog')
        picked = self._file_dialog(webview.FOLDER_DIALOG)
        if not picked:
            return None
        src = Path(picked[0])
        with self._probe_lock:
            self._src = src
            self._probed_for, self._probes = None, []
            self._sample = self._auto_sample = None   # a sample from the last folder is not this one's
        self._total_files, self._total_tb, self._ignored = 0, 0.0, 0
        self._preview_start = 0.0         # new folder -> sample from the middle again
        # Count files in the BACKGROUND. On a large library the walk takes seconds;
        # doing it inline froze the "Choose media folder" button with no feedback, so
        # people clicked again and reopened the dialog. Return the path immediately so
        # the UI flips to a "Scanning…" state; __vtcScanDone fills in the counts. The
        # previews start once the walk has found the file to cut them from.
        self._rescan(src, previews=True)
        return {"k": str(src), "scanning": True}

    def _scan_folder(self, src: Path, gen: int) -> None:
        """Walk the library counting files/size/non-MP4, then hand the totals to the
        UI. Runs off the pick_folder call so the interface never freezes on a scan.

        Files removed by the user's ignore rules are counted separately and left
        out of everything else — they are not part of this library as far as the
        rest of the app is concerned."""
        files = total = nonmp4 = ignored = 0
        walked: list[tuple[Path, int]] = []     # (path, size): what the probe pass works on
        cfg = self._scan_config(src)
        for f, reason in pipeline.iter_scan_entries(cfg):
            if reason is not None:
                ignored += 1
                continue
            files += 1
            if f.suffix.lower() != ".mp4":
                nonmp4 += 1
            try:
                size = f.stat().st_size
            except OSError:
                size = 0
            total += size
            walked.append((f, size))
        if self._src != src or gen != self._scan_gen:
            return None                   # a newer folder pick superseded this scan
        self._total_files, self._total_tb, self._ignored = files, total / 1e12, ignored
        self._emit("__vtcScanDone",
                   {"k": str(src), "files": files, "tb": total / 1e12, "nonmp4": nonmp4,
                    "ignored": ignored})
        return walked

    # -- previews: extract a 5s sample, encode it at each tier, stream URLs --------
    def _emit(self, fn: str, payload) -> None:
        if self.window:
            self.window.evaluate_js(f"window.{fn} && window.{fn}({json.dumps(payload)})")

    def _preview_worker(self, src: Path, codec: OutCodec = OutCodec.H265, gen: int = 0):
        codec_label = "H.264" if codec == OutCodec.H264 else "H.265"
        # _APP_CLOSING: a window close supersedes this pass same as a newer one —
        # without it probe_many would keep running out the gate's own rate underneath
        # a quitting app instead of noticing and cancelling its queue (Simon, 7 Dec).
        stale = lambda: _APP_CLOSING.is_set() or self._src != src or (gen and gen != self._preview_gen)
        self._probe_gate.pause()          # the previews are what the user is looking at
        try:
            pdir, port = _ensure_preview_server()
            # Do NOT wipe the dir: clips are named by their content (source file +
            # cut point + codec + tuning), so a codec flip or a return to a position
            # you've already seen reuses the existing file instead of re-encoding.
            # Names are unique per content, so nothing stale is ever served.
            cfg = RunConfig(src=src, ffmpeg=FFMPEG, ffprobe=FFPROBE)
            # The sample the user picked, if it is still there; else the largest file
            # once the folder has been measured; else the first file, until it has.
            first = self._sample if (self._sample and self._sample.exists()) else None
            if first is None and self._auto_sample is not None and self._auto_sample.exists():
                first = self._auto_sample
            if first is None:
                first = next(iter(pipeline.iter_video_files(cfg)), None)
            if first is None:
                self._emit("__vtcPreviewError", "no video files found here"); return
            info = probe(first, FFPROBE)
            if not info.ok or not info.vcodec or info.width <= 0:
                self._emit("__vtcPreviewError", "could not read the first file"); return
            dur = info.duration or 0.0
            seglen = min(self._preview_seg, dur) if dur > 0 else self._preview_seg
            # start position: the chosen fraction through the file, else the middle
            if self._preview_start > 0 and dur > 0:
                start = max(0.0, min(dur - seglen, self._preview_start * dur))
            else:
                start = max(0.0, (dur - seglen) / 2.0)
            src_codec_label = {"h264": "H.264", "hevc": "H.265", "av1": "AV1", "vp9": "VP9"}.get(
                (info.vcodec or "").lower(), (info.vcodec or "?").upper())
            log.info("previews: %s (%dx%d, %.1fs) sample @ %.1fs codec=%s",
                     first.name, info.width, info.height, dur, start, codec.value)

            # ── content-addressed cache keys ───────────────────────────────────
            # A clip is fully described by what it was cut from and how it was
            # encoded. Encode those into the filename and an already-made clip can
            # be reused verbatim — so flipping H.265/H.264 or nudging the position
            # back to one you've seen is instant, not a fresh encode.
            def _psig(*parts):
                raw = "|".join("" if p is None else str(p) for p in parts)
                return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
            adv = self._adv or {}
            # Anything that changes how a TIER encodes must bust that tier's cache.
            adv_sig = _psig(adv.get("floor"), adv.get("hevcHd"), adv.get("hevc4k"),
                            adv.get("hevc8k"), json.dumps(adv.get("bpp") or {}, sort_keys=True),
                            adv.get("resizeHeight"))
            # The SOURCE clip depends only on which file and where we cut it.
            clip_sig = _psig(str(first), f"{start:.3f}", f"{seglen:.3f}", "kf", "noelst2")

            # SOURCE panel = the source frames, PRISTINE — a stream copy when the codec
            # plays in the webview (mac: H.264/H.265; Windows: H.264), else a transcode
            # to H.264 only so the tile isn't black. Never re-encoded for its own sake: a
            # quality comparison needs the real source as its reference. Written with no
            # edit list (_PREVIEW_MUX); the front end still nudges any residue (see
            # pvAlignPaused).
            sample = pdir / f"source__{clip_sig}.mp4"
            # Probing over a network share can take seconds, long enough for a newer
            # request to arrive: re-check before cutting (31 Oct: two workers cut the
            # same sample at once and every tier failed with "no packets").
            if stale():
                return
            if not (sample.exists() and sample.stat().st_size > 0):
                playable = (info.vcodec or "").lower() in (
                    ("h264", "hevc") if sys.platform == "darwin" else ("h264",))
                cut = start
                if playable:
                    is_hevc = (info.vcodec or "").lower() == "hevc"
                    svargs = ["-c:v", "copy", *(["-tag:v", "hvc1"] if is_hevc else [])]
                    # Cut ON a keyframe. A copy cut at an arbitrary time hides the GOP's
                    # lead-in with an edit list that starts part-way through a frame, so
                    # the source's frames sat ~half a frame off the tiers' grid and the
                    # wipe showed a frame's difference about half the time (Simon, 31
                    # Oct; measured: media_time 119.5 frames). The 0.1 ms margin below
                    # keeps the seek on this keyframe where the container rounds its
                    # times (MKV: milliseconds); with no edit list, the frames it would
                    # have hidden are kept, and the tiers are encoded from this clip.
                    cut = _keyframe_at_or_before(first, start)
                else:
                    svargs = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                              "-pix_fmt", "yuv420p"]
                part = _part(sample)
                r = encode.run_tracked(
                    [FFMPEG, "-y", "-v", "error", "-ss", f"{cut + 0.0001:.4f}", "-i", str(first),
                     "-t", f"{seglen:.3f}", "-map", "0:v:0", *svargs, "-an",
                     *_PREVIEW_MUX, str(part)],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                    **TEXT_UTF8)
                _land_part(part, sample, r.returncode)
                if r.returncode != 0 or not sample.exists() or sample.stat().st_size == 0:
                    self._emit("__vtcPreviewError", "could not extract a sample clip"); return
            else:
                log.info("previews: source clip cache hit (%s)", clip_sig)
            if stale():
                return                              # a newer request superseded us

            sinfo = probe(sample, FFPROBE)
            src_size = first.stat().st_size
            # Hardware only when asked for AND present: software is the fallback either way.
            hw = (encode.select_hw_encoder(RunConfig(src=src, out_codec=codec, ffmpeg=FFMPEG))
                  if self._preview_encoder != "sw" else None)
            # After `hw` is known: preview_verdicts re-judges these panels from it.
            self._pv_ctx = (src, info, src_size, codec, hw)
            self._emit("__vtcPreviewStart",
                       {"w": sinfo.width or info.width, "h": sinfo.height or info.height,
                        "n": len(_PREVIEW_PANELS), "codec": codec_label,
                        "fps": sinfo.fps or info.fps or 0,
                        # the WHOLE source file: its size, duration, and real density —
                        # so the panels can show full-file estimates, not 5s-clip sizes
                        "srcSize": src_size,
                        "srcBpp": (round(info.effective_bps / (info.pixels * info.fps), 4)
                                   if info.pixels and info.fps else 0),
                        "dur": dur, "seg": seglen,
                        "encoder": "hardware" if hw else "software",
                        "auto": first != self._sample,
                        "name": first.name})

            for idx, (key, label, tier) in enumerate(_PREVIEW_PANELS):
                if stale():                         # source changed OR a newer request came in
                    return
                panel_codec = src_codec_label if tier is None else codec_label
                if tier is None:
                    out = sample
                    # The SOURCE's own density, from its real bitrate — the number that
                    # explains the shrink. A source already at/below a tier's BPP is
                    # already efficient and will barely move; showing it stops "only 10%
                    # smaller?" from looking like a bug when the source was simply lean.
                    bpp = (info.effective_bps / (info.pixels * info.fps)
                           if info.pixels and info.fps else 0.0)
                else:
                    # Content-addressed: this exact tier, at this cut, codec and tuning.
                    # hw/sw is part of the name: a software panel must never be served a
                    # cached hardware clip, or the comparison would show the wrong encoder.
                    out = pdir / f"{key}__{clip_sig}__{codec.value}__{'hw' if hw else 'sw'}__{adv_sig}.mp4"
                    # The panels must show the tiers AS TUNED: a retuned bpp that
                    # only took effect at run time would make the comparison a lie.
                    cfg2 = RunConfig(src=src, out_codec=codec, tier=tier, ffmpeg=FFMPEG)
                    _apply_advanced(cfg2, self._adv)
                    cfg2 = pipeline.with_hardware(cfg2, hw)   # the run's own pricing
                    # A frame-size cap is part of what a tier will DO to this file, so
                    # the panel has to be encoded at the capped frame and priced at it
                    # too (build_video_args adds the scale filter from the same cfg).
                    # A preview that showed a 4K encode of a run that will write 1080p
                    # would misreport both the size and the density on the panel.
                    _dims = capped_dims(sinfo.display_width, sinfo.display_height,
                                        cfg2.max_short_edge)
                    tgt_pixels = (_dims[0] * _dims[1]) if _dims else sinfo.pixels
                    # The run's own target for this whole file (pipeline.file_target_kbps,
                    # the one calculation decide() uses), clamped as an encode is.
                    tgt = pipeline.file_target_kbps(cfg2, info, clamp=True)
                    # The tier's TARGET density for this file — compare against source
                    # BPP. Derived from the TUNED target above, so a retuned tier's
                    # panel reports the density it was actually encoded at.
                    bpp = (tgt * 1000.0 / (tgt_pixels * info.fps)
                           if tgt_pixels and info.fps else 0.0)
                    # What a run does with this file at this tier, and the whole-file
                    # size the engine predicts for it — the numbers the Confirm estimate
                    # and the run use. The 5 s clip is for looking at: scaled up, it
                    # inherits whatever those seconds happen to be (Splash, 28 Oct: a
                    # dark 5.4 Mbps stretch of an 8.4 Mbps film made every tier look
                    # like a saving). Uncapped, so a tier larger than the source shows.
                    panel_extra = self._pv_verdict(src, info, src_size, tier, codec, hw)
                    # Already encoded this exact clip? Reuse it — no second encode.
                    if out.exists() and out.stat().st_size > 0:
                        log.info("preview %s: cache hit", key)
                    else:
                        vargs = encode.build_video_args(cfg2, sinfo, Mode.SHRINK, tgt, hw)
                        _t0 = _time.monotonic()
                        part = _part(out)
                        rr = encode.run_tracked(
                            [FFMPEG, "-y", "-v", "error", "-i", str(sample), *vargs,
                             # One tier frame per source-clip frame. The hardware H.265
                             # args force CFR, which duplicates or drops frames wherever
                             # the clip's timestamps are uneven (any MKV source: they
                             # are rounded to the millisecond), shifting the wipe.
                             "-fps_mode", "passthrough", "-an",
                             *_PREVIEW_MUX, str(part)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            **TEXT_UTF8)
                        _land_part(part, out, rr.returncode)
                        # This clip is a real encode at the real settings, so it is
                        # also the only speed measurement available BEFORE the first
                        # run — which is exactly when someone is deciding whether to
                        # commit to a night of modern re-encodes. Rough (5 seconds is
                        # mostly start-up and one GOP), so it is stored separately and
                        # always loses to a rate measured by an actual run.
                        self._note_sample_rate(cfg2, sinfo, hw, seglen,
                                               _time.monotonic() - _t0, rr.returncode)
                        if rr.returncode != 0 or not out.exists() or out.stat().st_size == 0:
                            log.error("preview %s failed: %s", key,
                                      (rr.stderr or "").strip().splitlines()[-1:])
                            self._emit("__vtcPreviewPanel", {"i": idx, "key": key, "label": label,
                                                             "codec": panel_codec, "error": "encode failed"})
                            continue
                size = out.stat().st_size
                self._emit("__vtcPreviewPanel",
                           {"i": idx, "key": key, "label": label, "codec": panel_codec, "bytes": size,
                            "bpp": round(bpp, 3), **(panel_extra if tier is not None else {}),
                            "url": f"http://127.0.0.1:{port}/{out.name}?v={size}"})
            self._emit("__vtcPreviewDone", "")
            log.info("previews: done (codec=%s)", codec.value)
        except Exception as e:  # noqa: BLE001 — previews must never crash the app
            log.exception("preview worker failed")
            self._emit("__vtcPreviewError", str(e))
        finally:
            self._probe_gate.resume()

    def _warm_probes(self, src: Path, gen: int = 0, files: list | None = None,
                     previews: bool = False):
        """Measure every file, publishing partial results periodically so the
        estimate refines live (file count rising, prediction updating).

        First the preview file: the folder's largest files, probed one at a time
        until one can show the tiers apart. Then the rest, through the probe gate:
        a background job while the user is still choosing, full speed only once the
        start step is waiting for the exact estimate (Simon, 1 Nov).

        `files` is the walk's [(path, size)]; walked here if not given. `previews`:
        start the previews even if no candidate is found (a newly picked folder).
        """
        probes = []
        done = 0
        # _APP_CLOSING: this is the pass that can have thousands of files still
        # queued behind the gate when the window closes. Without checking it here,
        # probe_many's own stale-path never fires on quit (_kill_children's
        # ProbeGate.shutdown() still unblocks every acquire(), but this lets
        # probe_many notice too and cancel its queue outright — Simon, 7 Dec).
        stale = lambda: _APP_CLOSING.is_set() or self._src != src or (gen and gen != self._probe_gen)
        cfg = self._scan_config(src)
        if files is None:
            files = []
            for f in pipeline.iter_video_files(cfg):
                try:
                    files.append((f, f.stat().st_size))
                except OSError:
                    files.append((f, 0))
        sizes = dict(files)
        # "Would a run re-encode this?" for the preview sample, asked at the most
        # permissive tier: the previews show every tier, so a file only OK would
        # shrink still has something to show.
        sample_cfg = replace(cfg, tier=Tier.OK, out_codec=self._preview_codec)
        early = False

        def _take(info) -> bool:
            if info.ok and info.vcodec:
                size = sizes.get(info.path)
                if size is None:
                    try:
                        size = info.path.stat().st_size
                    except OSError:
                        return False
                probes.append((info, size))
                return True
            return False

        # The preview file, from the walk's sizes: a file worth showing at the top
        # tiers is usually 7 GB or more (Simon, 27 Oct), and the largest one that a
        # run would re-encode is the one _preview_largest would settle on anyway.
        # Through the gate like the rest: one at a time, held while a dialog is
        # open. It usually stops within a few files, so the gap costs a second or
        # two of empty panels at most.
        searched: set[Path] = set()
        if self._sample is None:
            for path, _size in sorted(files, key=lambda e: -e[1])[:PREVIEW_SEARCH_MAX]:
                if not self._probe_gate.acquire(stale):
                    return
                try:
                    info = probe(path, FFPROBE)
                finally:
                    self._probe_gate.release()
                searched.add(path)
                done += 1
                if _take(info) and self._comparable(sample_cfg, info):
                    early = self._move_preview(src, path, "largest comparable file")
                    break
        if previews and self._auto_sample is None and self._sample is None and not stale():
            # None of the largest files can show the tiers apart: start on the largest
            # HD one measured, else the largest; the end of the pass may move it.
            hd = [p for p in probes
                  if min(p[0].display_width, p[0].display_height) >= PREVIEW_MIN_LINES]
            pool = hd or probes
            if pool:
                self._move_preview(src, max(pool, key=lambda p: p[1])[0].path,
                                   "largest file measured so far")
            else:
                self._preview_gen += 1
                threading.Thread(target=self._preview_worker,
                                 args=(src, self._preview_codec, self._preview_gen),
                                 daemon=True).start()

        rest = [p for p, _size in files if p not in searched]
        # No move mid-pass: if none of the largest files can show the tiers apart,
        # the end of the pass picks the largest one that can (_preview_largest), so
        # the previews move at most once and land on the largest such file. (Moving
        # to the first one of 7 GB or more mid-pass could strand them on a smaller
        # file than one probed later; review, 2 Nov.)
        for info in pipeline.probe_many(cfg, rest, stale=stale, gate=self._probe_gate):
            done += 1
            _take(info)
            if done % 25 == 0:
                with self._probe_lock:
                    if stale():
                        return
                    self._probes = list(probes)   # publish a measured-so-far sample
                if self.window:
                    self.window.evaluate_js(f"window.__vtcProbeProgress && window.__vtcProbeProgress({done})")
        with self._probe_lock:
            if stale():
                return
            self._probes, self._probed_for = probes, src
        log.info("probed %d file(s) under %s", len(probes), src)
        if self.window:
            self.window.evaluate_js("window.__vtcProbesReady && window.__vtcProbesReady()")
        if not early:
            self._preview_largest(src, probes, sample_cfg)

    @staticmethod
    def _comparable(cfg: RunConfig, info) -> bool:
        """A file the tier previews can actually show differences on: HD, and dense
        enough that a run would shrink it even at EXCELLENT, the default tier, so the
        tiers below it all differ from the source and from each other. (30 Oct: an
        SD 512x384 episode was picked, under the bitrate floor, so every tier was the
        same file and larger than the source.)"""
        if min(info.display_width, info.display_height) < PREVIEW_MIN_LINES:
            return False
        return Api._reencodable(replace(cfg, tier=Tier.EXCELLENT), info)

    @staticmethod
    def _reencodable(cfg: RunConfig, info) -> bool:
        """Would a run shrink or transcode this file (not remux it, not leave it)?"""
        try:
            return pipeline.plan_file(cfg, info, trials=pipeline.Ledger(cfg)).encodes
        except Exception:                                   # noqa: BLE001
            return False

    def _preview_largest(self, src: Path, probes: list, sample_cfg: RunConfig | None = None) -> None:
        """Once the folder is measured, move the previews to the largest file a run
        would re-encode, else the largest file of all.

        Only when nobody has picked a sample: a choice the user made stands. Previews
        start on the first file because they begin before the probe pass ends, so this
        regenerates them once, if the chosen file is a different one.
        """
        if not probes:
            return
        hd = [p for p in probes if min(p[0].display_width, p[0].display_height) >= PREVIEW_MIN_LINES]
        tiers = []
        if sample_cfg is not None:
            tiers = [("largest comparable file", [p for p in hd if self._comparable(sample_cfg, p[0])]),
                     ("largest HD file a run would re-encode",
                      [p for p in hd if self._reencodable(sample_cfg, p[0])])]
        for why, pool in tiers + [("largest HD file", hd), ("largest file", probes)]:
            if pool:
                self._move_preview(src, max(pool, key=lambda p: p[1])[0].path, why)
                return

    def _move_preview(self, src: Path, path: Path, why: str) -> bool:
        """Regenerate the previews on `path` unless the user picked a sample.
        True when the previews are now on `path`."""
        with self._probe_lock:
            if self._sample is not None or self._src != src:
                return False
            if path == self._auto_sample:
                return True
            self._auto_sample = path
            self._preview_gen += 1
        log.info("preview sample -> %s: %s", why, path.name)
        threading.Thread(target=self._preview_worker,
                         args=(src, self._preview_codec, self._preview_gen), daemon=True).start()
        return True

    def _with_modern_shortlist(self, config: RunConfig) -> RunConfig:
        """Apply the run's modern-re-encode budget to `config`, if one is in force.

        Modern re-encodes are budgeted per run and chosen worst-first, so anything
        that PROJECTS the run — the estimate, the re-encode candidate list — has to
        decide against the same shortlist the run will use. Without this the
        estimate would promise savings from files the run is never going to reach,
        which is exactly the over-promising the shrink/min-saving gate was added to
        stop. A no-op when the option is off or unbudgeted.
        """
        if not (config.reencode_modern and config.modern_max_files > 0):
            return config
        rows = pipeline.plan(config, self._probes, trials=pipeline.Ledger(config))
        return replace(config, modern_files=pipeline.pick_modern_shortlist(config, rows))

    def modern_review(self, answers: dict):
        """The whole queue of bloated modern files, so the user can size the job.

        Re-encoding these takes hours per file, so the app does not quietly pick a
        number: it reports how many qualify, what they weigh, what comes back and
        how long it is likely to take, and lets the user say how many to do now.
        Whatever they leave is deferred, not dismissed — the next run carries on
        down the same worst-first list.
        """
        self._hurry_probes()               # the sheet waits for the full count
        if self._src is None:
            return {"error": "no folder"}
        try:
            config = build_config(self._src, answers)
        except ValueError as e:
            return {"error": str(e)}
        if not config.reencode_modern:
            return {"measured": True, "files": 0, "off": True}
        # Half a probe pass is half an answer, and the wrong number here commits
        # someone to a night of encoding. Say "counting" until it is complete.
        if self._probed_for != self._src:
            return {"measured": False, "files": 0}
        review = pipeline.modern_review(config, self._probes, trials=pipeline.Ledger(config))
        rate, rate_from = self._encode_rate(config)
        # `rate` is per stream, so N files running `jobs` at a time finish in
        # roughly a jobs-th of the summed per-file time.
        jobs = max(1, config.jobs)
        review["hours"] = ((review["work"] / rate / 3600.0 / jobs)
                           if rate and review["work"] else None)
        review["rate_from"] = rate_from
        review["measured"] = True
        # Hours for each cut-off down the ranked list, so "the top 25" can show its
        # own cost without a second call. Same index basis as `top`.
        if rate:
            review["hours_cum"] = [w / rate / 3600.0 / jobs for w in review["work_cum"]]
        review.pop("work_cum", None)
        review.pop("work", None)
        return review

    def benchmark_state(self):
        """Has this machine been benchmarked, and what did it find?

        The first-run offer and the Settings section both key off this: an app
        that has never measured anything should say so and offer to, rather than
        quietly quoting a developer's constants as if they were the user's.
        """
        meta = self._adv.get(_BENCH_META) or {}
        return {"done": bool(meta), "meta": meta,
                "source": self._encode_rate(RunConfig(src=Path.cwd(), ffmpeg=FFMPEG))[1]}

    def run_benchmark(self, src: str = "", samples: int = 2, seconds: int = 30,
                      quality: bool = True):
        """Measure this machine on the user's OWN library, and keep the result.

        Runs in a worker so the UI stays alive, streaming progress back. Everything
        downstream — the pre-run "about N hours", the countdown, the modern-review
        estimate — reads the same rate store, so a finished benchmark silently
        makes all three the user's own numbers instead of the shipped constants.
        """
        folder = Path(src) if src else self._src
        if not folder or not Path(folder).is_dir():
            return {"error": "no folder"}
        self._bench_stop = False
        threading.Thread(target=self._benchmark_worker,
                         args=(Path(folder), int(samples), int(seconds), bool(quality)),
                         daemon=True).start()
        return {"started": True}

    def stop_benchmark(self):
        self._bench_stop = True
        return {"stopped": True}

    def _benchmark_worker(self, folder: Path, samples: int, seconds: int, quality: bool):
        try:
            cfg = build_config(folder, {"codec": 1, "quality": 2, "saving": 1,
                                        "encoder": 0, "dest": 0,
                                        "adv": self._adv or {}})
        except Exception:                                  # noqa: BLE001
            cfg = RunConfig(src=folder, ffmpeg=FFMPEG, ffprobe=FFPROBE)
        cfg.ffmpeg, cfg.ffprobe = FFMPEG, FFPROBE
        try:
            def prog(done, total, label):
                self._emit("__vtcBenchProgress",
                           {"done": done, "total": total, "label": label})
            result = bench.run_benchmark(cfg, samples=samples, seconds=seconds,
                                         measure_quality=quality, progress=prog,
                                         stop=lambda: self._bench_stop)
            rows = result.summary()
            # Store the RATE, not the readable × realtime: the rate is in output
            # pixel-frames and so is independent of whichever files were drawn.
            rates = dict(self._adv.get(_BENCH_KEY) or {})
            for (codec, path), rate in result.rates().items():
                rates[f"{'hw' if path == 'hardware' else 'sw'}|{codec}|j1"] = rate
            self._adv[_BENCH_KEY] = rates
            self._adv[_BENCH_META] = {
                "at": _dt.datetime.now().isoformat(timespec="seconds"),
                "folder": str(folder), "samples": result.samples,
                "seconds": seconds, "skipped": result.skipped,
                "rows": rows,
            }
            _save_settings(self._adv)
            log.info("benchmark: %d path(s) measured from %d sample(s)",
                     len(rows), len(result.samples))
            self._emit("__vtcBenchDone", {"rows": rows, "samples": result.samples,
                                          "skipped": result.skipped,
                                          "stopped": self._bench_stop})
        except Exception as e:                             # noqa: BLE001
            log.exception("benchmark failed")
            self._emit("__vtcBenchDone", {"error": str(e)[:200]})

    # ── Utilities: the fixes that are not a re-encode ────────────────────────
    def utility_scan(self, tool: str, src: str = "", decode_seconds: int = 0):
        """Look at a folder and report what each file needs. Changes nothing.

        Both tools open in scan mode on purpose: these operate on a whole library
        at once, and a tool that starts by rewriting files is not one you can try
        out. Runs in a worker and streams rows back as they are found, because a
        library scan is long enough that a frozen window reads as a crash.
        """
        # A single file is a first-class target here, the same as on the CLI: when
        # one episode misbehaves, being made to point at its folder and wait out a
        # library scan is the wrong shape of tool.
        folder = Path(src) if src else self._src
        if not folder or not (Path(folder).is_dir() or Path(folder).is_file()):
            return {"error": "no folder"}
        self._util_stop = False
        threading.Thread(target=self._utility_scan_worker,
                         args=(str(tool), Path(folder), int(decode_seconds)),
                         daemon=True).start()
        return {"started": True}

    def _utility_scan_worker(self, tool: str, folder: Path, decode_seconds: int):
        try:
            one = folder if folder.is_file() else None
            cfg = RunConfig(src=(folder.parent if one else folder),
                            ffmpeg=FFMPEG, ffprobe=FFPROBE)
            _apply_advanced(cfg, self._adv or {})
            files = [one] if one else list(pipeline.iter_video_files(cfg))
            rows = []
            for n, f in enumerate(files):
                if self._util_stop:
                    break
                rep = (utilities.scan_faststart(cfg, f) if tool == "faststart"
                       else utilities.scan_health(cfg, f, decode_seconds=decode_seconds))
                rows.append(_utility_row(rep, tool))
                self._emit("__vtcUtilProgress",
                           {"done": n + 1, "total": len(files), "name": f.name})
            self._util_rows = {r["path"]: r for r in rows}
            self._emit("__vtcUtilScanDone",
                       {"tool": tool, "rows": rows, "stopped": self._util_stop})
        except Exception as e:                          # noqa: BLE001
            log.exception("utility scan failed")
            self._emit("__vtcUtilScanDone", {"error": str(e)[:200]})

    def utility_fix(self, tool: str, paths: list, container: str = "keep",
                    reencode: bool = False):
        """Apply the chosen fix to the chosen files. Nothing else is touched."""
        wanted = [Path(p) for p in (paths or []) if p]
        if not wanted:
            return {"error": "nothing selected"}
        self._util_stop = False
        threading.Thread(target=self._utility_fix_worker,
                         args=(str(tool), wanted, str(container), bool(reencode)),
                         daemon=True).start()
        return {"started": True}

    def _utility_fix_worker(self, tool: str, paths: list, container: str, reencode: bool):
        cfg = RunConfig(src=(self._src or paths[0].parent), ffmpeg=FFMPEG, ffprobe=FFPROBE)
        log.info("utility fix: %s on %d selected file(s), container=%s, reencode=%s",
                 tool, len(paths), container, reencode)
        done = []
        for n, p in enumerate(paths):
            if self._util_stop:
                log.info("utility fix: stopped after %d of %d", n, len(paths))
                break
            try:
                if tool == "faststart":
                    res = utilities.remux_faststart(cfg, p, container=container)
                else:
                    rep = utilities.scan_health(cfg, p, decode_seconds=20)
                    res = utilities.fix_health(cfg, rep, allow_reencode=reencode)
            except Exception as e:                      # noqa: BLE001
                res = utilities.FixResult(path=p, ok=False, error=str(e)[:160])
            row = {"path": str(p), "name": p.name, "ok": res.ok, "action": res.action,
                   "error": res.error, "note": res.note,
                   "before": res.before, "after": res.after,
                   "newPath": str(res.path), "newName": Path(res.path).name}
            if not res.ok:
                log.warning("utility fix: %s not changed: %s", p.name, res.error)
            done.append(row)
            self._emit("__vtcUtilFixed", {"done": n + 1, "total": len(paths), "row": row})
        log.info("utility fix: done — %d fixed, %d not changed%s",
                 sum(1 for r in done if r["ok"]), sum(1 for r in done if not r["ok"]),
                 " (stopped)" if self._util_stop else "")
        self._emit("__vtcUtilFixDone", {"rows": done, "stopped": self._util_stop})

    def log_ui(self, level: str, message: str, detail: str = ""):
        """Let the interface put its own failures in the log.

        Without this a JavaScript exception is completely invisible: the window
        simply stops responding, the log ends mid-sentence with nothing wrong in
        it, and the only evidence is a user saying "it froze". Since most of this
        app's behaviour now lives in the page — the walkthrough, Utilities, the
        benchmark — that was the largest blind spot in the whole diagnostic story.

        Deliberately tolerant of whatever it is handed: a logging path that can
        itself throw is worse than no logging path.
        """
        try:
            text = str(message)[:2000]
            if detail:
                text += "\n" + str(detail)[:4000]
            fn = {"error": log.error, "warn": log.warning}.get(str(level), log.info)
            fn("UI: %s", text)
        except Exception:                                   # noqa: BLE001
            pass
        return {"ok": True}

    def review_decide(self, path: str, keep: str):
        """Keep new / Keep original for one software result kept for review.
        Uses the last run's settings (destination, archive folder) so Keep new
        places the file exactly as that run would have."""
        cfg = getattr(self, "_last_config", None) or (
            RunConfig(src=self._src, source_action=SourceAction.ARCHIVE) if self._src else None)
        if cfg is None:
            return {"error": "no folder"}
        entry = next((e for e in pipeline.review_pending(cfg) if e.get("src") == str(path)), None)
        if entry is None:
            return {"error": "that kept result is no longer there"}
        try:
            notes = pipeline.review_decide(cfg, entry, keep_new=(keep == "new"))
        except (OSError, netmove.Aborted) as e:
            log.warning("review %s for %s failed: %s", keep, path, e)
            return {"error": str(e)[:200]}
        log.info("review: kept %s for %s", keep, Path(path).name)
        return {"ok": True, "keep": keep, "notes": [n.message for n in notes]}

    def stop_utility(self):
        self._util_stop = True
        return {"stopped": True}

    def _record_rate(self, config: RunConfig, results: list) -> None:
        """Learn this machine's encoding speed from the run that just finished.

        This is the loop that makes every future estimate the user's own rather
        than mine: the app ships with constants measured on one developer's Mac,
        and from the first real run on this machine those are never consulted
        again. It runs after a STOPPED run too — a run cut short still encoded
        real files, and that measurement is just as good.
        """
        remux = _observed_remux_rate(results)
        if remux:
            rkey = _remux_key(config)
            rates = dict(self._adv.get(_REMUX_RATES_KEY) or {})
            rates[rkey] = _blend_rate(rates.get(rkey), remux)
            self._adv[_REMUX_RATES_KEY] = rates
            _save_settings(self._adv)
            log.info("remux rate for %s: %.3g MB/s (this run %.3g)", rkey,
                     rates[rkey] / 1e6, remux / 1e6)
        rate = _observed_rate(results)
        if not rate:
            return                       # nothing encoded (an all-skip run measures nothing)
        key = _rate_key(config, bool(encode.select_hw_encoder(config)))
        rates = dict(self._adv.get(_RATES_KEY) or {})
        before = rates.get(key)
        rates[key] = _blend_rate(before, rate)
        self._adv[_RATES_KEY] = rates
        _save_settings(self._adv)
        log.info("encode rate for %s: %.3g pixel-frames/s (this run %.3g%s)",
                 key, rates[key], rate, "" if before is None else f", was {float(before):.3g}")

    def _note_sample_rate(self, config: RunConfig, info, hw, seconds: float,
                          elapsed: float, returncode: int) -> None:
        """Record what a preview clip managed, as a first-guess encoding rate.

        Never raises and never blocks the previews — an estimate is a nicety and
        must not be able to break the thing the user is actually looking at.
        """
        try:
            if returncode != 0 or elapsed <= 0.05 or seconds <= 0:
                return                       # failed, or too quick to mean anything
            dims = capped_dims(info.display_width, info.display_height, config.max_short_edge)
            w, h = dims if dims else (info.display_width, info.display_height)
            work = pipeline.encode_work(w, h, info.fps, seconds)
            if work <= 0:
                return
            key = _rate_key(config, bool(hw))
            rates = dict(self._adv.get(_SAMPLE_RATES_KEY) or {})
            rates[key] = work / elapsed
            self._adv[_SAMPLE_RATES_KEY] = rates
            _save_settings(self._adv)
        except Exception as e:  # noqa: BLE001
            log.debug("could not record a sample encode rate: %s", e)

    def _encode_rate(self, config: RunConfig) -> tuple[float | None, str]:
        """This machine's measured encoding rate, and where the figure came from.

        A real run beats a 5-second preview clip: the preview is dominated by
        process start-up and one GOP, so it is only ever a rough opening guess.
        Returns (None, "") when nothing has been measured — the caller must then
        say it cannot estimate rather than pick a number.
        """
        hw = bool(encode.select_hw_encoder(config))
        key = _rate_key(config, hw)
        # In order of how much they are worth: a real run of this library beats a
        # benchmark of it, which beats a five-second preview clip, which beats the
        # shipped constants. Each is labelled so the UI can say where its number
        # came from rather than presenting all four as equally solid.
        for store, label in ((_RATES_KEY, "your last run"),
                             (_BENCH_KEY, "your benchmark"),
                             (_SAMPLE_RATES_KEY, "a sample encode")):
            src = self._adv.get(store) or {}
            for k in (key, _jobs_agnostic(key)):
                try:
                    v = float(src.get(k) or 0)
                except (TypeError, ValueError):
                    continue
                if v > 0:
                    return v, label
        return None, ""

    def rate_for(self, config: RunConfig, software: bool = False) -> tuple[float, str]:
        """Output pixel-frames per second for one encode stream on this machine, on
        the hardware or software path, and where the figure came from: measured if
        anything has been, else the built-in figure, labelled as such. The run clock
        and the software picker use it; the modern review uses _encode_rate directly
        because it quotes no hours at all until something has been measured.

        Convention: the rate is PER STREAM at config.jobs concurrency. A file's time
        is plan_file(...).work / rate; a batch's wall clock is the sum ÷ jobs.
        """
        cfg = replace(config, encoder=Encoder.SOFTWARE) if software else config
        rate, src = self._encode_rate(cfg)
        if rate:
            return rate, src
        hw = (not software) and bool(encode.select_hw_encoder(cfg))
        return _FALLBACK_SPEED["hw" if hw else "sw"] * _PX_1080P * 30.0, "a built-in figure"

    # -- projected estimate (real plan arithmetic on probed files) --------------
    def estimate(self, answers: dict):
        if self._src is None:
            return {"error": "no folder"}
        # Destination decides where files go, not how big they get, and the estimate is
        # asked for before it is answered — which raised KeyError('dest') on every
        # redraw. Price it as in-place; the run itself still requires the real answer.
        answers = {"dest": 0, **(answers or {})}
        # The start step asks with `urgent` while it waits for the exact estimate: the
        # probe pass runs at full speed for as long as it keeps asking (Simon, 1 Nov).
        if answers.pop("urgent", False):
            self._hurry_probes()
        try:
            config = build_config(self._src, answers)
        except ValueError as e:
            return {"error": str(e)}
        if not self._probes:
            # Distinguish "still counting" from "finished, but there's nothing to work
            # on". The latter happens when the folder has no video files, or — the case
            # that looked like a hang — every file was removed by the ignore rules. If we
            # keep returning "probing" here, the confirm sheet spins on "Evaluating your
            # library…" forever. Once probing is DONE, say so with the reason.
            if self._probed_for != self._src:
                return {"error": "probing", "measured": False}   # genuinely still probing
            return {
                "measured": True, "empty": True,
                "ignored": self._ignored, "total_files": self._total_files,
                "work_files": 0, "work_bytes": 0, "work_out_bytes": 0,
                "work_saved_bytes": 0, "work_saved_pct": 0,
                "reencoded": 0, "skipped": 0, "out_tb": 0.0, "saved_pct": 0,
            }
        from .result import Mode
        config = self._with_modern_shortlist(config)
        src_bytes = out_bytes = 0
        reencoded = skipped = 0
        # The cohort that actually gets worked on. Reporting the saving against the
        # WHOLE library averages a handful of files halving themselves against
        # hundreds that never move, which makes worthwhile work look pointless:
        # "26 files, 90 GB, saves 3 GB" when the truth was "6 files, 12.6 GB ->
        # 6.4 GB". So these are totalled separately and it is these the UI leads on.
        work_src = work_out = 0
        need_max, need_name = 0, ""          # the one output that needs the most room
        # The run's own per-file evaluation (pipeline.plan_file), trial memory included.
        audio_files = 0
        audio_saved = 0
        for r in pipeline.plan(config, self._probes, trials=pipeline.Ledger(config)):
            if r.mode is Mode.AUDIO:
                audio_files += 1
                audio_saved += r.saved
            if r.mode is not None:
                need = pipeline.space_needed(config, r.info, r.size, r.mode, r.target_kbps)
                if need > need_max:
                    need_max, need_name = need, r.path.name
            if r.encodes:
                reencoded += 1
                work_src += r.size
                work_out += r.predicted
            else:                                             # remux (~same size) or skip
                skipped += 1
            out_bytes += r.predicted
            src_bytes += r.size
        ratio = (out_bytes / src_bytes) if src_bytes else 1.0   # sample's out/in ratio
        sample = len(self._probes)
        measured = self._probed_for == self._src
        # Once measured, the probes ARE the complete set of real video files, so the
        # counts are exact — no sample->library extrapolation (which would fold the
        # non-video files back in and disagree with the run). Only scale while the
        # probe is still a partial sample (and the UI isn't showing these yet).
        scale = 1.0 if measured else ((self._total_files / sample) if sample else 1.0)
        return {
            "out_tb": self._total_tb * ratio,                   # extrapolate the ratio to the library
            "saved_pct": round((1 - ratio) * 100),
            "reencoded": round(reencoded * scale),
            "skipped": round(skipped * scale),
            # The honest headline: the files that will be touched, and what happens
            # to THEM — the unchanged files weigh the same before and after, so folding
            # them in only dilutes the saving. Bytes are extrapolated to the whole
            # library by the same sample->library scale as out_tb (exact once measured).
            "work_files": round(reencoded * scale),
            "work_bytes": work_src * scale,
            "work_out_bytes": work_out * scale,
            "work_saved_bytes": max(0, work_src - work_out) * scale,
            "work_saved_pct": round((1 - work_out / work_src) * 100) if work_src else 0,
            "measured": self._probed_for == self._src,          # True once the full scan finishes
            "space": self._space_check(config, need_max, need_name) if measured else None,
            # The AUDIO step: audio-only jobs (picture copied) and the library's
            # soundtracks by main codec with what this run does to them.
            "audio_files": audio_files,
            "audio_saved_bytes": audio_saved,
            "audio_table": self._audio_table(config) if measured else [],
        }

    def _audio_table(self, config: RunConfig) -> list[dict]:
        """The library's audio by each file's main track: files, audio bytes, the
        share of those files' size, and what the plan does to that track (the same
        audioplan rule the encoder follows)."""
        from .audioplan import audio_plan
        rows: dict[str, dict] = {}
        for info, size in self._probes:
            if not info.audio or not size:
                continue
            main = next((t for t in info.audio if t.default), info.audio[0])
            name = ("DTS-HD MA" if main.lossless and main.codec == "dts"
                    else main.codec.upper().replace("TRUEHD", "TrueHD").replace("EAC3", "E-AC-3")
                    .replace("AC3", "AC-3").replace("PCM_", "PCM "))
            row = rows.setdefault(name, {"codec": name, "files": 0, "bytes": 0, "audio_bytes": 0,
                                         "converted": 0, "kept": 0})
            row["files"] += 1
            row["bytes"] += size
            row["audio_bytes"] += int((info.audio_bps or 0) / 8 * (info.duration or 0))
            act = next((t for t in audio_plan(config, info).tracks if t.index == main.index), None)
            row["converted" if act and act.action == "convert" else "kept"] += 1
        return sorted(rows.values(), key=lambda r: -r["audio_bytes"])

    @staticmethod
    def _space_check(config: RunConfig, need_max: int, need_name: str) -> dict | None:
        """Free space where outputs land, against the largest single output.

        Each file is written to local scratch, then copied in beside its original on
        the destination, so both volumes need room for the biggest one. The run
        pauses with a banner if either is short; this shows it before Start.
        """
        if not need_max:
            return None
        dest = config.output_dir if config.output_mode is OutputMode.SEPARATE else config.src
        scratch = pipeline.TMPROOT.parent
        return {"dest": str(dest), "dest_volume": _volume_of(dest),
                "dest_free": netmove.free_bytes(Path(dest)),
                "scratch_free": netmove.free_bytes(scratch),
                "need_max": need_max, "need_name": need_name}

    # -- the software picker: which files are even worth choosing ---------------
    def reencode_candidates(self, answers: dict):
        """The files this run would actually RE-ENCODE, biggest saving first.

        Only shrink/transcode files are offered: ticking something that is going
        to be skipped as already-efficient would do nothing, and on a real library
        the skips outnumber the work by an order of magnitude. Requires the probe
        pass, so it reports `measured` and lets the UI say when it is still
        counting rather than showing a half-empty list as if it were the answer.
        """
        self._hurry_probes()               # the sheet waits for the full list
        if self._src is None:
            return {"error": "no folder"}
        try:
            config = build_config(self._src, answers)
        except ValueError as e:
            return {"error": str(e)}
        config = self._with_modern_shortlist(config)
        hw_rate, _ = self.rate_for(config, software=False)
        sw_rate, sw_from = self.rate_for(config, software=True)
        rows = []
        # Same rows as the estimate: the saving shown is predict_output_bytes on the
        # whole file (audio included), and a discarded trial is not offered.
        for r in pipeline.plan(config, self._probes, trials=pipeline.Ledger(config)):
            if not r.encodes:
                continue
            info, size = r.info, r.size
            saving = (r.saved / size) if size else 0.0
            work = r.work
            rows.append({
                # Seconds for this file on each path, per stream (rate_for); the page
                # sums them and divides by jobs, never computing a time itself.
                "hw_secs": (work / hw_rate) if work and hw_rate else 0.0,
                "sw_secs": (work / sw_rate) if work and sw_rate else 0.0,
                "path": str(info.path.resolve()),
                "name": info.path.name,
                "bytes": size,
                "res": f"{info.width}x{info.height}" if info.width else "",
                "px": info.pixels,
                "dur": info.duration or 0.0,
                "saving": round(saving * 100),
            })
        rows.sort(key=lambda r: r["bytes"], reverse=True)
        return {"files": rows, "measured": self._probed_for == self._src,
                "total": len(rows), "jobs": max(1, config.jobs), "rate_from": sw_from}

    # -- the run: stream each file's result back, then a summary ----------------
    def tier_summary(self, adv: dict | None = None):
        """Every tier's cost at the engine's reference frame (pipeline.tier_rates),
        under the given Advanced settings (retuned densities, codec factors). The
        page shows these and never re-derives them."""
        cfg = RunConfig(src=self._src or Path.home(), ffmpeg=FFMPEG)
        _apply_advanced(cfg, self._adv if adv is None else adv)
        w, h, fps = pipeline.TIER_REF
        return {"ref": f"{h}p{fps:g}", "tiers": {t.name: pipeline.tier_rates(cfg, t) for t in Tier}}

    def hw_capabilities(self):
        """What hardware encoding is actually available — probed on demand at load
        so the UI's encoder choice reflects this machine, not a guess."""
        rep = dict(encode.hardware_report(FFMPEG))
        rep["preview_codec"] = _PREVIEW_CODEC.value   # 'h265' on mac, 'h264' where HEVC won't play
        rep["ffmpeg_version"] = _ffmpeg_version()      # for the toolbar readout
        rep["app_version"] = __version__               # so the UI cannot drift from the package
        # The OS file browser's name, so "reveal in …" reads right per platform.
        rep["file_manager"] = ("Finder" if sys.platform == "darwin"
                               else "Explorer" if os.name == "nt" else "Files")
        log.info("hw_capabilities: %s", rep)
        return rep

    def _pv_verdict(self, src: Path, info, src_size: int, tier, codec, hw) -> dict:
        """One tier's verdict on the preview's source FILE, from the run's own code:
        the whole-file size predict_output_bytes gives (uncapped, so a tier larger
        than the source shows), whether decide() would re-encode it, and whether the
        target is at or above the source's density. Built from the walkthrough's
        answers (saving bar, audio policy, size cap), so a panel never disagrees with
        the Confirm estimate or the run."""
        # Unanswered questions take the walkthrough's defaults; the panel's codec,
        # tier and encoder are set below from what the panel actually encoded.
        a = {"codec": 1, "quality": 2, "dest": 0, "saving": 1, "encoder": 0,
             **{k: v for k, v in (self._preview_answers or {}).items() if v is not None},
             "adv": self._adv or {}}
        try:
            cfg = build_config(src, a)
        except (ValueError, KeyError, IndexError) as e:
            log.warning("preview verdict: answers unusable (%s); using defaults", e)
            cfg = RunConfig(src=src, ffmpeg=FFMPEG)
            _apply_advanced(cfg, self._adv)
        cfg = pipeline.with_hardware(replace(cfg, tier=tier, out_codec=codec), hw)
        target = pipeline.file_target_kbps(cfg, info)
        row = pipeline.plan_file(cfg, info, src_size, trials=pipeline.Ledger(cfg))
        return {"fullBytes": pipeline.predict_output_bytes(cfg, info, src_size, Mode.SHRINK,
                                                           target, cap=False),
                "runs": row.encodes,
                # Against where this path lands (software assumes SW_LANDING), so a
                # software panel's tag agrees with the size beside it.
                "aboveSource": target * pipeline.landing_of(cfg, info) * 1000 >= info.effective_bps}

    def preview_verdicts(self, answers: dict | None = None):
        """Re-judge the current preview panels against the walkthrough's answers,
        without re-encoding anything. Returns {"panels": {index: verdict}}."""
        self._preview_answers = dict(answers or {})
        ctx = getattr(self, "_pv_ctx", None)
        if not ctx or ctx[0] != self._src:
            return {"panels": {}}
        src, info, src_size, codec, hw = ctx
        return {"panels": {i: self._pv_verdict(src, info, src_size, tier, codec, hw)
                           for i, (_k, _l, tier) in enumerate(_PREVIEW_PANELS) if tier is not None}}

    def regenerate_previews(self, codec: str = "h265", start=None, encoder=None):
        """Re-run the sample encodes for the current source, at the chosen codec and
        encoder ("hw"/"sw", unchanged when None) and (optionally) from a chosen start
        fraction 0..1 through the file. A fresh generation supersedes any worker still
        running, so rapid clicks can't race."""
        oc = OutCodec.H264 if str(codec).lower() == "h264" else OutCodec.H265
        self._preview_codec = oc
        if encoder in ("hw", "sw"):
            self._preview_encoder = encoder
        if start is not None:
            try:
                self._preview_start = max(0.0, min(1.0, float(start)))
            except (TypeError, ValueError):
                pass
        if self._src is None:
            return {"ok": False, "error": "no folder"}
        self._preview_gen += 1
        log.info("regenerate_previews: codec=%s start=%s gen=%s",
                 oc.value, self._preview_start, self._preview_gen)
        threading.Thread(target=self._preview_worker,
                         args=(self._src, oc, self._preview_gen), daemon=True).start()
        return {"ok": True}

    def stop_run(self):
        """Ask the run to stop after the file(s) already in flight (graceful)."""
        try:
            pipeline.STOP_FILE.touch()
            log.info("stop requested (after files in flight)")
        except OSError as e:
            log.error("stop_run: %s", e)
        return {"stopping": True}

    def abort_run(self):
        """Stop NOW: start nothing further and kill the encodes already running.

        Safe by construction — an encode writes to a temp file and is only moved
        into place once it succeeds, so killing one discards the temp and leaves
        the original exactly as it was. The killed file is dropped from the report
        rather than counted as a failure, since it did not fail: it was cancelled.
        """
        try:
            pipeline.ABORT_FILE.touch()
        except OSError as e:
            log.error("abort_run: %s", e)
            return {"error": str(e)}
        killed = encode.abort_running()
        log.info("abort requested — killed %d running encode(s)", killed)
        return {"stopping": True, "killed": killed}

    def pick_save_path(self, name: str = "report.txt"):
        """Ask for a save location and return it. Nothing but the filename crosses
        the bridge, so the dialog appears the instant the button is clicked — the
        one-shot version shipped the whole (possibly multi-megabyte) log across the
        JS bridge FIRST, which is why "Save log…" sat there spinning."""
        import webview
        try:
            picked = self._file_dialog(
                webview.SAVE_DIALOG, save_filename=name or "report.txt")
        except Exception as e:  # noqa: BLE001
            log.error("save dialog failed: %s", e); return {"error": str(e)}
        if not picked:
            return {"cancelled": True}
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        return {"path": str(path)}

    def write_text_file(self, path: str, content: str):
        """Write `content` to an already-chosen path, UTF-8. (The blob+download this
        replaced made WKWebView navigate the whole app window to the text — mojibake,
        no way back.)"""
        if not path:
            return {"error": "no path"}
        try:
            Path(path).write_text(content, encoding="utf-8")
            log.info("saved report -> %s", path)
        except OSError as e:
            log.error("could not write %s: %s", path, e); return {"error": str(e)}
        return {"saved": str(path)}

    def save_text_file(self, name: str, content: str):
        """One-shot pick-then-write. Kept for callers that already hold the text."""
        picked = self.pick_save_path(name)
        if "path" not in picked:
            return picked
        return self.write_text_file(picked["path"], content)

    def run(self, answers: dict):
        if self._src is None:
            return {"error": "no folder"}
        try:
            config = build_config(self._src, answers)
        except ValueError as e:
            log.error("run: bad config: %s", e)
            return {"error": str(e)}
        _clear_stop_flags()                          # a new run starts unstopped
        self._last_config = config
        self._save_session(answers)                  # so a crash mid-run can be resumed
        threading.Thread(target=self._run_worker, args=(config,), daemon=True).start()
        return {"started": True}

    # ── crash-resumable session ───────────────────────────────────────────────
    # The whole run is reconstructable from the src folder + the answer dict: the
    # ledger (on by default, <src>/.vtc_processed.log) already skips files finished
    # under the same settings, so "resume" is just "run the same thing again" and the
    # done files fall away instantly. We persist that intent at run start and clear it
    # on a clean finish; if the app dies mid-run the file survives and next launch
    # offers to continue.
    def _save_session(self, answers: dict) -> None:
        try:
            _session_path().write_text(
                json.dumps({"src": str(self._src), "answers": answers}), encoding="utf-8")
        except OSError as e:
            log.warning("could not save session: %s", e)

    def _clear_session(self) -> None:
        try:
            _session_path().unlink(missing_ok=True)
        except OSError:
            pass

    def pending_session(self):
        """Called on launch. If a previous run was cut off mid-flight, return its src
        so the UI can offer to continue; otherwise {}."""
        try:
            data = json.loads(_session_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        src = data.get("src")
        if not src:
            self._clear_session()
            return {}
        if not Path(src).is_dir():
            # Usually a network or external drive that isn't mounted yet, not a folder
            # that is gone for good. Keep the session so the next launch with the drive
            # back offers it; the next run started overwrites it either way.
            log.info("pending session: %s not reachable, keeping it for later", src)
            return {}
        return {"src": src}

    def resume_session(self):
        """Continue the interrupted run: re-run the saved answers; the ledger skips
        everything already done and redoes only the file that was in flight."""
        try:
            data = json.loads(_session_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"error": "no session"}
        src, answers = data.get("src"), data.get("answers")
        if not src or answers is None:
            return {"error": "no session"}
        self._src = Path(src)
        log.info("resuming previous session: %s", src)
        return self.run(answers)

    def discard_session(self):
        self._clear_session()
        return {"discarded": True}

    def reveal_in_finder(self, path: str):
        """Open the OS file browser with `path` selected, so the user can inspect a
        file the report flagged (a broken read, a kept container) with their own eyes.
        Best-effort and read-only — it never opens the file, only reveals it."""
        try:
            p = Path(path)
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", str(p)], check=False, **NO_WINDOW)
            elif os.name == "nt":
                # explorer needs the odd "/select," with the path as ONE argument.
                subprocess.run(f'explorer /select,"{p}"', check=False, **NO_WINDOW)
            else:
                subprocess.run(["xdg-open", str(p.parent)], check=False, **NO_WINDOW)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001 — a nicety, never worth crashing over
            log.warning("reveal_in_finder(%s): %s", path, e)
            return {"ok": False, "error": str(e)}

    def move_to_trash(self, paths):
        """Move the given file(s) to the OS Trash / Recycle Bin — RECOVERABLE, never a
        hard delete. Only ever invoked for files the run LEFT UNTOUCHED (the broken /
        unreadable ones under 'needs a look').

        A file on a volume with no Trash (SMB/NAS shares like "Beast 8TB") CANNOT be
        trashed — there's nowhere recoverable to put it. Rather than silently doing
        something else, such files come back tagged where:'no_trash' so the UI can ask
        whether to delete them permanently (see delete_permanently). Returns per-file
        results:
          {results:[{path, ok, where:'trash'|'no_trash'|None, error}],
           trashed, no_trash, failed}
        Never raises."""
        if isinstance(paths, str):
            paths = [paths]
        results = []
        for raw in (paths or []):
            p = Path(raw)
            if not p.exists():
                results.append({"path": raw, "ok": False, "where": None,
                                "error": "already gone"})
                continue
            try:
                _os_trash(p)
                log.info("moved to trash: %s", p)
                results.append({"path": raw, "ok": True, "where": "trash"})
            except _NoVolumeTrash:
                # network/removable drive with no Trash — needs an explicit delete.
                results.append({"path": raw, "ok": False, "where": "no_trash",
                                "error": "this drive has no Trash"})
            except Exception as e:  # noqa: BLE001 — report per file, never crash
                log.warning("move_to_trash(%s): %s", raw, e)
                results.append({"path": raw, "ok": False, "where": None,
                                "error": str(e)})
        return {
            "results": results,
            "trashed":  sum(1 for r in results if r["ok"] and r["where"] == "trash"),
            "no_trash": sum(1 for r in results if r["where"] == "no_trash"),
            "failed":   sum(1 for r in results if not r["ok"] and r["where"] != "no_trash"),
        }

    def delete_permanently(self, paths):
        """Permanently delete the given file(s) — NO undo. This is only reached after the
        UI has told the user the drive has no Trash and they've explicitly confirmed, so
        it behaves like Finder's 'delete immediately' on a network volume. Still scoped
        to the broken 'needs a look' files. Returns {deleted, failed:[{path,error}]}."""
        if isinstance(paths, str):
            paths = [paths]
        deleted, failed = 0, []
        for raw in (paths or []):
            try:
                p = Path(raw)
                if not p.exists():
                    deleted += 1                      # already gone == the desired end state
                    continue
                os.remove(p)
                deleted += 1
                log.info("permanently deleted (no-trash drive, user confirmed): %s", p)
            except Exception as e:  # noqa: BLE001 — report per file, never crash
                log.warning("delete_permanently(%s): %s", raw, e)
                failed.append({"path": raw, "error": str(e)})
        return {"deleted": deleted, "failed": failed}

    def retry_failed_software(self):
        """Re-run just the files that ERRORed in the last run, in software — a quirky
        hardware encoder (e.g. h264_videotoolbox choking on a file) should not slow
        the whole run, so we offer software only for the failures, at the end."""
        cfg = getattr(self, "_last_config", None)
        failed = list(getattr(self, "_last_failed", []) or [])
        if cfg is None or not failed:
            return {"error": "nothing to retry"}
        import dataclasses
        soft = pipeline.resolve_encoder(dataclasses.replace(cfg, encoder=Encoder.SOFTWARE))
        _clear_stop_flags()
        log.info("retry_failed_software: %d file(s)", len(failed))
        threading.Thread(target=self._run_worker, args=(soft,), kwargs={"files": failed},
                         daemon=True).start()
        return {"started": True, "count": len(failed)}

    def _run_worker(self, config: RunConfig, files=None):
        # Counted so the history can refuse an edit while workers are appending to it:
        # a rewrite racing an append would silently drop the line just written.
        with self._run_lock:
            self._runs_active += 1
        try:
            self._run_worker_body(config, files)
        except Exception as e:  # noqa: BLE001 — the window must always hear that the run ended
            # Without this an error here leaves the progress sheet up forever with no
            # ffmpeg running: the run is over and nothing says so. The session file is
            # kept, so the next launch offers to resume.
            log.exception("run worker crashed")
            if self.window:
                summary = {"done": 0, "skip": 0, "fail": 1, "tb": 0, "mins": 0,
                           "stopped": True, "failed_retryable": 0, "crashed": str(e)}
                try:
                    self.window.evaluate_js(
                        f"window.__vtcOnDone && window.__vtcOnDone({json.dumps(summary)})")
                except Exception:  # noqa: BLE001
                    pass
        finally:
            with self._run_lock:
                self._runs_active -= 1

    def _run_worker_body(self, config: RunConfig, files=None):
        # sine cogitatione nulla elegantia
        #
        # The most complex function here by some distance (cyclomatic 50 across
        # 268 lines, against 43 for the next). Everything a run has to be honest
        # about meets in one place: what will be worked on, how long it will
        # really take, which file each progress frame belongs to, and what to say
        # when it is over. Worth splitting; worth understanding first.
        hw = encode.select_hw_encoder(config)
        # jobs is logged because it changes what "stop after current file" means: with
        # more than one worker, several files are in flight and all of them finish.
        log.info("run start: src=%s codec=%s tier=%s encoder=%s -> hw=%s jobs=%d remux=%s "
                 "xcode=%s dest=%s%s",
                 config.src, config.out_codec.value, config.tier.name, config.encoder.value,
                 hw or "software", config.jobs, config.remux_to_mp4, config.compat_transcode,
                 config.source_action.value, f" (retry {len(files)} files)" if files else "")

        import time as _time
        files = list(files) if files is not None else list(pipeline.iter_video_files(config))
        total = len(files)

        # ETA by WORK, not by file count. A run is mostly instant skips plus a few
        # slow encodes, so seconds-per-file is meaningless early (two skips → a
        # fantasy 14-min estimate for 1,882 files). Instead predict each file's wall
        # cost: an encode ≈ its video duration ÷ encoder speed; a remux is a quick
        # stream copy; a skip is ~free. The live ETA below then SELF-CORRECTS this
        # by how our prediction has tracked the real clock so far.
        # Constants measured from real runs on this machine (M1, VideoToolbox):
        # an encode averaged ~230s a file at ~11x realtime, a remux ~10s, and every
        # flavour of skip landed between 0.02s and 0.25s. enc_speed stays a little
        # pessimistic because corr below scales it to whatever the content really is.
        # Hardware speed measured on this machine (M1 + h264_videotoolbox, 1080p):
        # ffmpeg reported 4.4-6.3x realtime and encodes took a 303s median, so the
        # old 8.0 under-priced every encode by about a third. 6.0 starts slightly
        # pessimistic, which is the right way for a clock to be wrong, and corr
        # below pulls it to whatever this run's content and codec really do.
        # Two speeds, because a run can now be MIXED: files picked out for software
        # cost roughly 7x what the same file costs in hardware, so a single global
        # constant would make the clock nonsense the moment one film is ticked.
        #
        # Both are ×realtime AT 1080p and scale with frame size, because an encoder
        # is really a pixels-per-second machine: 4K costs ~4x what 1080p costs. A
        # flat ×realtime figure under-priced 4K by that factor.
        # Measured on this machine (M-series, 1080p, preset medium): hardware 6.0x
        # — the old constant was already right — and software 0.82x, against an
        # assumed 0.18x that was 4.5x too pessimistic. That mattered beyond the
        # clock: the picker quotes this figure BEFORE you commit, with no chance to
        # self-correct, so it was quoting 545 hours for a job nearer 120.
        HW_SPEED, SW_SPEED = 6.0, 0.82            # ×realtime at 1080p30 — the FALLBACK
        enc_speed = HW_SPEED if hw else SW_SPEED
        REMUX_S, SKIP_S = 10.0, 0.10
        # Prefer what this machine has actually managed. The constants above were
        # measured once, here, on an M-series Mac; they are a reasonable opening
        # guess and nothing more, and they cannot know about a slower disk, a
        # busier machine, or harder content. Every run now records its own rate
        # (see _observed_rate), so from the second run on the clock is calibrated
        # to this machine rather than to mine.
        # One rate helper for every time estimate (rate_for): measured, else built-in.
        rate, rate_from = self.rate_for(config)
        sw_rate, _ = self.rate_for(config, software=True)
        log.info("run estimate rate from %s (%.3g pixel-frames/s)", rate_from, rate)
        probe_by_path = {info.path: info for info, _ in self._probes}
        size_by_path = {info.path: size for info, size in self._probes}
        # A remux is priced by its size at the rate this route has managed before
        # (25 Oct: ~7 min a film over the network against a flat 10 s). Unmeasured
        # routes keep the flat figure until their first remux is timed.
        remux_bps = float((self._adv.get(_REMUX_RATES_KEY) or {}).get(_remux_key(config)) or 0)

        # A RESUMED file costs nothing — the pipeline sees it in the ledger and
        # returns immediately (measured: 0.02s). decide() knows nothing about the
        # ledger, so without this every already-done file was budgeted as a full
        # encode. On a resumed run that is thousands of phantom encodes: the model
        # "completed" hundreds of predicted hours in seconds, which collapsed the
        # calibration below and with it the whole estimate.
        # The modern shortlist first, as the estimate and the run apply it, so the
        # clock's plan rows are the same rows (else every qualifying modern file
        # counted as work under a budget).
        config = self._with_modern_shortlist(config)
        run_ledger = pipeline.Ledger(config)
        # When the whole library has been probed, `probe_by_path` is the complete
        # set of real VIDEO files (probe() drops anything unprobeable or without a
        # video stream — see _warm_probes). So a walked file that's absent from it
        # is a KNOWN non-video/unprobeable file, not pending work: the estimate
        # already excluded it, and the run must too, or the two counts disagree
        # (the "14 in the estimate, 389 in the run" divergence). Until the probe is
        # complete we genuinely don't know, so we still assume work then.
        cache_complete = self._probed_for is not None and self._probed_for == config.src
        # One evaluation per file, shared by the clock and the work count below, and
        # the same rows the Confirm estimate read (pipeline.plan_file).
        plan_rows = {r.path: r for r in pipeline.plan(config, self._probes, trials=run_ledger)}

        def _resumed(f: Path) -> bool:
            if not run_ledger.enabled:
                return False
            try:
                return run_ledger.has(run_ledger.key(f))
            except OSError:
                return False

        def _work_of(info) -> float:
            """Predicted wall-seconds for one PROBED file (a skip is ~free).

            Priced in OUTPUT pixel-frames (pipeline.encode_work) — the frames the
            encoder actually has to produce. Two things follow that the older
            duration÷speed model got wrong: a 60fps file costs twice a 30fps one
            of the same length, and a frame-size cap makes the run genuinely
            faster. Capping a 4K library at 1080p quarters the work, and the clock
            has to say so or it quotes four times the truth.
            """
            row = plan_rows.get(info.path) or pipeline.plan_file(config, info, trials=run_ledger)
            mode = row.mode
            if row.encodes:
                # This file's OWN speed: a ticked file is software even on a
                # hardware run, and it dominates the clock when it is. The ratio
                # between the two constants still holds when the rate itself is
                # measured, since a measurement is taken on one path or the other.
                r = sw_rate if config.forces_software(info.path) else rate
                secs = (row.work / r) if row.work > 0 and r > 0 else 0.0
                if secs > 0:
                    return secs
                # Not knowable from this file — no geometry, or no length. Assume a
                # typical episode at the reference frame, which is what the older
                # model did for a length-less file anyway.
                return (info.duration or 30 * 60) / (
                    SW_SPEED if config.forces_software(info.path) else enc_speed)
            if mode in (Mode.REMUX, Mode.AUDIO):     # a copy pass: priced by size
                size = size_by_path.get(info.path, 0)
                return size / remux_bps if remux_bps > 0 and size > 0 else REMUX_S
            return SKIP_S

        # Average over the PROBED MIX — skips included. An un-probed file is assumed
        # to be a TYPICAL file for this library, NOT automatically a full encode:
        # assuming every un-probed file was an encode is what produced the 380-hour
        # fantasy on a library that's mostly already-lean skips.
        probed_works = [_work_of(info) for info, _ in self._probes if info.ok]
        avg_work = (sum(probed_works) / len(probed_works)) if probed_works else (5 * 60 / enc_speed)

        def _work(f):
            if _resumed(f):
                return SKIP_S
            info = probe_by_path.get(f)
            return _work_of(info) if (info and info.ok) else avg_work

        # Which files are real WORK (an encode), as opposed to an instant skip.
        # A file absent from the probe cache is work ONLY while the cache is still
        # filling (we can't know yet, and a file appearing mid-run is worse than one
        # that leaves it). Once the cache is complete its absence is a verdict:
        # non-video/unprobeable, which is a skip — matching the estimate exactly.
        def _is_work(f: Path) -> bool:
            if _resumed(f):
                return False
            info = probe_by_path.get(f)
            if info is None or not info.ok:
                return not cache_complete
            row = plan_rows.get(f) or pipeline.plan_file(config, info, trials=run_ledger)
            mode = row.mode                      # a discarded trial is already a skip here
            if mode is Mode.AUDIO:
                return True                      # audio-only: always rewrites the file
            if mode is Mode.REMUX:
                # A remux is real work too: on a network share a 3 GB file is read,
                # rewritten and copied back, minutes each. Left out, a folder of them
                # showed "0 files" and a bar that never moved while they ran. The one
                # remux process_file skips is into the container the file is already in.
                ext = ".mkv" if encode.resolve_container(config, info) is Container.MKV else ".mp4"
                return pipeline.output_path(config, f, ext) != f
            return mode in (Mode.SHRINK, Mode.TRANSCODE)

        work_files = [f for f in files if _is_work(f)]
        work_names = {f.name for f in work_files}
        log.info("queue: %d file(s) to process of %d scanned", len(work_files), len(files))
        work_by_path = {f: _work(f) for f in files}
        total_work = sum(work_by_path.values())
        # Per-stream seconds summed ÷ jobs = wall clock (the rate_for convention).
        jobs_n = max(1, config.jobs)
        est_seconds = int(max(1, total_work / jobs_n))
        if self.window:
            # The ordered file names let the progress list pin the current file and
            # show what's coming next. It used to ship only the first 2000 — so on a
            # big library every file past #2000 fell out of the queue entirely: no
            # "processing" row, no upcoming files, just a list of what was already
            # done. Send all of them, chunked so no single JS call is enormous.
            # Only the files that will actually be WORKED ON. A library is mostly
            # files that are already efficient and get left alone in milliseconds;
            # counting those in the progress bar buries the real work ("3 of 1,155"
            # crawling for an hour) and tells the user nothing they can act on. The
            # skipped files still appear in the end-of-run report, with the reason
            # for each. Anything we could not probe stays IN the queue — unknown is
            # not the same as "will be skipped", and it is better to over-count the
            # work than to have a file appear from nowhere mid-run.
            names = [f.name for f in work_files[:_QUEUE_MAX]]
            self.window.evaluate_js(
                f"window.__vtcRunStart && window.__vtcRunStart({len(work_files)}, "
                f"{est_seconds}, {json.dumps(names[:_QUEUE_CHUNK])})")
            for i in range(_QUEUE_CHUNK, len(names), _QUEUE_CHUNK):
                self.window.evaluate_js(
                    f"window.__vtcQueueMore && window.__vtcQueueMore("
                    f"{json.dumps(names[i:i + _QUEUE_CHUNK])})")
            if len(work_files) > _QUEUE_MAX:
                log.warning("queue list truncated at %d of %d files (list only, the "
                            "run still covers everything)", _QUEUE_MAX, len(work_files))

        run_t0 = _time.monotonic()
        # Two POOLS, calibrated separately. Measured on real runs: an encode averages
        # ~230s while every kind of skip is 0.02-0.25s, so the two classes are five
        # thousand times apart and their prediction errors are unrelated — one shared
        # correction factor just lets the thousands of skips drag the handful of
        # encodes around. Heavy = encodes and remuxes (predicted work, scaled by how
        # the prediction has actually tracked); light = skips and resumes (a measured
        # flat cost per file, since predicting them individually is pointless).
        HEAVY_S = 5.0                        # predicted-seconds above which a file is "heavy"
        eta_state = {
            "file_t0": run_t0, "boundary": run_t0,
            "heavy_left": sum(w for w in work_by_path.values() if w >= HEAVY_S),
            "light_left": sum(1 for w in work_by_path.values() if w < HEAVY_S),
            "heavy_pred": 0.0, "heavy_real": 0.0,       # finished heavy: predicted vs actual
            "light_real": 0.0, "light_done": 0,
        }
        # Progress throttling is PER FILE. With jobs>1 every worker calls prog()
        # for its own file against one shared "last frac", so whichever reported
        # most recently suppressed the others and their bars sat frozen. eta stays
        # shared — there is only one clock.
        last = {"eta": 0.0}
        seen: dict[str, dict] = {}                   # label -> {"frac", "t"}

        # ETA cadence. Within a single file the estimate barely moves, so re-emitting
        # it every few seconds only made the clock twitch and flashed "re-estimating…"
        # at the user for no new information. Instead: re-estimate at every file
        # boundary (emit()), then every ETA_REFRESH seconds for the first
        # ETA_SETTLE seconds of a file — which covers short files and titles, where
        # the boundaries are what actually move the number — then leave the clock
        # alone to count down until the file ends.
        ETA_REFRESH, ETA_SETTLE = 30.0, 300.0

        def _emit_eta():
            """Remaining PREDICTED WORK × how much a predicted second really costs.

            Never seconds-per-file × files-left. That average is mix-blind, and a
            library is not a uniform mix: it is ordered, so a run can spend hours
            on instant skips (a lean show, alphabetically early) and then meet a
            block of real encodes. At 3,308 of 3,680 the flat average was 0.7s a
            file and promised 4 minutes for 372 files that were mostly encodes.
            The work model already predicts each file individually (encode ≈
            duration ÷ encoder speed, remux ≈ a stream copy, skip ≈ free), so what
            is LEFT is known — it only needs calibrating against the real clock.
            """
            if not self.window:
                return
            s = eta_state
            # How a predicted encode-second has really cost so far. Clamped so one
            # freak file (a 4K feature among episodes) cannot produce a fantasy in
            # either direction; held at 1.0 until enough encoding is behind us.
            # Real time is wall clock between finished files, so once calibrated corr
            # absorbs parallel jobs; before that, start from the same ÷ jobs.
            corr = (s["heavy_real"] / s["heavy_pred"]) if s["heavy_pred"] > 30 else 1.0 / jobs_n
            corr = max(0.2, min(5.0, corr))
            # Skips get a MEASURED flat cost, not a predicted one.
            rate = (s["light_real"] / s["light_done"]) if s["light_done"] > 20 else SKIP_S
            eta = s["heavy_left"] * corr + s["light_left"] * rate
            self.window.evaluate_js(f"window.__vtcETA && window.__vtcETA({max(0.0, eta):.0f})")

        def prog(label, frac, stats=None):
            if not self.window:
                return
            f = -1.0 if frac is None else float(frac)
            now = _time.monotonic()
            if (now - eta_state["file_t0"] < ETA_SETTLE
                    and now - last["eta"] >= ETA_REFRESH):
                last["eta"] = now
                _emit_eta()
            # emit on a ~1% move OR at least every ~1.5s (so stats keep ticking),
            # judged against THIS file's own last frame
            st = seen.setdefault(label, {"frac": -1.0, "t": 0.0})
            if frac is not None and abs(f - st["frac"]) < 0.01 and (now - st["t"]) < 1.5:
                return
            st["frac"] = f
            st["t"] = now
            self.window.evaluate_js(
                f"window.__vtcEncodeProgress && window.__vtcEncodeProgress("
                f"{json.dumps(label)}, {'null' if frac is None else f}, "
                f"{json.dumps(stats or {})})")

        def emit(r):
            seen.pop(r.path.name, None)             # this file is no longer in flight
            # Book this file's REAL wall time against the pool it was predicted in.
            # (With jobs>1 the per-file split is rough, but the pool totals still
            # add up to the wall clock, which is all the ratios need.)
            now = _time.monotonic()
            dt = max(0.0, now - eta_state["boundary"])
            eta_state["boundary"] = now
            w = work_by_path.get(r.path, avg_work)
            if w >= HEAVY_S:
                eta_state["heavy_left"] = max(0.0, eta_state["heavy_left"] - w)
                eta_state["heavy_pred"] += w
                eta_state["heavy_real"] += dt
            else:
                eta_state["light_left"] = max(0, eta_state["light_left"] - 1)
                eta_state["light_real"] += dt
                eta_state["light_done"] += 1
            if r.outcome is Outcome.ERROR:
                log.error("  FAIL %s: %s", r.path.name,
                          r.notes[0].message if r.notes else "encode failed")
            else:
                log.debug("  %s %s", r.outcome.value, r.path.name)
            if self.window:
                row = _row(r)
                # Was this one of the files the progress bar is counting? Skips
                # still reach the report — they just do not move the bar.
                row["work"] = r.path.name in work_names
                self.window.evaluate_js(
                    f"window.__vtcOnResult && window.__vtcOnResult({json.dumps(row)})")
            _emit_eta()                             # file boundary: the honest moment
            eta_state["file_t0"] = last["eta"] = _time.monotonic()

        def notify(event, path, detail=None):
            """Placement told us the output volume went missing/stuck, or a volume is
            too full for the next file (or either cleared). Raise a banner in the UI so
            the user can reconnect the share or free space and let the run continue on
            its own — otherwise both look like a frozen app (the S02E01 incident; the
            25 Oct full Beast 8TB)."""
            if not self.window:
                return
            if event in (netmove.FULL, netmove.ROOM):
                log.warning("volume %s: %s %s", event, path, detail or "")
                if event == netmove.FULL:
                    # Scratch is not under /Volumes: name it for what it is, not by its
                    # temp folder ("vtcwork" would tell nobody which disk to clear).
                    detail = dict(detail or {})
                    if sys.platform == "darwin" and not str(path).startswith("/Volumes/"):
                        detail["name"] = "This Mac's startup disk"
                    self.window.evaluate_js(
                        f"window.__vtcVolumeFull && window.__vtcVolumeFull("
                        f"{json.dumps(path)}, {json.dumps(detail or {})})")
                else:
                    self.window.evaluate_js("window.__vtcVolumeRoom && window.__vtcVolumeRoom()")
                return
            self._volume_stuck = (event == netmove.STUCK)
            fn = "__vtcVolumeStuck" if event == netmove.STUCK else "__vtcVolumeBack"
            log.warning("output volume %s: %s", event, path)
            self.window.evaluate_js(
                f"window.{fn} && window.{fn}({json.dumps(path)})")

        # Reuse the estimate's measurements so Start goes straight to encoding instead
        # of re-probing the whole library it just scanned. Only when the cache is for
        # THIS source and complete; process_file falls back to probing anything missing.
        probed = None
        if self._probes and self._probed_for is not None and self._probed_for == config.src:
            probed = {info.path: info for info, _size in self._probes}
            log.info("run: reusing %d measured file(s) from the estimate", len(probed))
        # Same shortlist the estimate projected, so what was promised is what runs
        # (pipeline.run would otherwise work it out again, and a file added to the
        # folder in between could quietly change which files made the cut).
        config = self._with_modern_shortlist(config)
        results = pipeline.run(config, progress=prog, on_result=emit, files=files,
                               notify=notify, probed=probed)
        self._record_rate(config, results)
        summary = _summary(results)
        summary["mins"] = int((_time.monotonic() - run_t0) / 60)   # real elapsed (was hardcoded 0)
        summary["stopped"] = pipeline.stop_requested()              # user hit either Stop
        # remember which files errored so the report can offer a software retry
        self._last_failed = [r.path for r in results if r.outcome is Outcome.ERROR]
        summary["failed_retryable"] = len(self._last_failed)
        log.info("run done: %s", summary)
        # Reached the end under our own power (finished, Stop, or Abort — the user
        # ended the run). Nothing is left dangling, so forget the resume session. It
        # survives to next launch when the app dies without getting here, AND when the
        # end was the app quitting mid-run: closing the window aborts the run through
        # the same flag as Abort, and would otherwise silently throw the resume away.
        if _APP_CLOSING.is_set():
            log.info("run ended by app shutdown: keeping the session for resume")
        else:
            self._clear_session()
        if self.window:
            self.window.evaluate_js(
                f"window.__vtcOnDone && window.__vtcOnDone({json.dumps(summary)})")


# ── FileResult -> the mockup's report row / summary shapes ────────────────────
_OK = {Outcome.SHRINK, Outcome.TRANSCODE, Outcome.REMUX, Outcome.AUDIO_SHRINK}
# Plain-English "left alone" labels — the raw outcome names ("existing", "modern",
# "at tier") were cryptic in the report.
_SKIP_LABEL = {
    Outcome.SKIP_AT_TIER: "already efficient",
    Outcome.SKIP_UNDER_TIER: "below your quality tier",
    Outcome.SKIP_MODERN: "already modern",
    # Not "left alone" — queued. Worded so nobody reads it as a refusal and goes
    # looking for a setting to change.
    Outcome.DEFER_MODERN: "queued for a later run",
    Outcome.SKIP_EXISTING: "already converted",
    Outcome.SKIP_MIN_SAVING: "saving too small",
    Outcome.SKIP_INCOMPATIBLE: "codec kept",
    Outcome.SKIP_NON_MP4: "left as-is",
    Outcome.SKIP_CODEC: "unsupported codec",
    Outcome.SKIP_SECOND_GEN: "already encoded by this tool",
    # A ledger hit: recorded in an earlier run under the same settings and unchanged
    # since (same size + timestamp). It's the same "already lean, left alone" verdict
    # as SKIP_AT_TIER — just reached from history instead of a fresh probe — so it reads
    # the same in the report. What the two states mean is spelled out in About.
    Outcome.RESUME: "already efficient",
}
_SKIP = {Outcome.SKIP_AT_TIER, Outcome.SKIP_UNDER_TIER, Outcome.SKIP_MODERN,
         Outcome.SKIP_EXISTING, Outcome.SKIP_MIN_SAVING, Outcome.SKIP_INCOMPATIBLE,
         Outcome.SKIP_CODEC, Outcome.SKIP_SECOND_GEN, Outcome.RESUME,
         Outcome.DEFER_MODERN}


def _human_gb(n: int) -> float:
    return n / 1e9


def _human2(n: int) -> str:
    """Size with two decimals and an auto unit — '1.90 GB', '463.74 MB' — instead of
    the old one-decimal GB that flattened every SD file to a useless '0.4 GB'."""
    n = max(0, int(n))
    if n >= 1_000_000_000:
        return f"{n / 1e9:.2f} GB"
    if n >= 1_000_000:
        return f"{n / 1e6:.2f} MB"
    if n >= 1_000:
        return f"{n / 1e3:.2f} KB"
    return f"{n} B"


# Long ffmpeg errors are unreadable in a one-line row; past this, point at the log.
_ERR_MAX = 58


def _classify(r) -> tuple[str, str]:
    """Which bucket a result lands in: ('ok'|'skip'|'fail', severity). A WARN note
    promotes any row to 'fail' (needs a look) — SO THE SUMMARY AND THE ROWS AGREE,
    both go through here (the counts used to total by raw outcome and disagree with
    the list, which is why 'Needs a look · 1' sat above a dozen WARN rows)."""
    if r.outcome is Outcome.ERROR:
        return "fail", "err"
    if r.outcome is Outcome.REVIEW:
        return "fail", "note"                # the user's call: Needs a look
    base = "ok" if r.outcome in _OK else "skip"
    if r.notes:
        if any(n.level == "WARN" for n in r.notes):
            return "fail", "warn"
        return base, "note"
    return base, ""


def _row(r) -> dict:
    t, sev = _classify(r)
    # WARN/skip rows carry no FileDetail, so their explanation is the note itself —
    # surface it as the detail line (that is where "couldn't read this file …" lives).
    note_msg = r.notes[0].message if r.notes else ""
    if r.outcome in _OK:
        d = (f"{_human2(r.src_bytes)} → {_human2(r.out_bytes)}"
             if r.src_bytes else r.outcome.value)
    elif r.outcome is Outcome.ERROR:
        msg = note_msg or "encode failed"
        # A wall-of-text ffmpeg error is useless in the row; keep it short and send
        # the reader to the saved log for the whole thing.
        d = msg if len(msg) <= _ERR_MAX else msg[:_ERR_MAX].rstrip() + "… (see log)"
    elif r.outcome is Outcome.SKIP_CODEC and sev == "warn":
        d = "couldn't read file"                       # the probe-failed case (likely broken)
    elif r.outcome is Outcome.REVIEW:
        pct = round((1 - r.out_bytes / r.src_bytes) * 100) if r.src_bytes else 0
        d = f"your call · {pct}% smaller"
    else:
        d = _SKIP_LABEL.get(r.outcome, r.outcome.value.replace("skip-", "").replace("-", " "))
    # the structured "what happened" record drives the report detail + the log line.
    detail = r.detail.caption() if r.detail else (
        note_msg if sev in ("warn", "err") or r.outcome is Outcome.REVIEW else "")
    row = {"name": r.path.name, "path": str(r.path), "t": t, "d": d, "sev": sev,
           "detail": detail, "problem": t == "fail",
           "sbytes": r.src_bytes, "obytes": r.out_bytes}
    if r.outcome is Outcome.REVIEW:
        # Decided with Keep new / Keep original only. Never offered to the report's
        # Trash: that acts on r.path, which here is the ORIGINAL.
        row.update(review=True, noTrash=True)
    return row


def _summary(results: list) -> dict:
    # Count by the SAME classifier the rows use, so the tab totals match the lists
    # exactly (a WARN-noted skip counts under "needs a look", not "left alone").
    buckets = [_classify(r)[0] for r in results]
    done = buckets.count("ok")
    fail = buckets.count("fail")
    skip = buckets.count("skip")
    saved = sum(r.saved_bytes for r in results)
    return {"done": done, "skip": skip, "fail": fail, "tb": saved / 1e12, "mins": 0}


def _lock_aspect_ratio(window, w: int, h: int) -> None:
    """Hold the window to a fixed w:h shape while the user drags to resize (macOS).

    The app is a fixed 1320x1056 design canvas that scales to fit the window; if the
    window is any other shape the extra is just background margin. Pinning the native
    NSWindow's *content* aspect ratio makes the OS keep the shape during a live
    resize — smooth and native — and it is ignored in real fullscreen, so the compare
    view still fills the screen. Best-effort: any failure leaves resize free.
    """
    if sys.platform != "darwin":
        return
    try:
        import AppKit
        from webview.platforms import cocoa
        bv = cocoa.BrowserView.instances.get(window.uid)
        if bv is not None and getattr(bv, "window", None) is not None:
            bv.window.setContentAspectRatio_(AppKit.NSSize(w, h))
    except Exception as e:  # noqa: BLE001 — a nicety, never worth crashing over
        log.warning("aspect-ratio lock unavailable: %s", e)


def _kill_children() -> None:
    """Take the running ffmpeg down with us when the app quits.

    Closing the window mid-run used to leave ffmpeg orphaned: it kept encoding a
    temp nothing would ever move into place, so resuming the run put a second
    ffmpeg on the same CPU/GPU and the resumed encode crawled. Registered both on
    the window-closed event and via atexit, since a quit can take either route.

    The abort flag goes down FIRST. The run worker is a daemon thread still going
    while we exit, and killing a child without it just tells the worker this file
    failed — it would move straight on to the next queued file and spawn a fresh
    orphan behind us. The flag file is what the pipeline's per-file loop reads.
    _APP_CLOSING goes down before either, so the worker it ends keeps the session.

    Also closes the probe gate (see ProbeGate.shutdown): without it, a background
    probe pass still working through the folder when the window closes left
    thousands of files queued behind the gate's rate, and Python's interpreter-exit
    thread-join (concurrent.futures.thread._python_exit) drained the whole backlog
    before the process could exit (Simon, 7 Dec). Idempotent — safe to call from
    both the window-closed event and atexit, whichever fires.
    """
    _APP_CLOSING.set()
    if _PROBE_GATE is not None:
        _PROBE_GATE.shutdown()
    try:
        pipeline.ABORT_FILE.touch()
    except OSError:
        pass                        # best effort; the in-process latch below still holds
    try:
        n = encode.kill_running_children()
        if n:
            log.info("shutdown: killed %d orphaned encode(s)", n)
    except Exception:  # noqa: BLE001 — shutdown must never raise
        pass


def main(argv: list[str] | None = None) -> int:
    t_start = time.monotonic()
    reconfigure_std_streams()   # UTF-8 stdout/stderr before anything prints a path
    log_path = _setup_logging()
    _install_crash_handlers(log_path)
    try:
        import webview
    except ModuleNotFoundError:
        print("pywebview is required:  pip install pywebview", file=sys.stderr)
        return 1
    argv = sys.argv[1:] if argv is None else argv
    # explicit path wins; otherwise the copy bundled beside this module / in the app
    html = Path(argv[0]) if argv else _bundled_html()
    if not html.is_file():
        legacy = Path.home() / "Downloads" / "vtc_app_v3.html"   # dev fallback
        html = legacy if legacy.is_file() else html
    if not html.is_file():
        print(f"HTML not found: {html}", file=sys.stderr)
        return 2
    _log_environment()          # cheap; the ffmpeg probing runs off the startup path
    atexit.register(_kill_children)
    swept = pipeline.sweep_stale_scratch()   # part-encodes abandoned by a past crash
    if swept:
        log.info("swept %d stale scratch file(s) from %s", swept, pipeline.TMPROOT)
    # Probe the tools on a background thread so the window can come up now. The
    # result is only needed once the page asks for hw_capabilities, which happens
    # after it loads — by then this has usually finished, and if it hasn't, the
    # cache lock makes that call wait for this one rather than re-probe.
    threading.Thread(target=_log_tools, name="vtc-probe", daemon=True).start()
    # Serve the app over the same local HTTP server that serves the previews, so the
    # page origin is http:// — the generated preview <video>s then load without the
    # file:// mixed-content restrictions WKWebView/EdgeChromium impose.
    pdir, port = _ensure_preview_server()
    try:
        shutil.copyfile(html, pdir / "vtc_app_v3.html")
        target = f"http://127.0.0.1:{port}/vtc_app_v3.html"
    except OSError:
        target = str(html)      # fall back to file:// if the copy fails
    log.info("loading %s (html=%s)", target, html)
    print(f"Very Thoughtful Compression — debug log: {log_path}")
    api = Api()
    # Initial and minimum sizes both sit on the 1320:1056 (1.25) design ratio, so the
    # window starts at the app's shape and _lock_aspect_ratio keeps it there on resize.
    window = webview.create_window("Very Thoughtful Compression", target, js_api=api,
                                   width=1360, height=1088, min_size=(940, 752))
    api.window = window
    window.events.loaded += lambda: (log.info("window loaded"), window.evaluate_js(_BRIDGE_JS))
    window.events.loaded += lambda: _lock_aspect_ratio(window, 1320, 1056)
    try:
        window.events.closing += lambda: log.info("window closing (user)")
        window.events.closed += lambda: (log.info("window closed"), _kill_children())
    except Exception:  # noqa: BLE001 — event names vary across pywebview versions
        pass
    log.info("webview.start() — %.2fs after main() began", time.monotonic() - t_start)
    try:
        webview.start()
    except Exception:
        log.critical("webview.start() crashed", exc_info=True)
        raise
    log.info("=== app exited normally ===")
    # webview.start() returning does not mean the quit is actually finished: every
    # worker in this app (run, preview, probe) is a daemon thread, so nothing here
    # has ever waited for them — they just get cut off whenever the interpreter
    # decides to finalize. That finalization is `threading._shutdown()`, which runs
    # concurrent.futures.thread's own exit hook (`_python_exit`, registered once at
    # import) BEFORE `atexit`'s handlers get a turn — `sample` showed the hang
    # inside `_Py_Finalize`, below where atexit even runs — so the
    # `atexit.register(_kill_children)` above can never reach the probe gate in
    # time by itself. Call it again here, explicitly and synchronously, on the one
    # path that is guaranteed to run before finalization starts. Idempotent.
    _kill_children()
    # A bounded grace window for a run worker caught mid-file when the window
    # closed. Not needed for the ledger (append is open+write+close, one syscall,
    # complete by the time add() returns) or the resume session (written once at
    # run START, and a shutdown-ended run deliberately leaves it alone rather than
    # rewriting it — see the _APP_CLOSING check in _run_worker) — both are already
    # safe at any instant. What this covers: a file that had already finished
    # encoding and was being MOVED into place (netmove / archive-then-overwrite)
    # when ffmpeg was killed out from under it. The run pool itself drains fast
    # once ABORT_FILE exists (stop_requested() is one stat() call at the top of
    # every per-file unit, no gate), so this is just letting that one in-flight
    # file finish, not a general wait.
    deadline = time.monotonic() + 5.0
    while api._runs_active and time.monotonic() < deadline:
        time.sleep(0.05)
    if api._runs_active:
        log.warning("quit: %d run worker(s) still active after 5s — exiting anyway",
                    api._runs_active)
    logging.shutdown()          # flush the rotating file handler before the hard exit
    os._exit(0)                 # see ProbeGate.shutdown: nothing legitimate is left to
                                 # join (every remaining thread is a daemon, and the one
                                 # non-daemon class — ThreadPoolExecutor workers — is
                                 # already shut down above), so skip the rest of
                                 # interpreter finalization rather than risk it hanging.
    return 0                    # unreachable; os._exit() above never returns


if __name__ == "__main__":
    raise SystemExit(main())
