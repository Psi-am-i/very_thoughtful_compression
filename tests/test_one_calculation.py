"""One calculation per quantity (Simon, 28 Oct): every front end must price a file
exactly as the run does. These tests build the same settings every way the app
does and compare the engine's answers, so a front end that re-derives a number,
or forgets to resolve its encoder, fails here rather than on someone's library."""
from __future__ import annotations

import builtins
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import cli, encode, pipeline, webapp  # noqa: E402
from vtc.ffprobe import AudioTrack, MediaInfo  # noqa: E402
from vtc.model import OutCodec, Tier  # noqa: E402

LIB = Path("/lib")


def _film(name="film.mkv", mbps=8.0, audio_kbps=1536, video_tagged=True) -> MediaInfo:
    return MediaInfo(path=LIB / name, ok=True, vcodec="h264", width=1920, height=1080,
                     fps=23.976, duration=7200.0,
                     bit_rate=int(mbps * 1e6) if video_tagged else 0,
                     container_bit_rate=int(mbps * 1e6) + audio_kbps * 1000,
                     audio=[AudioTrack(index=1, codec="dts", channels=6)],
                     audio_bps=audio_kbps * 1000)


@pytest.fixture
def hw(monkeypatch):
    """A machine with hardware H.264/H.265, whatever this one has."""
    monkeypatch.setattr(encode, "select_hw_encoder",
                        lambda c: None if c.encoder.value == "software"
                        else {"h264": "h264_videotoolbox", "h265": "hevc_videotoolbox"}.get(c.out_codec.value))


def _app(codec, quality):
    return webapp.build_config(LIB, {"codec": {"h264": 0, "h265": 1}[codec], "quality": quality,
                                     "saving": 1, "encoder": 0, "dest": 1, "adv": {}})


def _cli_flags(codec, tier):
    a = cli.build_parser().parse_args([str(LIB), "--codec", codec, "--tier", tier])
    return pipeline.resolve_encoder(cli.config_from_args(a))


def _cli_prompts(monkeypatch, codec, tier_n):
    answers = iter([{"h264": "1", "h265": "2"}[codec], str(tier_n)])
    monkeypatch.setattr(builtins, "input", lambda *_: next(answers, ""))
    monkeypatch.setattr(builtins, "print", lambda *a, **k: None)
    return pipeline.resolve_encoder(cli.interactive_config(LIB))


@pytest.mark.parametrize("codec,tier,qi", [("h265", "excellent", 2), ("h264", "good", 1),
                                            ("h265", "ok", 0)])
def test_every_front_end_prices_a_file_the_same(hw, monkeypatch, codec, tier, qi):
    info = _film()
    configs = {"app": _app(codec, qi), "cli flags": _cli_flags(codec, tier),
               "cli prompts": _cli_prompts(monkeypatch, codec, qi + 1)}
    targets = {k: pipeline.file_target_kbps(c, info) for k, c in configs.items()}
    decisions = {k: pipeline.decide(c, info)[:2] for k, c in configs.items()}
    assert len(set(targets.values())) == 1, targets
    assert len(set(decisions.values())) == 1, decisions
    assert all(c.hardware for c in configs.values()), "every front end resolves its encoder"


def _library():
    """A mixed shelf: lean, fat, fat-with-DTS, MKV without a per-stream bitrate."""
    return [(_film("lean.mp4", mbps=3.0, audio_kbps=192), 3_000_000_000),
            (_film("fat.mp4", mbps=14.0, audio_kbps=448), 13_000_000_000),
            (_film("dts.mkv", mbps=9.0, audio_kbps=1536), 9_500_000_000),
            (_film("untagged.mkv", mbps=12.0, audio_kbps=640, video_tagged=False), 11_500_000_000)]


