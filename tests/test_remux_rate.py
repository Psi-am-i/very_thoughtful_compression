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


def test_time_blocked_on_a_full_disk_is_not_remux_time():
    """A remux that sat behind a full Beast overnight must not teach the ETA that
    remuxes take hours (25-26 Oct: full 19:03, room 03:43)."""
    quick = FileResult(Path("/x/a.mkv"), Outcome.REMUX, src_bytes=3_000_000_000)
    quick.elapsed_s = 420.0
    stuck = FileResult(Path("/x/a.mkv"), Outcome.REMUX, src_bytes=3_000_000_000)
    stuck.elapsed_s, stuck.waited_s = 30_000.0, 29_580.0
    assert webapp._observed_remux_rate([stuck]) == webapp._observed_remux_rate([quick])


def test_wait_for_space_counts_the_wait_on_this_thread():
    from vtc import netmove
    frees = iter([0, 0, 10**12])
    netmove.waited_reset()
    assert netmove.wait_for_space(Path("/tmp"), 10**9, poll=0.05, free=lambda p: next(frees))
    assert 0.08 <= netmove.waited_s() < 2.0
    netmove.waited_reset()
    assert netmove.waited_s() == 0.0
