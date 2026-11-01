"""Resume-session tests — a run interrupted by a crash/force-quit/reboot can be
continued on next launch. The persisted intent (src + answers) round-trips, and a
session whose source folder is unreachable is not offered but kept, and quitting the
app mid-run keeps the session.

Run:  python tests/test_session.py   |   pytest tests/test_session.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import webapp  # noqa: E402


def test_session_roundtrip(monkeypatch):
    d = Path(tempfile.mkdtemp())
    sp = d / "vtc_session.json"
    monkeypatch.setattr(webapp, "_session_path", lambda: sp)
    src = d / "lib"
    src.mkdir()

    api = webapp.Api()
    api._src = src
    api._save_session({"quality": 1, "codec": 0})
    assert sp.exists(), "session not written at run start"
    assert api.pending_session() == {"src": str(src)}

    api.discard_session()
    assert not sp.exists()
    assert api.pending_session() == {}
    print("  ok  session save -> pending -> discard round-trips")


def test_pending_session_ignores_vanished_folder(monkeypatch):
    d = Path(tempfile.mkdtemp())
    sp = d / "vtc_session.json"
    monkeypatch.setattr(webapp, "_session_path", lambda: sp)
    sp.write_text(json.dumps({"src": str(d / "gone"), "answers": {}}), encoding="utf-8")

    api = webapp.Api()
    assert api.pending_session() == {}          # nothing to resume onto right now
    # ...but kept: an unmounted network/external drive is the usual cause, and the
    # session must still be offered on the next launch once the drive is back.
    assert sp.exists(), "a session whose folder is unreachable must survive to a later launch"
    print("  ok  pending session with a missing source folder is not offered, and kept")


def _worker_end(monkeypatch, closing: bool) -> bool:
    """Run the real run worker on an empty folder with the pipeline stubbed out, and
    report whether the resume session survived the end of the run."""
    from vtc import pipeline
    from vtc.config import RunConfig
    d = Path(tempfile.mkdtemp())
    sp = d / "vtc_session.json"
    monkeypatch.setattr(webapp, "_session_path", lambda: sp)
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: [])
    monkeypatch.setattr(webapp, "_APP_CLOSING", webapp.threading.Event())
    if closing:
        webapp._APP_CLOSING.set()
    src = d / "lib"
    src.mkdir()
    api = webapp.Api()
    api._src = src
    api._save_session({})
    api._run_worker(RunConfig(src=src), files=[])
    return sp.exists()


def test_run_finishing_clears_session(monkeypatch):
    assert not _worker_end(monkeypatch, closing=False)
    print("  ok  a run that ends on its own (finish / Stop / Abort) forgets the session")


def test_app_shutdown_mid_run_keeps_session(monkeypatch):
    # Closing the window aborts the run through the same flag as Abort; it must not
    # count as the user being finished with the run.
    assert _worker_end(monkeypatch, closing=True)
    print("  ok  quitting the app mid-run keeps the session for resume")


def _run_all():
    print("(run under pytest — these use the monkeypatch fixture)")


if __name__ == "__main__":
    _run_all()
