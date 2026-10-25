"""Disk-full tests — a full destination waits for room, it does not fail every file.

Regression for 25 Oct: Beast 8TB at 161 MB free. Each 3.3 GB remux was written to
scratch and then failed on the copy back, one after another, with nothing on screen
but "Working… 0/172".

Run:  python tests/test_disk_full.py   |   pytest tests/test_disk_full.py
"""
from __future__ import annotations

import errno
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import encode, netmove, pipeline  # noqa: E402
from vtc.config import OutputMode, RunConfig, SourceAction  # noqa: E402
from vtc.ffprobe import MediaInfo  # noqa: E402
from vtc.ledger import Ledger  # noqa: E402
from vtc.pipeline import process_file  # noqa: E402
from vtc.result import EncodeResult, Outcome  # noqa: E402

_ORIG = b"ORIGINAL" * 1000
_NEW = b"NEWREMUX" * 900
GB = 1_000_000_000


def _frees(*values):
    """A free-space measurement that returns `values` in turn, then the last forever."""
    seq = list(values)
    return lambda _p: seq.pop(0) if len(seq) > 1 else seq[0]


# ── netmove.wait_for_space ────────────────────────────────────────────────────
def test_enough_room_is_silent():
    events = []
    ok = netmove.wait_for_space(Path("/x"), 5 * GB, notify=lambda *a: events.append(a),
                                free=_frees(9 * GB), poll=0)
    assert ok and events == []


