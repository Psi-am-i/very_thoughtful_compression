"""The audio rule (vtc/audioplan.py): one function decides every track (Simon, 28 Oct)."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc.audioplan import audio_plan  # noqa: E402
from vtc.config import AudioMode, AudioPolicy, RunConfig  # noqa: E402
from vtc.ffprobe import AudioTrack, MediaInfo  # noqa: E402


def _film(*tracks):
    return MediaInfo(path=Path("/lib/f.mkv"), ok=True, vcodec="h264", width=1920, height=1080,
                     fps=24.0, duration=7200.0, audio=list(tracks))


DTS51 = AudioTrack(index=1, codec="dts", channels=6, bit_rate=1_536_000, profile="DTS", default=True)
DTSMA = AudioTrack(index=1, codec="dts", channels=6, bit_rate=0, profile="DTS-HD MA", default=True)
THD71 = AudioTrack(index=1, codec="truehd", channels=8, bit_rate=0, default=True)
DTS20 = AudioTrack(index=2, codec="dts", channels=2, bit_rate=768_000, profile="DTS")
AC3 = AudioTrack(index=3, codec="ac3", channels=6, bit_rate=640_000)
FLAC20 = AudioTrack(index=4, codec="flac", channels=2, bit_rate=0)
AAC20 = AudioTrack(index=1, codec="aac", channels=2, bit_rate=192_000, default=True)


def _cfg(mode, **kw):
    return RunConfig(src=Path("/lib"), audio_mode=mode, **kw)


def _acts(plan):
    return [(t.action, t.to_codec, t.to_kbps) for t in plan.tracks]


def test_passthrough_keeps_everything_into_mkv():
    p = audio_plan(_cfg(AudioMode.PASSTHROUGH), _film(DTS51, DTSMA, AC3))
    assert [t.action for t in p.tracks] == ["keep"] * 3 and not p.changes


def test_passthrough_into_mp4_converts_what_mp4_cannot_hold():
    p = audio_plan(_cfg(AudioMode.PASSTHROUGH), _film(DTS51, AC3), to_mp4=True)
    assert _acts(p) == [("convert", "ac3", 640), ("keep", "", 0)]


def test_lossless_converts_lossless_tracks_only():
    p = audio_plan(_cfg(AudioMode.LOSSLESS), _film(DTSMA, DTS51, FLAC20, AC3))
    assert _acts(p) == [("convert", "ac3", 640), ("keep", "", 0), ("convert", "aac", 192), ("keep", "", 0)]
    assert p.converts_lossless


def test_high_also_converts_heavy_lossy_tracks():
    p = audio_plan(_cfg(AudioMode.HIGH), _film(DTS51, DTS20, AC3))
    assert _acts(p) == [("convert", "ac3", 640), ("convert", "aac", 192), ("keep", "", 0)]
    assert not p.converts_lossless
    assert p.saved_bps() == (1_536_000 - 640_000) + (768_000 - 192_000)


def test_high_keeps_a_lossy_track_whose_bitrate_is_unknown():
    p = audio_plan(_cfg(AudioMode.HIGH), _film(replace(DTS51, bit_rate=0)))
    assert p.tracks[0].action == "keep" and "unknown" in p.tracks[0].reason


def test_7_1_is_kept_by_default_and_converted_when_asked():
    assert audio_plan(_cfg(AudioMode.LOSSLESS), _film(THD71)).tracks[0].reason == "7.1 kept"
    p = audio_plan(_cfg(AudioMode.LOSSLESS, audio_keep_71=False, audio_surround_codec="eac3",
                        audio_surround_kbps=1024), _film(THD71))
    assert _acts(p) == [("convert", "eac3", 1024)]


def test_never_converts_to_something_bigger_than_a_measured_source():
    small = replace(DTS20, bit_rate=160_000)
    p = audio_plan(_cfg(AudioMode.HIGH, audio_high_kbps=100), _film(small))
    assert p.tracks[0].action == "keep"


def test_stereo_track_is_added_from_the_main_surround_track_only():
    p = audio_plan(_cfg(AudioMode.PASSTHROUGH, audio_add_stereo=True), _film(DTS51, AC3))
    assert p.add_stereo_kbps == 192 and p.stereo_from == 1 and not p.stereo_first
    assert audio_plan(_cfg(AudioMode.PASSTHROUGH, audio_add_stereo=True), _film(AAC20)).add_stereo_kbps == 0


def test_the_expert_override_decides_every_track_by_its_own_channels():
    p = audio_plan(_cfg(AudioMode.LOSSLESS, audio_policy=AudioPolicy.AAC), _film(DTS51, DTS20))
    assert _acts(p) == [("convert", "aac", 448), ("convert", "aac", 256)]


def test_ffmpeg_args_copy_convert_and_add_stereo_after_the_main_track():
    from vtc.audioplan import ffmpeg_audio_args
    p = audio_plan(_cfg(AudioMode.HIGH, audio_add_stereo=True), _film(DTS51, AC3))
    a = ffmpeg_audio_args(p)
    assert a[:6] == ["-map", "0:1", "-map", "0:1", "-map", "0:3"], a   # main, its stereo, AC-3
    s = " ".join(a)
    assert "-c:a:0 ac3 -b:a:0 640k" in s
    assert "-c:a:1 aac -b:a:1 192k -ac:a:1 2" in s and "handler_name=Stereo" in s
    assert "-c:a:2 copy" in s
    assert "-disposition:a:0 default" in s and "-disposition:a:1 0" in s


def test_the_stereo_track_can_come_first_and_be_the_default():
    from vtc.audioplan import ffmpeg_audio_args
    p = audio_plan(_cfg(AudioMode.PASSTHROUGH, audio_add_stereo=True, audio_stereo_first=True), _film(DTS51))
    s = " ".join(ffmpeg_audio_args(p))
    assert s.startswith("-map 0:1 -map 0:1") and "-disposition:a:0 default" in s and "-disposition:a:1 0" in s


def test_a_dts_film_whose_track_is_converted_can_stay_mp4():
    from vtc import encode
    from vtc.config import Container
    info = _film(DTS51)
    assert encode.resolve_container(_cfg(AudioMode.PASSTHROUGH), info) is Container.MKV
    assert encode.resolve_container(_cfg(AudioMode.HIGH), info) is Container.MP4
