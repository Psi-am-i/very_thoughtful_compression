"""Encodes that would be thrown away are not done — or not done twice.

11 Oct 2026: four films with 1.5-4.4 Mbps of DTS audio were encoded (video -27%)
and discarded by the 25% min-saving gate (file -20%), on two runs in a row. Two
fixes: a hardware run predicts the whole-file saving before encoding, and every
discarded encode is remembered so the same encode is not repeated.

Run:  pytest tests/test_wasted_encodes.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import encode, pipeline  # noqa: E402
from vtc.config import RunConfig, SourceAction  # noqa: E402
from vtc.ffprobe import AudioTrack, MediaInfo  # noqa: E402
from vtc.ledger import Ledger  # noqa: E402
from vtc.model import OutCodec, Tier  # noqa: E402
from vtc.pipeline import process_file  # noqa: E402
from vtc.result import EncodeResult, Mode, Outcome  # noqa: E402


def _saving_mr_banks(path=Path("/lib/Saving Mr. Banks.mp4")):
    """The real numbers from the 11 Oct run (ffprobe): 720p, video 4,705 kbps,
    one DTS 5.1 track at 1,536 kbps, container 6,226 kbps."""
    return MediaInfo(path=path, ok=True, vcodec="h264", width=1280, height=536, fps=23.976,
                     bit_rate=4_705_343, container_bit_rate=6_225_738, duration=7500.0,
                     audio=[AudioTrack(index=1, codec="dts", channels=6)], audio_bps=1_536_000)


def _cfg(**kw):
    return RunConfig(src=Path("/lib"), out_codec=OutCodec.H264, tier=Tier.STELLAR,
                     min_saving_ratio=0.75, **kw)


# ── 1. hardware predicts the whole-file saving ────────────────────────────────
def test_hardware_skips_a_file_whose_audio_sinks_the_saving():
    info = _saving_mr_banks()
    sw = _cfg()
    hw = pipeline.with_hardware(sw, "h264_videotoolbox")
    assert pipeline.decide(sw, info)[0] is Mode.SHRINK, "software is not gated by prediction"
    mode, outcome, _ = pipeline.decide(hw, info)
    assert mode is None and outcome is Outcome.SKIP_MIN_SAVING, (mode, outcome)


def test_the_same_film_as_an_mkv_is_gated_too():
    """MKV rarely tags a per-stream video bitrate. The gate used to allow every such
    file, so the DTS films it exists for got through whenever they were MKVs (28 Oct).
    Same numbers as Saving Mr. Banks, with only the container's figure and the audio."""
    info = replace(_saving_mr_banks(Path("/lib/Saving Mr. Banks.mkv")), bit_rate=0)
    hw = pipeline.with_hardware(_cfg(remux_to_mp4=False), "h264_videotoolbox")
    mode, outcome, _ = pipeline.decide(hw, info)
    assert mode is None and outcome is Outcome.SKIP_MIN_SAVING, (mode, outcome)


def test_hardware_still_encodes_when_the_whole_file_clears_the_bar():
    info = replace(_saving_mr_banks(), bit_rate=12_000_000, container_bit_rate=12_200_000,
                   audio_bps=200_000)
    hw = pipeline.with_hardware(_cfg(), "h264_videotoolbox")
    assert pipeline.decide(hw, info)[0] is Mode.SHRINK


# ── 2. a discarded encode is remembered ───────────────────────────────────────
def _run_once(monkeypatch, cfg, src, target, calls):
    info = MediaInfo(path=src, ok=True, vcodec="h264", width=1920, height=1080,
                     fps=24.0, bit_rate=8_000_000, duration=60.0)
    monkeypatch.setattr(pipeline, "decide", lambda *a, **k: (Mode.SHRINK, None, target))
    monkeypatch.setattr(encode, "resolve_container", lambda *a, **k: pipeline.Container.MP4)

    def fake(config, info, mode, src_file, tmp, *a, **k):
        calls.append(target)
        size = int(src_file.stat().st_size * 0.85)          # only 15% smaller: thrown away
        Path(tmp).write_bytes(b"x" * size)
        return EncodeResult(ok=True, out_path=tmp, out_bytes=size)
    monkeypatch.setattr(encode, "run_encode", fake)
    return process_file(cfg, Ledger(cfg), "h264_videotoolbox", src, probed={src: info})   # hardware: discards


