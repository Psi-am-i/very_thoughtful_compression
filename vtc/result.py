"""Shared result types and the progress-callback contract.

These are the interfaces every engine module agrees on: `encode`, `ledger`,
`report`, and `pipeline` all speak in terms of Mode / Outcome / FileResult, so
they can be built and tested independently and then composed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable


class Mode(str, Enum):
    """What we do to a file that is NOT left alone."""
    SHRINK = "shrink"          # re-encode a fat source down to the tier target
    TRANSCODE = "transcode"    # legacy/MP4-incompatible codec -> chosen codec, max fidelity
    REMUX = "remux"            # MP4-friendly codec in another container -> MP4, lossless copy
    AUDIO = "audio"            # picture copied, soundtrack converted (the AUDIO step)


class Outcome(str, Enum):
    """Terminal outcome for a scanned file. Values match the bash outcome tags."""
    SHRINK = "shrink"
    TRANSCODE = "transcode"
    REMUX = "remux"
    AUDIO_SHRINK = "audio-shrink"           # picture copied, soundtrack converted
    SKIP_AT_TIER = "skip-at-tier"           # already within tolerance of its tier target
    SKIP_UNDER_TIER = "skip-under-tier"     # source is BELOW the chosen tier — lower quality
                                            # than asked for; left alone (can't be improved)
    SKIP_MODERN = "skip-modern"             # already HEVC/AV1/VP9 in MP4
    # A bloated modern file that QUALIFIED for a re-encode but fell outside this
    # run's budget. Deliberately its own outcome and NOT a skip: it is deferred,
    # not settled, so the ledger must not record it as done or the next run would
    # never come back for it — which would turn the per-run budget from a drip
    # into a hard ceiling on the whole library.
    DEFER_MODERN = "defer-modern"
    SKIP_EXISTING = "skip-existing"         # output already existed
    SKIP_MIN_SAVING = "skip-min-saving"     # encoded, but saving too small -> kept original
    SKIP_INCOMPATIBLE = "skip-incompatible" # MP4-incompatible codec, transcode declined
    SKIP_NON_MP4 = "skip-non-mp4"           # non-MP4 container, "leave them alone" policy
    SKIP_CODEC = "skip-codec"
    SKIP_SECOND_GEN = "skip-second-generation"               # unsupported/mezzanine codec, left untouched
    RESUME = "resume"                       # already done under these settings (ledger hit)
    # A software encode that is smaller than the source but missed the saving bar,
    # kept beside the original for the user to keep or discard (Simon, 28 Oct). Not
    # a change until they choose: the original is untouched.
    REVIEW = "review"
    ERROR = "error"                         # encode failed / empty output; source untouched

    @property
    def changed(self) -> bool:
        return self in (Outcome.SHRINK, Outcome.TRANSCODE, Outcome.REMUX, Outcome.AUDIO_SHRINK)


# NOTE/WARN/ERROR lines for the problem report.
@dataclass
class Note:
    level: str   # "NOTE" | "WARN" | "ERROR"
    message: str


@dataclass
class FileDetail:
    """A structured record of exactly what happened to one file — the single source
    of truth for the report row, the log line, and the "*" detail. Populated once,
    at pipeline.process_file, where every decision (probe / mode / target /
    container / encode result) is already known. The report and log both format
    from THIS, so what's shown can never drift from what happened."""
    mode: str = ""                  # "shrink" | "transcode" | "remux"
    src_vcodec: str = ""            # source video codec, e.g. "h264"
    out_vcodec: str = ""            # output video codec ("" when unchanged, e.g. remux)
    src_ext: str = ""               # source container, e.g. ".mkv"
    out_ext: str = ""               # output container, e.g. ".mp4" / ".mkv"
    container_reason: str = ""      # WHY this container — set when output stays non-MP4
    width: int = 0                  # SOURCE frame
    height: int = 0
    out_width: int = 0              # frame actually written — differs only when a
    out_height: int = 0             #   frame-size cap bit (0 on records made before it existed)
    fps: float = 0.0
    duration: float = 0.0           # play length, seconds — with fps and the output
                                    #   frame it gives the work done, which is how a
                                    #   run measures its own encoding rate
    src_kbps: float = 0.0           # source video bitrate
    vid_kbps: float = 0.0           # video bitrate produced (target for a re-encode; source for a remux)
    out_kbps: float = 0.0           # actual total output bitrate (from size/duration)
    bpp: float = 0.0                # bits per pixel per frame at the video bitrate
    audio_action: str = ""          # "copied" | "AAC 256k" | "AC-3 448k" | "FLAC"
    subs_summary: str = ""          # "kept 1 image sub (MKV)" | "2 text subs embedded" | "dropped: …"

    @property
    def has_note(self) -> bool:
        """True when there's something worth flagging with a '*' — a non-MP4
        container that was kept on purpose, or a subtitle caveat."""
        return bool(self.container_reason) or self.subs_summary.startswith(("dropped", "sidecar"))

    def caption(self) -> str:
        """The one-line 'what happened' detail, shared by report and log. Leads with
        the FORMAT/CONTAINER outcome (mkv→mp4, kept mp4, kept mkv …) — the headline
        change a reader scans for — then the remux/shrink/transcode and copy detail."""
        se = self.src_ext[1:].lower() if self.src_ext else ""
        oe = self.out_ext[1:].lower() if self.out_ext else ""
        codec = (f"{self.src_vcodec}→{self.out_vcodec}"
                 if self.out_vcodec and self.out_vcodec != self.src_vcodec else self.src_vcodec)
        bits = []
        # 1 · the container/format outcome, first.
        if se and oe and se != oe:
            bits.append(f"{se}→{oe}")                                   # converted, e.g. mkv→mp4
        elif self.container_reason:
            bits.append(f"kept {oe or se} — {self.container_reason}")   # kept a non-MP4 wrapper on purpose
        elif oe or se:
            bits.append(f"kept {oe or se}")                             # same container, e.g. kept mp4
        # 2 · what happened to the video.
        if self.mode == "remux":
            bits.append(f"{codec} copied (remux)")
        elif self.mode == "audio":
            bits.append(f"{codec} picture copied")
        elif self.mode == "transcode":
            bits.append(f"legacy {codec} transcoded @ {self.vid_kbps:.0f} kbps")
        else:  # shrink
            bits.append(f"{codec} shrunk to {self.vid_kbps:.0f} kbps")
        # 3 · the frame, but only when a size cap actually changed it. Said in the
        # same "p" the user chose the cap in, so the line answers the question they
        # asked ("make my library 1080p") rather than restating pixel dimensions.
        # The "p" is the SHORT edge in both orientations — a 1080x1920 portrait
        # clip is 1080p — so the number here is the one that was actually set.
        src_p = min(self.width, self.height) if self.width and self.height else 0
        out_p = min(self.out_width, self.out_height) if self.out_width and self.out_height else 0
        if src_p and out_p and src_p != out_p:
            bits.append(f"{src_p}p→{out_p}p")
        if self.bpp:
            bits.append(f"{self.bpp:.3f} bpp")
        if self.audio_action:
            a = self.audio_action
            bits.append(a if a.startswith("audio") else f"audio {a}")
        if self.subs_summary:
            bits.append(self.subs_summary)
        return " · ".join(bits)


