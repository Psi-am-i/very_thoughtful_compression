"""Hardware H.265 is priced on its own factors (model.HW_HEVC_FACTORS).

Measured 11 Oct 2026: VideoToolbox at the software target was judged worse than
x265 blind on 3 of 4 clips, so a hardware run gets a larger budget.
"""
from __future__ import annotations

import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import pipeline  # noqa: E402
from vtc.config import RunConfig  # noqa: E402
from vtc.ffprobe import MediaInfo  # noqa: E402
from vtc.model import HEVC_FACTOR_HD, OutCodec  # noqa: E402

_INFO = MediaInfo(path=Path("/lib/a.mkv"), ok=True, vcodec="h264", width=1920,
                  height=1080, fps=24.0, bit_rate=30_000_000)


def _target(cfg):
    return pipeline.decide(cfg, _INFO)[2]


def test_hardware_h265_is_handed_0_80_at_hd():
    sw = RunConfig(src=Path("/lib"), out_codec=OutCodec.H265)
    hw = pipeline.with_hardware(sw, "hevc_videotoolbox")
    assert abs(hw.hevc_factors()[0] - 0.80) < 1e-9
    assert abs(_target(hw) / _target(sw) - 0.80 / HEVC_FACTOR_HD) < 0.01


def test_hardware_factors_held_when_software_hd_moved():
    # C2 moved the software HD factor to 0.70 (5 Nov 2026); hardware stays at
    # 0.80 / 0.667 / 0.60 until Simon decides whether it follows.
    hw = pipeline.with_hardware(RunConfig(src=Path("/lib"), out_codec=OutCodec.H265),
                                "hevc_videotoolbox")
    assert [round(f, 3) for f in hw.hevc_factors()] == [0.80, 0.667, 0.60]


def test_only_hardware_h265_changes():
    for codec in (OutCodec.H264, OutCodec.AV1):
        c = RunConfig(src=Path("/lib"), out_codec=codec)
        assert pipeline.with_hardware(c, "anything").hevc_hardware is False
    c = RunConfig(src=Path("/lib"), out_codec=OutCodec.H265)
    assert pipeline.with_hardware(c, None).hevc_hardware is False


def test_a_file_picked_for_software_keeps_the_software_price():
    sw = RunConfig(src=Path("/lib"), out_codec=OutCodec.H265)
    hw = replace(pipeline.with_hardware(sw, "hevc_videotoolbox"),
                 software_files=(str(_INFO.path),))
    assert _target(hw) == _target(sw)


def test_hardware_runs_have_their_own_history():
    sw = RunConfig(src=Path("/lib"), out_codec=OutCodec.H265)
    hw = pipeline.with_hardware(sw, "hevc_videotoolbox")
    assert sw.settings_signature() != hw.settings_signature()