def test_a_thrown_away_encode_is_not_repeated(monkeypatch):
    d = Path(tempfile.mkdtemp())
    src = d / "film.mkv"
    src.write_bytes(b"s" * 10_000)
    calls: list = []
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)

    r1 = _run_once(monkeypatch, cfg, src, 4000, calls)
    assert r1.outcome is Outcome.SKIP_MIN_SAVING and calls == [4000]

    # A different run-wide setting (it changes the ledger signature, as the modern
    # re-encode switch did on 11 Oct) must not cause the same encode again.
    cfg2 = replace(cfg, reencode_modern=True)
    r2 = _run_once(monkeypatch, cfg2, src, 4000, calls)
    assert r2.outcome is Outcome.SKIP_MIN_SAVING and calls == [4000], "encoded twice"
    assert any("not tried again" in n.message for n in r2.notes)

    # A LOWER target (a tighter tier) could clear the bar: that one is tried.
    cfg3 = replace(cfg, reencode_modern=False, tier=Tier.OK)
    _run_once(monkeypatch, cfg3, src, 3000, calls)
    assert calls == [4000, 3000]

    # A looser saving answer could pass the old result: tried again too.
    cfg4 = replace(cfg, min_saving_ratio=0.90, tier=Tier.GOOD)
    _run_once(monkeypatch, cfg4, src, 4000, calls)
    assert calls == [4000, 3000, 4000]
    src.unlink(missing_ok=True)


def test_forget_and_clear_drop_the_trials_too(monkeypatch):
    d = Path(tempfile.mkdtemp())
    src = d / "film.mkv"
    src.write_bytes(b"s" * 10_000)
    calls: list = []
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    _run_once(monkeypatch, cfg, src, 4000, calls)
    led = Ledger(cfg)
    assert led.trial_says_skip(src, 4000)
    led.forget({str(src.resolve())})
    assert not Ledger(cfg).trial_says_skip(src, 4000), "Forget must forget the trial"

    _run_once(monkeypatch, cfg, src, 4000, calls)
    assert Ledger(cfg).trial_says_skip(src, 4000)
    Ledger(cfg).clear()
    assert not Ledger(cfg).trial_says_skip(src, 4000), "Clear history must clear trials"


# ── 3. the finished file gets the same 10% margin as the decision ─────────────
def _run_at(monkeypatch, cfg, src, ratio):
    info = MediaInfo(path=src, ok=True, vcodec="h264", width=1920, height=1080,
                     fps=24.0, bit_rate=8_000_000, duration=60.0)
    monkeypatch.setattr(pipeline, "decide", lambda *a, **k: (Mode.SHRINK, None, 4000))
    monkeypatch.setattr(encode, "resolve_container", lambda *a, **k: pipeline.Container.MP4)
    monkeypatch.setattr(pipeline, "probe", lambda *a, **k: info)   # validity check passes

    def fake(config, info, mode, src_file, tmp, *a, **k):
        size = int(src_file.stat().st_size * ratio)
        Path(tmp).write_bytes(b"x" * size)
        return EncodeResult(ok=True, out_path=tmp, out_bytes=size)
    monkeypatch.setattr(encode, "run_encode", fake)
    return process_file(cfg, Ledger(cfg), "h264_videotoolbox", src, probed={src: info})   # hardware: discards


def test_keep_ratio_is_the_bar_less_the_convergence_margin():
    cfg = RunConfig(src=Path("/lib"), min_saving_ratio=0.75)
    assert abs(cfg.keep_ratio - 0.775) < 1e-9              # 25% bar -> 22.5% kept
    assert abs(replace(cfg, min_saving_ratio=0.85).keep_ratio - 0.865) < 1e-9   # 15% -> 13.5%
    assert abs(replace(cfg, tier_over_tolerance=1.0).keep_ratio - 0.75) < 1e-9  # no margin


def test_a_saving_just_under_the_bar_is_kept(monkeypatch):
    """25 Oct: thirteen Superstore episodes came out 23.8-24.8% smaller and were thrown
    away at the 25% bar. Within the margin they are kept."""
    d = Path(tempfile.mkdtemp())
    src = d / "Superstore S01E01.mkv"
    src.write_bytes(b"s" * 10_000)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    r = _run_at(monkeypatch, cfg, src, 0.76)
    assert r.outcome is Outcome.SHRINK, r


