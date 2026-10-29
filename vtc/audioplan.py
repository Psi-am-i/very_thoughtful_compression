"""What happens to each audio track of a file — THE audio rule (Simon, 28 Oct).

One pure function, `audio_plan`, read by the encoder's arguments, the size
prediction, the AUDIO step's table, the Confirm sheet and the report, so no two
of them can disagree about a track (the lesson of the 28 Oct standardization).

The rule, from docs/AUDIO-SUBTITLES-PROPOSAL.md §3:
  PASSTHROUGH  keep every track (a track MP4 cannot hold is still converted when
               the file becomes MP4, to the formats below);
  LOSSLESS     also convert lossless tracks (TrueHD, DTS-HD MA, PCM, FLAC, ALAC);
  HIGH         also convert lossy tracks over the threshold (plain DTS, DTS-HD HRA).
Converted surround -> AC-3 640 kbps, stereo/mono -> AAC 192 kbps; 7.1 is kept;
compact codecs (AC-3, E-AC-3, AAC, Opus, MP3, Vorbis) are never touched. An
optional AAC 2.0 track, downmixed from the main track, can be added after it.
Every default is a RunConfig field the Advanced settings can change.

The older audio_policy (AAC / AC-3 / FLAC for every track) stays as the expert
override: when it is not PASSTHROUGH it decides every track and the rule above
does not apply.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import MP4_AUDIO_CODECS, AudioMode, AudioPolicy, RunConfig
from .ffprobe import AudioTrack, MediaInfo

# Already efficient: never converted by the rule.
COMPACT_CODECS = {"ac3", "eac3", "aac", "opus", "mp3", "vorbis"}


@dataclass
class TrackAction:
    index: int                  # the source stream index
    codec: str                  # source codec
    channels: int
    src_bps: int                # measured; 0 = unknown
    action: str                 # "keep" | "convert"
    to_codec: str = ""          # when converting: "ac3" | "eac3" | "aac" | "flac"
    to_kbps: int = 0            # 0 for FLAC
    reason: str = ""            # why, in words, for the step table and the report
    lossless: bool = False

    @property
    def out_bps(self) -> int:
        """Bitrate after the plan, where known (0 = unknown: a kept track whose
        source bitrate was not measured, or FLAC)."""
        return self.to_kbps * 1000 if self.action == "convert" else self.src_bps


@dataclass
class AudioPlan:
    tracks: list[TrackAction] = field(default_factory=list)
    add_stereo_kbps: int = 0    # >0: add an AAC 2.0 track at this rate, downmixed
    stereo_from: int = -1       #     from this source stream index
    stereo_first: bool = False  #     and make it the first, default track

    @property
    def converts(self) -> bool:
        return any(t.action == "convert" for t in self.tracks)

    @property
    def converts_lossless(self) -> bool:
        return any(t.action == "convert" and t.lossless for t in self.tracks)

    @property
    def changes(self) -> bool:
        return self.converts or self.add_stereo_kbps > 0

    def saved_bps(self) -> int:
        """Audio bitrate the plan removes, counting only tracks whose source rate
        was measured, less the added stereo track."""
        saved = sum(t.src_bps - t.to_kbps * 1000 for t in self.tracks
                    if t.action == "convert" and t.src_bps and t.to_kbps)
        return saved - self.add_stereo_kbps * 1000


def _target(config: RunConfig, channels: int) -> tuple[str, int]:
    if channels > 2:
        return config.audio_surround_codec, config.audio_surround_kbps
    return config.audio_stereo_codec, config.audio_stereo_kbps


def _policy_target(config: RunConfig, channels: int) -> tuple[str, int]:
    """The expert override: one codec for every track, rate by THIS track's
    channels (it used to take the file's highest channel count for every track)."""
    codec = config.audio_policy.value
    if config.audio_policy is AudioPolicy.FLAC:
        return "flac", 0
    return codec, (config.audio_bitrate_multichannel if channels > 2
                   else config.audio_bitrate_stereo)


def audio_plan(config: RunConfig, info: MediaInfo, to_mp4: bool = False) -> AudioPlan:
    """Per-track actions for this file. `to_mp4`: the output container is MP4, so a
    track MP4 cannot hold must be converted even when the rule would keep it."""
    plan = AudioPlan()
    for t in info.audio:
        codec = (t.codec or "").lower()
        a = TrackAction(index=t.index, codec=codec, channels=t.channels or 2,
                        src_bps=t.bit_rate or 0, action="keep", lossless=t.lossless)
        if config.audio_policy is not AudioPolicy.PASSTHROUGH:
            a.action = "convert"
            a.to_codec, a.to_kbps = _policy_target(config, a.channels)
            a.reason = f"every track to {a.to_codec.upper()} (Settings)"
            plan.tracks.append(a)
            continue
        mode = config.audio_mode
        if a.channels > 6 and config.audio_keep_71 and (t.lossless or codec not in COMPACT_CODECS):
            a.reason = "7.1 kept"
        elif t.lossless and mode in (AudioMode.LOSSLESS, AudioMode.HIGH):
            a.action, a.reason = "convert", "lossless"
        elif (mode is AudioMode.HIGH and not t.lossless and codec not in COMPACT_CODECS):
            if not a.src_bps:
                a.reason = "bitrate unknown — kept"
            elif a.src_bps > config.audio_high_kbps * 1000:
                a.action, a.reason = "convert", f"over {config.audio_high_kbps} kbps"
        elif codec in COMPACT_CODECS:
            a.reason = "already compact"
        if a.action == "keep" and to_mp4 and codec not in MP4_AUDIO_CODECS:
            a.action, a.reason = "convert", "MP4 cannot hold it"
        if a.action == "convert":
            a.to_codec, a.to_kbps = _target(config, a.channels)
            # Never "convert" to something larger than a measured source.
            if a.src_bps and a.to_kbps * 1000 >= a.src_bps and not (to_mp4 and codec not in MP4_AUDIO_CODECS):
                a.action, a.to_codec, a.to_kbps, a.reason = "keep", "", 0, "already at or under the target"
        plan.tracks.append(a)
    if config.audio_add_stereo and info.audio:
        main = next((t for t in info.audio if t.default), info.audio[0])
        # Only when the file has no stereo track every device plays already
        # (Simon, 30 Oct: "if one does not exist") — an AAC or MP3 of 2 channels or fewer.
        has_universal = any((t.codec or "").lower() in ("aac", "mp3") and (t.channels or 2) <= 2
                            for t in info.audio)
        if (main.channels or 2) > 2 and not has_universal:
            plan.add_stereo_kbps = config.audio_add_stereo_kbps
            plan.stereo_from = main.index
            plan.stereo_first = config.audio_stereo_first
    return plan


_ENCODER = {"aac": "aac", "ac3": "ac3", "eac3": "eac3", "flac": "flac"}


def ffmpeg_audio_args(plan: AudioPlan) -> list[str]:
    """The `-map`/`-c:a:N` arguments for this plan, output tracks in source order,
    the added stereo track after the main one (or first when asked). Converted and
    kept tracks keep their language; the stereo track is titled "Stereo" and is not
    the default unless asked, so players still choose the main track."""
    out: list[tuple[str, TrackAction | None]] = [("track", t) for t in plan.tracks]
    if plan.add_stereo_kbps:
        pos = 0 if plan.stereo_first else next(
            (i + 1 for i, t in enumerate(plan.tracks) if t.index == plan.stereo_from), len(out))
        out.insert(pos, ("stereo", None))
    args: list[str] = []
    for kind, t in out:
        args += ["-map", f"0:{plan.stereo_from if kind == 'stereo' else t.index}"]
    for n, (kind, t) in enumerate(out):
        if kind == "stereo":
            # Named for both containers: MKV reads `title`, MP4 players `handler_name`.
            args += [f"-c:a:{n}", "aac", f"-b:a:{n}", f"{plan.add_stereo_kbps}k", f"-ac:a:{n}", "2",
                     f"-metadata:s:a:{n}", "title=Stereo", f"-metadata:s:a:{n}", "handler_name=Stereo"]
        elif t.action == "convert":
            args += [f"-c:a:{n}", _ENCODER.get(t.to_codec, t.to_codec)]
            if t.to_kbps:
                args += [f"-b:a:{n}", f"{t.to_kbps}k"]
        else:
            args += [f"-c:a:{n}", "copy"]
    if plan.add_stereo_kbps:
        for n, (kind, t) in enumerate(out):
            first_default = (kind == "stereo") if plan.stereo_first else (
                kind == "track" and t.index == plan.stereo_from)
            args += [f"-disposition:a:{n}", "default" if first_default else "0"]
    return args


def describe(plan: AudioPlan) -> str:
    """One line for the report: what happened to the audio."""
    if not plan.tracks:
        return ""
    bits = []
    for t in plan.tracks:
        if t.action == "convert":
            src = t.codec.upper() + (f" {t.src_bps // 1000}k" if t.src_bps else "")
            bits.append(f"{src} → {t.to_codec.upper()}{f' {t.to_kbps}k' if t.to_kbps else ''}")
    if plan.add_stereo_kbps:
        bits.append(f"+ AAC stereo {plan.add_stereo_kbps}k")
    return "audio: " + ("; ".join(bits) if bits else "copied")
