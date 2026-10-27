"""A remux is priced by its size at the rate its route has managed (status item 2):
over the network one film takes minutes, not the flat 10 s it used to be given."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import webapp  # noqa: E402
from vtc.config import OutputMode, RunConfig  # noqa: E402
from vtc.result import FileResult, Outcome  # noqa: E402


def test_the_route_is_source_volume_to_destination_volume_and_jobs():
    cfg = RunConfig(src=Path("/Volumes/Beast 8TB/Movies"), jobs=2)
    assert webapp._remux_key(cfg) == "/Volumes/Beast 8TB>/Volumes/Beast 8TB|j2"
    cfg = RunConfig(src=Path("/Users/me/Movies"), output_mode=OutputMode.SEPARATE,
                    output_dir=Path("/Volumes/RAID/out"))
    assert webapp._remux_key(cfg) == "local>/Volumes/RAID|j1"


def test_only_remuxes_count_toward_the_rate():
    remux = FileResult(Path("/x/a.mkv"), Outcome.REMUX, src_bytes=3_000_000_000)
    remux.elapsed_s = 420.0
    encode = FileResult(Path("/x/b.mkv"), Outcome.SHRINK, src_bytes=9_000_000_000)
    encode.elapsed_s = 60.0
    rate = webapp._observed_remux_rate([remux, encode])
    assert abs(rate - 3e9 / 420) < 1
    assert webapp._observed_remux_rate([encode]) is None


def test_a_finished_run_stores_the_remux_rate_for_its_route(monkeypatch):
    monkeypatch.setattr(webapp, "_save_settings", lambda adv: None)
    api = webapp.Api()
    api._adv = {}
    cfg = RunConfig(src=Path("/Volumes/Beast 8TB/Movies"), jobs=2)
    r = FileResult(Path("/Volumes/Beast 8TB/Movies/a.mkv"), Outcome.REMUX, src_bytes=4_200_000_000)
    r.elapsed_s = 420.0
    api._record_rate(cfg, [r])
    assert api._adv["remuxRates"] == {"/Volumes/Beast 8TB>/Volumes/Beast 8TB|j2": 1e7}
    assert "remuxRates" in webapp._ENGINE_OWNED