def test_a_saving_past_the_margin_is_still_thrown_away(monkeypatch):
    d = Path(tempfile.mkdtemp())
    src = d / "film.mkv"
    src.write_bytes(b"s" * 10_000)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    r = _run_at(monkeypatch, cfg, src, 0.78)
    assert r.outcome is Outcome.SKIP_MIN_SAVING
    assert src.read_bytes() == b"s" * 10_000


def test_a_trial_inside_the_new_margin_is_tried_again():
    """A file thrown away at 24% before the margin existed must not be skipped by its
    trial record now that 24% is kept."""
    d = Path(tempfile.mkdtemp())
    src = d / "ep.mkv"
    src.write_bytes(b"s" * 10_000)
    led = Ledger(RunConfig(src=d, min_saving_ratio=0.75))
    led.trial_add(src, 4000, 7_600, 10_000)                 # 24% saved
    assert led.trial_says_skip(src, 4000) is None
    led.trial_add(src, 4000, 8_000, 10_000)                 # 20% saved: still settled
    assert led.trial_says_skip(src, 4000) is not None


def test_a_settled_file_reopens_when_its_trial_would_now_be_kept(monkeypatch):
    """The 14 discarded on 25-26 Oct are in the ledger as done. Under the margin their
    results (23.8-24.8%) are kept, so the next run must look at them again, not skip
    them as already processed."""
    d = Path(tempfile.mkdtemp())
    src = d / "Superstore S01E02.mkv"
    src.write_bytes(b"s" * 10_000)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    led = Ledger(cfg)
    led.add(led.key(src))
    led.trial_add(src, 4000, 7_580, 10_000)               # 24.2% saved, discarded at 25%
    r = _run_at(monkeypatch, cfg, src, 0.758)
    assert r.outcome is Outcome.SHRINK, r


def test_a_settled_file_stays_settled_when_its_trial_still_fails(monkeypatch):
    d = Path(tempfile.mkdtemp())
    src = d / "film.mkv"
    src.write_bytes(b"s" * 10_000)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    led = Ledger(cfg)
    led.add(led.key(src))
    led.trial_add(src, 4000, 8_500, 10_000)               # 15% saved: still not kept
    r = _run_at(monkeypatch, cfg, src, 0.85)
    assert r.outcome is Outcome.RESUME


def test_a_non_default_saving_bar_re_evaluates_the_library():
    base = RunConfig(src=Path("/lib"))
    assert "sav" not in base.settings_signature()           # 25%: old ledgers still match
    assert "sav15" in replace(base, min_saving_ratio=0.85).settings_signature()



# ── 4. a software result under the bar is kept for the user (Simon, 28 Oct) ───
def _software(monkeypatch, cfg, src, ratio, srt=False):
    info = MediaInfo(path=src, ok=True, vcodec="h264", width=1920, height=1080,
                     fps=24.0, bit_rate=8_000_000, duration=60.0)
    monkeypatch.setattr(pipeline, "decide", lambda *a, **k: (Mode.SHRINK, None, 4000))
    monkeypatch.setattr(encode, "resolve_container", lambda *a, **k: pipeline.Container.MP4)
    monkeypatch.setattr(pipeline, "probe", lambda *a, **k: info)   # validity check passes

    def fake(config, info, mode, src_file, tmp, *a, **k):
        size = int(src_file.stat().st_size * ratio)
        Path(tmp).write_bytes(b"n" * size)
        if srt:
            Path(tmp).with_name(Path(tmp).stem + ".eng.srt").write_text("1\n", encoding="utf-8")
        return EncodeResult(ok=True, out_path=tmp, out_bytes=size, sidecars_made=int(srt))
    monkeypatch.setattr(encode, "run_encode", fake)
    return process_file(cfg, Ledger(cfg), None, src, probed={src: info})


def _lib(name="film.mp4"):
    d = Path(tempfile.mkdtemp())
    src = d / name
    src.write_bytes(b"s" * 10_000)
    return d, src


