"""The Confirm screen's free-space line (status item 3): room on the destination
and on local scratch, against the largest single output."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import webapp  # noqa: E402
from vtc.config import OutputMode, RunConfig  # noqa: E402


def test_in_place_measures_the_source_volume(monkeypatch):
    seen = []
    monkeypatch.setattr(webapp.netmove, "free_bytes", lambda p: seen.append(str(p)) or 5)
    sp = webapp.Api._space_check(RunConfig(src=Path("/Volumes/Beast 8TB/Movies")), 9, "a.mkv")
    assert sp["dest_volume"] == "/Volumes/Beast 8TB"
    assert sp["dest_free"] == 5 and sp["need_max"] == 9 and sp["need_name"] == "a.mkv"
    assert seen[0] == "/Volumes/Beast 8TB/Movies"


def test_a_separate_folder_measures_that_folder(monkeypatch):
    monkeypatch.setattr(webapp.netmove, "free_bytes", lambda p: 1)
    cfg = RunConfig(src=Path("/Volumes/RAID/TV"), output_mode=OutputMode.SEPARATE,
                    output_dir=Path("/Users/me/out"))
    sp = webapp.Api._space_check(cfg, 9, "a.mkv")
    assert sp["dest"] == "/Users/me/out" and sp["dest_volume"] == "local"


def test_nothing_to_write_means_no_check():
    assert webapp.Api._space_check(RunConfig(src=Path("/tmp")), 0, "") is None
