"""Which file the previews are cut from: the largest file that can show the tiers
apart, found from the walk's sizes by probing the largest files one at a time
before the background pass (1 Nov; the 27 Oct rule took the first file of 7 GB or
more the pass happened to reach); otherwise, at the end of the pass, the largest
re-encodable file, then the largest overall."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import webapp  # noqa: E402
from vtc.ffprobe import MediaInfo  # noqa: E402

GB = 1_000_000_000


def _info(tmp: Path, name: str, size: int, codec: str, mbps: float) -> MediaInfo:
    p = tmp / name
    with open(p, "wb") as f:          # sparse: the size is real, the disk use is not
        f.truncate(size)
    return MediaInfo(path=p, ok=True, vcodec=codec, width=1920, height=1080, fps=24.0,
                     bit_rate=int(mbps * 1e6), duration=7200.0, pix_fmt="yuv420p")


def _probe_pass(monkeypatch, tmp: Path, infos: list[MediaInfo]) -> list[tuple[str, str]]:
    moves = []
    api = webapp.Api()
    api._adv = {}                      # app defaults, not this Mac's saved settings
    api._src = tmp
    by_path = {i.path: i for i in infos}
    monkeypatch.setattr(webapp, "probe", lambda path, ffprobe=None: by_path[path])
    monkeypatch.setattr(webapp.pipeline, "probe_many",
                        lambda cfg, files, stale=None, **kw: iter([by_path[f] for f in files]))

    class _NoThread:
        def __init__(self, target=None, args=(), daemon=None):
            moves.append((api._auto_sample.name, ""))
        def start(self):
            pass
    monkeypatch.setattr(webapp.threading, "Thread", _NoThread)
    api._warm_probes(tmp, files=[(i.path, i.path.stat().st_size) for i in infos])
    return [m[0] for m in moves]


def test_largest_reencodable_file_wins_and_previews_move_once(monkeypatch, tmp_path):
    infos = [_info(tmp_path, "small.mp4", 2 * GB, "h264", 20),
             _info(tmp_path, "big-hevc.mkv", 20 * GB, "hevc", 20),   # modern: left alone
             _info(tmp_path, "big-h264.mkv", 8 * GB, "h264", 30),
             _info(tmp_path, "bigger-h264.mkv", 12 * GB, "h264", 30)]
    assert _probe_pass(monkeypatch, tmp_path, infos) == ["bigger-h264.mkv"]


def test_the_search_probes_only_the_largest_files_until_one_fits(monkeypatch, tmp_path):
    """The candidate search must not turn into a second full pass: it stops at the
    first fit, largest first, and the background pass skips what it measured."""
    infos = [_info(tmp_path, f"f{i:02d}.mkv", (i + 1) * GB, "h264", 30) for i in range(10)]
    searched, passed = [], []
    by_path = {i.path: i for i in infos}
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    monkeypatch.setattr(webapp, "probe", lambda path, ffprobe=None: (searched.append(path.name), by_path[path])[1])
    monkeypatch.setattr(webapp.pipeline, "probe_many",
                        lambda cfg, files, stale=None, **kw: (passed.extend(f.name for f in files), iter([by_path[f] for f in files]))[1])
    monkeypatch.setattr(api, "_move_preview", lambda src, path, why: True)
    api._warm_probes(tmp_path, files=[(i.path, i.path.stat().st_size) for i in infos])
    assert searched == ["f09.mkv"]
    assert "f09.mkv" not in passed and len(passed) == 9
    assert len(api._probes) == 10


def test_bloated_modern_files_count_when_that_option_is_on(monkeypatch, tmp_path):
    infos = [_info(tmp_path, "big-hevc.mkv", 20 * GB, "hevc", 20),
             _info(tmp_path, "big-h264.mkv", 8 * GB, "h264", 30)]
    real = webapp.Api._scan_config
    monkeypatch.setattr(webapp.Api, "_scan_config",
                        lambda self, src: __import__("dataclasses").replace(
                            real(self, src), reencode_modern=True))
    assert _probe_pass(monkeypatch, tmp_path, infos) == ["big-hevc.mkv"]


def test_without_a_big_one_the_largest_reencodable_file_is_used(monkeypatch, tmp_path):
    infos = [_info(tmp_path, "a.mp4", 3 * GB, "h264", 20),
             _info(tmp_path, "b.mkv", 6 * GB, "h264", 20),
             _info(tmp_path, "huge-hevc.mkv", 9 * GB, "hevc", 4)]
    assert _probe_pass(monkeypatch, tmp_path, infos) == ["b.mkv"]


def test_with_nothing_reencodable_the_largest_file_is_used(monkeypatch, tmp_path):
    infos = [_info(tmp_path, "a.mkv", 3 * GB, "hevc", 4),
             _info(tmp_path, "b.mkv", 5 * GB, "hevc", 4)]
    assert _probe_pass(monkeypatch, tmp_path, infos) == ["b.mkv"]


def test_a_sample_the_user_picked_is_never_moved(monkeypatch, tmp_path):
    infos = [_info(tmp_path, "big.mkv", 8 * GB, "h264", 30)]
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    api._sample = tmp_path / "mine.mp4"
    by_path = {i.path: i for i in infos}
    monkeypatch.setattr(webapp.pipeline, "probe_many",
                        lambda cfg, files, stale=None, **kw: iter([by_path[f] for f in files]))
    monkeypatch.setattr(webapp.threading, "Thread", lambda **k: (_ for _ in ()).throw(AssertionError))
    api._warm_probes(tmp_path, files=[(i.path, i.path.stat().st_size) for i in infos])
    assert api._auto_sample is None


def test_panel_verdicts_use_the_walkthrough_saving_bar(tmp_path):
    """A panel's tag is the run's own decision, so it must use the saving bar the
    user picked, not the default 25%. Good on a 1080p24 H.264 source at 8 Mbps:
    the hardware H.264 target saves ~20% of the video, which clears a 15% bar and
    not a 40% one."""
    from vtc.model import OutCodec, Tier
    info = _info(tmp_path, "a.mp4", 7 * GB, "h264", 8)
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    api._pv_ctx = (tmp_path, info, 7 * GB, OutCodec.H264, None)
    lo = api.preview_verdicts({"saving": 0})["panels"]
    hi = api.preview_verdicts({"saving": 2})["panels"]
    assert set(lo) == {1, 2, 3, 4, 5}
    assert any(lo[i]["runs"] != hi[i]["runs"] for i in lo), (lo, hi)
    assert all(v["fullBytes"] > 0 for v in lo.values())


def test_the_preview_worker_produces_panels(tmp_path, monkeypatch):
    """A real preview run on a tiny clip, end to end through _preview_worker.
    1.7.0 shipped with 'cannot access local variable hw' here (30 Oct): no test
    ran the worker, so a line saving the panel context before `hw` was set
    broke every preview."""
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        return
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24",
                    "-t", "8", "-c:v", "libx264", "-b:v", "3M", str(clip)], check=True)
    monkeypatch.setattr(webapp, "FFMPEG", "ffmpeg")
    monkeypatch.setattr(webapp, "FFPROBE", "ffprobe")
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    api._preview_encoder = "sw"
    api._preview_seg = 2
    events = []
    api._emit = lambda name, payload: events.append((name, payload))
    api._preview_worker(tmp_path, webapp.OutCodec.H264, 0)
    names = [n for n, _ in events]
    assert "__vtcPreviewError" not in names, [p for n, p in events if n == "__vtcPreviewError"]
    panels = [p for n, p in events if n == "__vtcPreviewPanel"]
    assert len(panels) == 6 and all(not p.get("error") for p in panels), panels
    assert all("fullBytes" in p for p in panels[1:]), "tier panels carry the engine's size"


def test_two_preview_workers_at_once_both_succeed(tmp_path, monkeypatch):
    """31 Oct: two slider moves 5 s apart started two workers that cut the same
    sample file at the same moment; one overwrote it while the other encoded from
    it and every tier failed with "no packets". Clips are now written to a private
    name and renamed into place."""
    import shutil
    import subprocess
    import threading
    if not shutil.which("ffmpeg"):
        return
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                    "-t", "12", "-c:v", "libx264", "-b:v", "4M", str(clip)], check=True)
    monkeypatch.setattr(webapp, "FFMPEG", "ffmpeg")
    monkeypatch.setattr(webapp, "FFPROBE", "ffprobe")
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    api._preview_encoder = "sw"
    api._preview_seg = 3
    events = []
    lock = threading.Lock()
    def emit(name, payload):
        with lock:
            events.append((name, payload))
    api._emit = emit
    ts = [threading.Thread(target=api._preview_worker, args=(tmp_path, webapp.OutCodec.H264, 0))
          for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not [p for n, p in events if n == "__vtcPreviewError"]
    panels = [p for n, p in events if n == "__vtcPreviewPanel"]
    assert len(panels) == 12 and all(not p.get("error") for p in panels), panels
    pdir, _ = webapp._ensure_preview_server()
    assert not list(pdir.glob(".part*")), "no half-written clips left behind"


def test_an_sd_file_under_the_floor_is_never_the_sample_when_hd_exists(monkeypatch, tmp_path):
    """30 Oct: a 512x384 episode was chosen; under the bitrate floor every tier was
    the same file, larger than the source. A dense HD file is chosen instead."""
    from dataclasses import replace
    sd = replace(_info(tmp_path, "jump street.mkv", 5 * GB, "h264", 1.0), width=512, height=384)
    hd = _info(tmp_path, "film.mkv", 3 * GB, "h264", 14)
    assert _probe_pass(monkeypatch, tmp_path, [sd, hd]) == ["film.mkv"]


def _elst_media_time(path):
    import struct
    d = path.read_bytes(); i = d.find(b"elst")
    if i < 0:
        return 0
    v = d[i + 4]
    return struct.unpack(">q" if v == 1 else ">i", d[i + 20:i + 28] if v == 1 else d[i + 16:i + 20])[0]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_source_cut_on_keyframe_has_whole_frame_edit_list(tmp_path):
    """31 Oct: a copy cut mid-GOP hid the lead-in with an edit list starting part-way
    through a frame, so the wipe sat a frame off the tiers half the time. Cut on the
    keyframe, only the whole-frame B-frame delay remains."""
    import subprocess
    from vtc.webapp import _keyframe_at_or_before
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24000/1001:d=10",
                    "-c:v", "libx264", "-g", "48", "-bf", "2", "-pix_fmt", "yuv420p", str(src)], check=True)
    kf = _keyframe_at_or_before(src, 5.3)
    assert abs(kf - 4.004) < 0.01
    for name, at in (("old", 5.3), ("new", kf + 0.0001)):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.4f}", "-i", str(src), "-t", "2",
                        "-c:v", "copy", str(tmp_path / f"{name}.mp4")], check=True)
    frame = 1001 / 24000  # mp4 timescale for this rate is 24000
    frac = lambda p: (_elst_media_time(p) / 24000 / frame) % 1
    assert min(frac(tmp_path / "new.mp4"), 1 - frac(tmp_path / "new.mp4")) < 0.05
    assert 0.05 < frac(tmp_path / "old.mp4") < 0.95   # the old cut really was mid-frame


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_preview_clips_need_no_edit_list_and_keep_every_frame(tmp_path):
    """1 Nov: the wipe was still a frame or two off. Tier encodes carried a B-frame
    edit list (2 frames) that the source copy did not, and CFR output duplicated
    frames wherever an MKV source's millisecond timestamps were uneven. Every clip
    must show the same first frame whether a player obeys edit lists or not, and a
    tier must have exactly the source clip's frames."""
    import subprocess
    from vtc.webapp import _PREVIEW_MUX, _keyframe_at_or_before
    src = tmp_path / "src.mkv"                      # MKV: millisecond timestamps
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24000/1001:d=10",
                    "-c:v", "libx264", "-g", "48", "-bf", "2", "-pix_fmt", "yuv420p", str(src)], check=True)
    cut = _keyframe_at_or_before(src, 5.3)
    sample, tier = tmp_path / "source.mp4", tmp_path / "tier.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{cut + 0.0001:.4f}", "-i", str(src), "-t", "2",
                    "-map", "0:v:0", "-c:v", "copy", "-an", *_PREVIEW_MUX, str(sample)], check=True)
    # B-frames and forced CFR, as the hardware H.265 args have; passthrough must win.
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(sample), "-c:v", "libx264", "-bf", "2",
                    "-fps_mode", "cfr", "-fps_mode", "passthrough", "-an", *_PREVIEW_MUX, str(tier)],
                   check=True)

    def first_pts(p, ignore):
        out = subprocess.run(["ffprobe", "-v", "error", *(["-ignore_editlist", "1"] if ignore else []),
                              "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                              "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.split()
        return min(float(x) for x in out)

    def frames(p):
        return int(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0",
                                   "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(p)],
                                  capture_output=True, text=True).stdout.strip())

    for p in (sample, tier):
        assert first_pts(p, False) == 0 and first_pts(p, True) == 0, p.name
    assert frames(tier) == frames(sample)

    # Every frame, not just the first: the panels are seeked to one currentTime, so
    # frame i must be displayed at the same time in both. (1.7.5 passed the checks
    # above while every tier frame after the first sat 2 frames late.)
    def shown_at(p):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                              "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True).stdout.split()
        return [float(x.strip(",")) for x in out if x.strip(",") not in ("", "N/A")]
    a, b = shown_at(sample), shown_at(tier)
    assert len(a) == len(b)
    assert max(abs(x - y) for x, y in zip(a, b)) < 0.002
    # ...and the source clip keeps the source's frame spacing (1.7.5 held the first
    # frame for three frame durations). The last gap is left out: a copy cut with -t
    # ends on a B-frame group whose later frames fell past the cut, in both clips alike.
    assert all(abs((a[i + 1] - a[i]) - 1001 / 24000) < 0.002 for i in range(len(a) - 2))