def test_full_banners_then_continues_when_space_is_freed():
    events = []
    ok = netmove.wait_for_space(Path("/Volumes/Beast 8TB/TV"), 4 * GB,
                                notify=lambda *a: events.append(a),
                                free=_frees(GB // 10, GB, 5 * GB), poll=0)
    assert ok
    assert events[0] == (netmove.FULL, "/Volumes/Beast 8TB", {"free": GB // 10, "need": 4 * GB})
    assert events[-1] == (netmove.ROOM, "/Volumes/Beast 8TB")
    assert len(events) == 2


def test_stop_ends_the_wait_without_announcing_room():
    events = []
    ok = netmove.wait_for_space(Path("/Volumes/Beast 8TB/TV"), 4 * GB,
                                notify=lambda *a: events.append(a),
                                give_up=lambda: True, free=_frees(0), poll=0)
    assert not ok
    assert [e[0] for e in events] == [netmove.FULL]


def test_an_unanswering_volume_is_not_reported_full():
    """A volume that cannot be measured is the STUCK guard's business, not this one's."""
    events = []
    ok = netmove.wait_for_space(Path("/Volumes/Gone"), GB, notify=lambda *a: events.append(a),
                                free=lambda _p: None, poll=0)
    assert ok and events == []


def test_room_is_sent_once_when_the_last_waiter_leaves(monkeypatch):
    """jobs=2: two workers wait on one full disk. The banner must not say "continuing"
    while the second is still blocked."""
    events = []
    key = "/Volumes/Beast 8TB"
    netmove._space_waiters[key] = 1          # another worker is already waiting
    try:
        netmove.wait_for_space(Path(key + "/TV"), GB, notify=lambda *a: events.append(a),
                               free=_frees(0, 2 * GB), poll=0)
        assert [e[0] for e in events] == [netmove.FULL]
        assert netmove._space_waiters[key] == 1
    finally:
        netmove._space_waiters.pop(key, None)


def test_free_bytes_measures_a_folder_not_yet_created():
    d = Path(tempfile.mkdtemp())
    assert (netmove.free_bytes(d / "new" / "deeper") or 0) > 0


# ── process_file ──────────────────────────────────────────────────────────────
def _remux_case(monkeypatch):
    d = Path(tempfile.mkdtemp())
    src = d / "Show - S01E01 [h264].mkv"
    src.write_bytes(_ORIG)
    cfg = RunConfig(src=d, source_action=SourceAction.DELETE, output_mode=OutputMode.INPLACE)
    info = MediaInfo(path=src, ok=True, vcodec="h264", width=1920, height=1080,
                     fps=24.0, bit_rate=8_000_000, duration=60.0)
    monkeypatch.setattr(pipeline, "probe", lambda *a, **k: info)
    monkeypatch.setattr(pipeline, "decide", lambda *a, **k: (pipeline.Mode.REMUX, None, 0))
    monkeypatch.setattr(encode, "resolve_container", lambda *a, **k: pipeline.Container.MP4)
    encodes = []

    def _fake_encode(config, info, mode, src_file, tmp, *a, **k):
        encodes.append(tmp)
        tmp.write_bytes(_NEW)
        return EncodeResult(ok=True, out_path=tmp, out_bytes=len(_NEW))
    monkeypatch.setattr(encode, "run_encode", _fake_encode)
    monkeypatch.setattr(netmove, "_SPACE_POLL_S", 0)
    monkeypatch.setattr(pipeline, "TMPROOT", d / "scratch")   # not the real scratch dir
    return d, src, cfg, encodes


def test_a_full_disk_waits_before_encoding(monkeypatch):
    d, src, cfg, encodes = _remux_case(monkeypatch)
    events = []
    frees = _frees(0, 0, 10 * GB)             # full, still full, then room
    monkeypatch.setattr(netmove, "free_bytes", lambda p, *a, **k: frees(p))
    r = process_file(cfg, Ledger(cfg), None, src, notify=lambda *a: events.append(a))
    assert r is not None and r.outcome is Outcome.REMUX, r
    kinds = [e[0] for e in events]
    assert kinds[0] == netmove.FULL and netmove.ROOM in kinds
    assert len(encodes) == 1


def test_stopping_while_waiting_for_room_writes_nothing(monkeypatch):
    d, src, cfg, encodes = _remux_case(monkeypatch)
    monkeypatch.setattr(netmove, "free_bytes", lambda *a, **k: 0)
    monkeypatch.setattr(pipeline, "stop_requested", lambda: True)
    r = process_file(cfg, Ledger(cfg), None, src)
    assert r is None                          # dropped, not an ERROR row
    assert encodes == []                      # the encode was never spent
    assert src.read_bytes() == _ORIG


def test_disk_filling_at_placement_waits_and_retries(monkeypatch):
    """The prediction said it fit, then the copy hit ENOSPC: keep the encoded temp,
    wait for room, and place it — no ERROR, no second encode."""
    d, src, cfg, encodes = _remux_case(monkeypatch)
    frees = _frees(10 * GB, 10 * GB, 0, 0, 10 * GB)   # pre-checks pass; full at placement; freed
    monkeypatch.setattr(netmove, "free_bytes", lambda p, *a, **k: frees(p))
    real_place = pipeline._place
    calls = []

    def _place(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_place(*a, **k)
    monkeypatch.setattr(pipeline, "_place", _place)
    events = []
    r = process_file(cfg, Ledger(cfg), None, src, notify=lambda *a: events.append(a))
    assert r is not None and r.outcome is Outcome.REMUX, r
    assert len(calls) == 2 and len(encodes) == 1
    assert (d / "Show - S01E01 [h264].mp4").read_bytes() == _NEW
    assert [e[0] for e in events] == [netmove.FULL, netmove.ROOM]


def test_a_disk_that_claims_room_but_refuses_writes_fails_the_file(monkeypatch):
    d, src, cfg, encodes = _remux_case(monkeypatch)
    monkeypatch.setattr(netmove, "free_bytes", lambda *a, **k: 10 * GB)

    def _full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(pipeline, "_place", _full)
    r = process_file(cfg, Ledger(cfg), None, src)
    assert r is not None and r.outcome is Outcome.ERROR
    assert "full" in r.notes[0].message
    assert src.read_bytes() == _ORIG
