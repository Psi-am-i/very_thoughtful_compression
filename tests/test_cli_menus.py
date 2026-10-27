"""The CLI's interactive menus offer the same choices as the app (Simon, 27 Oct)."""
from __future__ import annotations

import builtins
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import cli  # noqa: E402
from vtc.model import OutCodec  # noqa: E402


def _run(monkeypatch, answers):
    it = iter(answers)
    monkeypatch.setattr(builtins, "input", lambda *_: next(it, ""))
    monkeypatch.setattr(builtins, "print", lambda *a, **k: None)
    return cli.interactive_config(Path("/tmp"))


def test_defaults_are_h265_and_25_percent(monkeypatch):
    cfg = _run(monkeypatch, [])
    assert cfg.out_codec is OutCodec.H265
    assert abs(cfg.min_saving_ratio - 0.75) < 1e-9


def test_av1_and_the_three_preset_bars(monkeypatch):
    assert _run(monkeypatch, ["3"]).out_codec is OutCodec.AV1
    assert _run(monkeypatch, ["1"]).out_codec is OutCodec.H264
    for choice, ratio in (("1", 0.85), ("2", 0.75), ("3", 0.60)):
        cfg = _run(monkeypatch, ["", "", choice])
        assert abs(cfg.min_saving_ratio - ratio) < 1e-9, (choice, cfg.min_saving_ratio)


def test_custom_bar_is_1_to_90_and_reasks_until_valid(monkeypatch):
    cfg = _run(monkeypatch, ["", "", "4", "95", "abc", "33%"])
    assert abs(cfg.min_saving_ratio - 0.67) < 1e-9