def test_software_under_the_bar_is_kept_beside_the_original(monkeypatch):
    d, src = _lib()
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    r = _software(monkeypatch, cfg, src, 0.88, srt=True)          # 12% smaller, bar 25%
    folder = d / "encode review"
    rev = folder / "film - VTC review copy.mp4"
    assert r.outcome is Outcome.REVIEW, r
    assert src.read_bytes() == b"s" * 10_000, "the original must be untouched"
    assert rev.exists() and rev.stat().st_size == 8_800
    assert (folder / "film - VTC review copy.eng.srt").exists(), "the sidecar travels with it"
    assert (folder / "cover.jpg").read_bytes()[:3] == b"\xff\xd8\xff", "a real JPEG cover"
    assert "not been touched" in (folder / "README.txt").read_text(encoding="utf-8")
    assert Ledger(cfg).trial_says_skip(src, 4000), "the next run does not encode it again"
    assert [e["review"] for e in pipeline.review_pending(cfg)] == [str(rev)]
    assert rev not in [p for p, _ in pipeline._walk(cfg)] if hasattr(pipeline, "_walk") else True
    assert rev not in list(pipeline.iter_video_files(cfg)), "never queued as a library video"


def test_hardware_under_the_bar_and_software_that_grew_are_discarded(monkeypatch):
    d, src = _lib()
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    r = _software(monkeypatch, cfg, src, 1.02)                    # grew: never kept
    assert r.outcome is Outcome.SKIP_MIN_SAVING
    assert not (d / "encode review").exists()


def test_keep_new_places_it_as_the_destination_says(monkeypatch):
    d, src = _lib()
    cfg = RunConfig(src=d, source_action=SourceAction.ARCHIVE, min_saving_ratio=0.75)
    _software(monkeypatch, cfg, src, 0.88, srt=True)
    entry = pipeline.review_pending(cfg)[0]
    pipeline.review_decide(cfg, entry, keep_new=True)
    assert src.read_bytes() == b"n" * 8_800, "the kept result now has the original's name"
    archived = list(d.rglob("film.mp4"))
    assert any(p != src and p.read_bytes() == b"s" * 10_000 for p in archived), "original archived"
    assert (d / "film.eng.srt").exists()
    assert not (d / "encode review").exists()
    assert pipeline.review_pending(cfg) == []


def test_keep_original_deletes_the_kept_result(monkeypatch):
    d, src = _lib()
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    _software(monkeypatch, cfg, src, 0.88, srt=True)
    pipeline.review_decide(cfg, pipeline.review_pending(cfg)[0], keep_new=False)
    assert src.read_bytes() == b"s" * 10_000
    assert not (d / "encode review").exists()
    assert pipeline.review_pending(cfg) == []


def test_a_review_file_deleted_in_finder_is_simply_gone(monkeypatch):
    d, src = _lib()
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    _software(monkeypatch, cfg, src, 0.88)
    (d / "encode review" / "film - VTC review copy.mp4").unlink()
    assert pipeline.review_pending(cfg) == []


def test_sidecars_travel_for_a_bracketed_radarr_name(monkeypatch):
    """Square brackets are glob syntax, and almost every library file is named like
    'Film (1984) {tmdb-1} - [Bluray-1080p][DTS 5.1][x264].mkv'. The sidecar lookup
    globbed the raw name, so for those files a sidecar .srt never moved (28 Oct)."""
    d, src = _lib("Splash (1984) {tmdb-2619} - [Bluray-1080p][DTS 5.1][x264].mp4")
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    _software(monkeypatch, cfg, src, 0.88, srt=True)
    rev = pipeline.review_path(src, ".mp4")
    assert rev.with_name(rev.stem + ".eng.srt").exists()
    pipeline.review_decide(cfg, pipeline.review_pending(cfg)[0], keep_new=True)
    assert src.with_name(src.stem + ".eng.srt").exists()
    assert not (d / "encode review").exists(), "the folder goes once nothing is left to decide"
    assert not src.with_name(src.stem + " - VTC review copy.eng.srt").exists()



def test_the_review_folder_stays_while_another_copy_waits(monkeypatch):
    """Two films in one folder (a season, say): deciding one keeps the folder for the other."""
    d, a = _lib("ep1.mp4")
    b = d / "ep2.mp4"
    b.write_bytes(b"s" * 10_000)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, min_saving_ratio=0.75)
    _software(monkeypatch, cfg, a, 0.88)
    _software(monkeypatch, cfg, b, 0.88)
    first = next(e for e in pipeline.review_pending(cfg) if e["src"] == str(a))
    pipeline.review_decide(cfg, first, keep_new=False)
    assert (d / "encode review" / "ep2 - VTC review copy.mp4").exists()
    assert (d / "encode review" / "cover.jpg").exists()
