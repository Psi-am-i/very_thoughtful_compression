"""End-to-end pipeline test — scan a mixed folder, verify outcomes + placement.

Needs ffmpeg/ffprobe; skips cleanly if absent.
Run:  python3 tests/test_pipeline.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import pipeline, report  # noqa: E402
from vtc.config import Encoder, RunConfig, SourceAction, Tier  # noqa: E402
from vtc.ffprobe import MediaInfo, probe  # noqa: E402
from vtc.model import OutCodec, target_kbps  # noqa: E402
from vtc.result import Mode, Outcome  # noqa: E402

_HAVE_FF = shutil.which("ffmpeg") and shutil.which("ffprobe")


def _clip(path: Path, vcodec: str, bitrate_k: int, secs=2):
    extra = ["-tag:v", "hvc1"] if vcodec == "libx265" else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=1920x1080:rate=30", "-t", str(secs),
         "-c:v", vcodec, "-b:v", f"{bitrate_k}k", "-pix_fmt", "yuv420p", *extra, str(path)],
        check=True, stdin=subprocess.DEVNULL,
    )


def test_pipeline_mixed_folder():
    if not _HAVE_FF:
        print("  skip test_pipeline_mixed_folder (ffmpeg/ffprobe not found)")
        return
    pipeline.STOP_FILE.unlink(missing_ok=True)  # ensure no stale stop flag
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        _clip(src / "fat.mkv", "libx264", 12000)     # fat h264 in mkv  -> SHRINK
        _clip(src / "lean.mp4", "libx264", 3500)      # h264 mp4 below tier -> SKIP_UNDER_TIER
        _clip(src / "already.mp4", "libx265", 3000)   # hevc mp4         -> SKIP_MODERN

        cfg = RunConfig(src=src, encoder=Encoder.SOFTWARE, source_action=SourceAction.ARCHIVE)
        assert cfg.validate() == []

        results = pipeline.run(cfg)
        by_name = {r.path.name: r.outcome for r in results}
        assert by_name["fat.mkv"] is Outcome.SHRINK, by_name
        assert by_name["lean.mp4"] is Outcome.SKIP_UNDER_TIER, by_name
        assert by_name["already.mp4"] is Outcome.SKIP_MODERN, by_name

        # Placement: fat.mkv -> fat.mp4 (hevc), original archived under originals/
        assert (src / "fat.mp4").exists()
        assert probe(src / "fat.mp4").vcodec == "hevc"
        assert (src / "originals" / "fat.mkv").exists()
        assert not (src / "fat.mkv").exists()          # original moved
        # Untouched files stay put and unchanged
        assert probe(src / "lean.mp4").vcodec == "h264"
        assert probe(src / "already.mp4").vcodec == "hevc"

        # Report renders and space savings is positive
        rendered = report.render(results)
        assert "RUN SUMMARY" in rendered and "3 file(s) scanned" in rendered
        assert "SPACE SAVED" in rendered
        print("  ok  mixed folder: shrink / skip-at-tier / skip-modern + placement")

        # Ledger created; a second run resumes (no re-encode)
        assert (src / ".vtc_processed.log").exists()
        results2 = pipeline.run(cfg)
        out2 = {r.path.name: r.outcome for r in results2}
        # fat is now fat.mp4 (hevc) so it appears under that name; nothing shrinks again
        assert Outcome.SHRINK not in out2.values(), out2
        assert out2.get("lean.mp4") is Outcome.RESUME, out2
        print("  ok  second run resumes (no re-encode)")


def _h264(kbps: int) -> MediaInfo:
    return MediaInfo(path=Path("x.mp4"), ok=True, vcodec="h264",
                     width=1920, height=1080, fps=24.0, bit_rate=kbps * 1000)


def test_shrink_only_when_it_can_clear_the_savings_bar():
    """A shrink must be predicted to clear the post-encode min-saving gate.

    Files merely OVER target used to be encoded and then thrown away by the size
    gate — original safe, but the time wasted and the estimate over-promising.
    """
    # Hardware: it spends its target, so the gate is the ceiling arithmetic itself.
    cfg = pipeline.with_hardware(RunConfig(src=Path("."), tier=Tier.GOOD, out_codec=OutCodec.H264),
                                 "h264_videotoolbox")
    target = target_kbps(cfg.tier, 1920 * 1080, 24.0, cfg.out_codec)
    bar = target / cfg.min_saving_ratio          # source must be at least this fat

    # Comfortably fat: shrink.
    mode, outcome, _ = pipeline.decide(cfg, _h264(int(bar * 1.5)))
    assert mode is Mode.SHRINK and outcome is None, (mode, outcome)

    # In the old dead zone — over target, but the output could never be 25%
    # smaller. Left alone rather than encoded-then-discarded.
    mode, outcome, _ = pipeline.decide(cfg, _h264(int(bar * 0.9)))
    assert mode is None and outcome is Outcome.SKIP_AT_TIER, (mode, outcome)

    # Already at tier: unchanged behaviour.
    mode, outcome, _ = pipeline.decide(cfg, _h264(int(target * 0.9)))
    assert mode is None and outcome is Outcome.SKIP_AT_TIER, (mode, outcome)
    print("  ok  shrink decision requires a predicted saving, not just over-target")


def test_software_assumes_it_lands_under_its_ceiling():
    """Simon, 28 Oct: software (capped CRF) usually finishes under its target, so its
    decision assumes SW_LANDING of it. A file hardware leaves in the dead zone is one
    software tries; the ceiling it is encoded at does not move."""
    from vtc.model import SW_LANDING
    sw = RunConfig(src=Path("."), tier=Tier.GOOD, out_codec=OutCodec.H264)
    hw = pipeline.with_hardware(sw, "h264_videotoolbox")
    target = target_kbps(sw.tier, 1920 * 1080, 24.0, sw.out_codec)
    src = int(target / sw.min_saving_ratio * 0.9)          # hardware's dead zone
    assert pipeline.decide(hw, _h264(src))[0] is None
    mode, _o, enc_target = pipeline.decide(sw, _h264(src))
    assert mode is Mode.SHRINK
    # The encoder's ceiling is still the full target, not the assumed landing.
    assert enc_target == pipeline.file_target_kbps(sw, _h264(src), clamp=True)
    assert enc_target > target * SW_LANDING


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
    print(f"\n{len(fns)} pipeline test(s) done.")


def test_one_file_raising_does_not_end_the_run(monkeypatch):
    # 8 Oct: an exception escaping process_file killed the run loop, and the window
    # froze with nothing encoding. It must become that file's ERROR row instead.
    d = Path(tempfile.mkdtemp())
    names = ["a.mp4", "b.mp4", "c.mp4"]
    for n in names:
        (d / n).write_bytes(b"x")

    def fake(config, ledger, hw, f, *a, **k):
        if f.name == "b.mp4":
            raise FileNotFoundError(2, "No such file or directory", str(f))
        return pipeline.FileResult(f, Outcome.SKIP_AT_TIER)

    monkeypatch.setattr(pipeline, "process_file", fake)
    results = pipeline.run(RunConfig(src=d, ledger_enabled=False, jobs=2))
    by = {r.path.name: r.outcome for r in results}
    assert by == {"a.mp4": Outcome.SKIP_AT_TIER, "b.mp4": Outcome.ERROR,
                  "c.mp4": Outcome.SKIP_AT_TIER}


if __name__ == "__main__":
    _run_all()


def test_a_leftover_utilities_temp_is_not_scanned():
    """utilities.py writes ".<stem>.<tag>.part<ext>" beside the source; one left by a
    crash must not be picked up as a library video by the next scan."""
    import tempfile
    from pathlib import Path
    from vtc import pipeline
    from vtc.config import RunConfig
    d = Path(tempfile.mkdtemp())
    (d / "Film.mp4").write_bytes(b"x")
    (d / ".Film.faststart.part.mp4").write_bytes(b"x")
    names = [p.name for p in pipeline.iter_video_files(RunConfig(src=d))]
    assert names == ["Film.mp4"]