@dataclass
class FileResult:
    """One scanned file's terminal result. `report` aggregates a list of these."""
    path: Path
    outcome: Outcome
    src_bytes: int = 0          # source size (for space-savings; 0 if not replaced)
    out_bytes: int = 0          # output size (for space-savings; 0 if not replaced)
    elapsed_s: float = 0.0
    waited_s: float = 0.0       # of elapsed_s, time blocked on a full disk or missing volume
    notes: list[Note] = field(default_factory=list)
    detail: FileDetail | None = None    # structured "what happened" (changed files)

    @property
    def saved_bytes(self) -> int:
        return max(0, self.src_bytes - self.out_bytes) if self.outcome.changed else 0


@dataclass
class EncodeResult:
    """What `encode.run_encode` returns to the pipeline."""
    ok: bool
    out_path: Path | None = None
    out_bytes: int = 0
    subs_embedded: bool = False
    sidecars_made: int = 0
    dropped_subs_reason: str = ""   # non-empty if some subs cannot survive (image subs, etc.)
    audio_action: str = ""          # what actually happened to audio: "copied"/"AAC 256k"/…
    archive_reason: str = ""        # non-empty: keep the original even under delete (e.g. a
                                    #   lossless soundtrack was converted)
    error: str = ""


# progress(label, fraction 0..1, stats) — fraction may be None when indeterminate;
# stats is an optional {'fps','bitrate','speed'} snapshot from ffmpeg's -progress.
ProgressCB = Callable[[str, float | None, dict | None], None]


def _noop_progress(label: str, fraction: float | None, stats: dict | None = None) -> None:  # default sink
    pass