def test_estimate_picker_and_plan_agree_to_the_byte(hw, tmp_path):
    lib = [(replace_path(i, tmp_path), size) for i, size in _library()]
    api = webapp.Api()
    api._adv = {}
    api._src = tmp_path
    api._probes = lib
    api._probed_for = tmp_path
    answers = {"codec": 1, "quality": 1, "saving": 1, "encoder": 0, "dest": 1, "adv": {}}
    cfg = webapp.build_config(tmp_path, answers)
    rows = pipeline.plan(cfg, lib, trials=pipeline.Ledger(cfg))
    enc = [r for r in rows if r.encodes]
    assert enc, "the shelf should have something to encode at GOOD"
    est = api.estimate(answers)
    assert est["work_files"] == len(enc)
    assert est["work_bytes"] == sum(r.size for r in enc)
    assert est["work_out_bytes"] == sum(r.predicted for r in enc)
    picks = {Path(f["path"]).name: f["saving"] for f in api.reencode_candidates(answers)["files"]}
    assert picks == {r.path.name: round(100 * r.saved / r.size) for r in enc}


def replace_path(info, folder):
    from dataclasses import replace
    return replace(info, path=folder / info.path.name)


def test_tier_labels_are_the_run_targets_at_the_reference_frame(hw):
    """Every tier label (About table, Advanced editor, CLI) quotes pipeline.tier_rates,
    which must equal what a run targets for a 1080p24 file in each path."""
    api = webapp.Api()
    api._adv = {}
    tiers = api.tier_summary({})["tiers"]
    ref = MediaInfo(path=LIB / "ref.mp4", ok=True, vcodec="h264", width=1920, height=1080,
                    fps=24.0, duration=3600.0)
    for qi, name in enumerate(["OK", "GOOD", "EXCELLENT", "STELLAR", "INSANE"]):
        run_hw = _app("h265", qi)              # hardware resolved, as the run is
        assert round(pipeline.file_target_kbps(run_hw, ref) / 1000, 2) == tiers[name]["h265_hw"]
        sw = webapp.build_config(LIB, {"codec": 1, "quality": qi, "saving": 1, "encoder": 1,
                                       "dest": 1, "adv": {}})
        assert not sw.hardware
        assert round(pipeline.file_target_kbps(sw, ref) / 1000, 2) == tiers[name]["h265_sw"]


def test_retuned_tier_shows_in_its_label():
    api = webapp.Api()
    a = api.tier_summary({"bpp": {"EXCELLENT": 0.2}})["tiers"]["EXCELLENT"]
    # target_kbps is a whole number of kbps: 0.2 × 1920 × 1080 × 24 = 9,953 kbps.
    assert a["score"] == 200 and a["h264"] == round(int(0.2 * 1920 * 1080 * 24 / 1000) / 1000, 2)


# ── the page must not re-derive engine numbers ───────────────────────────────
HTML = Path(__file__).resolve().parent.parent / "vtc" / "vtc_app_v3.html"
# Arithmetic that re-implements the engine's pricing: frame-size products, the
# frame-rate curve's exponent, and codec factors applied to a rate.
_PRICING = [r"1920\s*\*\s*1080", r"0\.322", r"\*\s*\(?\s*\(?window\.ADV\s*&&\s*ADV\.hevcHd"]


def test_page_pricing_arithmetic_lives_only_in_mock_code():
    """Every number the page shows about a tier, a file or a time comes from the
    engine. The standalone mock (no engine) keeps a fallback; any such line must sit
    within 30 lines below a comment naming the mock, so a new re-derivation in live
    code fails here (28 Oct: one tier read three different Mbps figures)."""
    import re
    lines = HTML.read_text(encoding="utf-8").splitlines()
    bad = []
    for n, line in enumerate(lines):
        if any(re.search(p, line) for p in _PRICING):
            window = "\n".join(lines[max(0, n - 30):n + 1]).lower()
            if "mock" not in window:
                bad.append(f"{n + 1}: {line.strip()[:100]}")
    assert not bad, "pricing arithmetic outside mock code:\n" + "\n".join(bad)


def test_page_default_densities_are_the_engines():
    import re
    m = re.search(r"const BPP_DEFAULTS = \{([^}]*)\}", HTML.read_text(encoding="utf-8"))
    page = {k: float(v) for k, v in re.findall(r"(\w+):([\d.]+)", m.group(1))}
    assert page == {t.name: pytest.approx(t.bpp, abs=1e-4) for t in Tier}
