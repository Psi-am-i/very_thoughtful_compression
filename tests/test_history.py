"""Processing-history viewer — what the Settings list shows, and forgetting files.

Run:  pytest tests/test_history.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc import webapp  # noqa: E402
from vtc.config import RunConfig  # noqa: E402
from vtc.ledger import Ledger  # noqa: E402


def _library():
    src = Path(tempfile.mkdtemp())
    (src / "sub").mkdir()
    files = {n: src / n for n in ("kept.mp4", "sub/edited.mp4", "gone.mp4")}
    for f in files.values():
        f.write_bytes(b"x" * 100)
    led = Ledger(RunConfig(src=src))
    for f in files.values():
        led.add(led.key(f))
    files["sub/edited.mp4"].write_bytes(b"y" * 200)     # replaced in place since
    files["gone.mp4"].unlink()
    api = webapp.Api()
    api._src = src
    return api, src, files


def test_rows_say_whether_the_entry_still_matches_the_file():
    api, _, _ = _library()
    r = api.history_entries()
    states = {row["rel"]: row["state"] for row in r["rows"]}
    assert states == {"gone.mp4": "missing", "kept.mp4": "unchanged",
                      os.path.join("sub", "edited.mp4"): "changed"}
    assert all(row["settings"] for row in r["rows"])
    assert r["running"] is False


def test_forget_drops_the_file_and_refuses_during_a_run():
    api, _, files = _library()
    kept = str(files["kept.mp4"].resolve())
    api._runs_active = 1
    assert "error" in api.forget_history([kept])
    assert "error" in api.clear_history()
    assert len(api.history_entries()["rows"]) == 3     # untouched while running
    api._runs_active = 0
    res = api.forget_history([kept])
    assert res == {"removed": 1, "entries": 2}
    assert kept not in [row["path"] for row in api.history_entries()["rows"]]


def test_rows_judged_against_the_current_settings():
    # An entry only skips under the signature it was written with: a tier change
    # makes every unchanged file "other", and the list must not claim otherwise.
    src = Path(tempfile.mkdtemp())
    a, b = src / "a.mp4", src / "b.mp4"
    a.write_bytes(b"a" * 100)
    b.write_bytes(b"b" * 100)
    answers = {"codec": 1, "quality": 3, "resize": 0, "saving": 2, "encoder": 1,
               "dest": 1, "ignore": 0, "adv": {}}
    now = webapp.build_config(src, answers)
    other = webapp.build_config(src, dict(answers, quality=0))
    assert now.settings_signature() != other.settings_signature()
    Ledger(now).add(Ledger(now).key(a))
    Ledger(other).add(Ledger(other).key(b))
    api = webapp.Api()
    api._src = src
    judged = api.history_entries(answers)
    assert judged["judged"] is True
    assert {r["rel"]: r["state"] for r in judged["rows"]} == {"a.mp4": "skip", "b.mp4": "other"}
    plain = api.history_entries()
    assert plain["judged"] is False
    assert {r["state"] for r in plain["rows"]} == {"unchanged"}
    assert api.history_info()["entries"] == 2
