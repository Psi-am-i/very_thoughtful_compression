"""Ledger tests — resume behavior and settings-signature scoping.

Runnable two ways:  pytest tests/   |   python tests/test_ledger.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vtc.config import RunConfig  # noqa: E402
from vtc.ledger import Ledger  # noqa: E402
from vtc.model import Tier  # noqa: E402


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def test_add_then_has():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        f = src / "clip.mkv"
        _write(f, b"hello world")
        led = Ledger(RunConfig(src=src))
        assert led.enabled is True
        key = led.key(f)
        assert led.has(key) is False
        led.add(key)
        assert led.has(key) is True


def test_size_or_mtime_change_invalidates():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        f = src / "clip.mkv"
        _write(f, b"small")
        led = Ledger(RunConfig(src=src))
        key_before = led.key(f)
        led.add(key_before)
        assert led.has(key_before) is True

        # Change size (and mtime); the file's key must differ and not hit.
        _write(f, b"a much larger payload than before")
        os.utime(f, (100.0, 200.0))
        key_after = led.key(f)
        assert key_after != key_before
        assert led.has(key_after) is False


def test_signature_scopes_keys():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        f = src / "clip.mkv"
        _write(f, b"contents")

        cfg_a = RunConfig(src=src, tier=Tier.EXCELLENT)
        cfg_b = RunConfig(src=src, tier=Tier.GOOD)
        led_a = Ledger(cfg_a)
        led_b = Ledger(cfg_b)

        key_a = led_a.key(f)
        key_b = led_b.key(f)
        assert key_a != key_b

        led_a.add(key_a)
        # The other-signature ledger sees the same file but must not resume it.
        assert led_a.has(key_a) is True
        assert led_b.has(key_b) is False


def test_disabled_is_noop():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        f = src / "clip.mkv"
        _write(f, b"contents")
        led = Ledger(RunConfig(src=src, ledger_enabled=False))
        assert led.enabled is False
        key = led.key(f)
        assert led.has(key) is False
        led.add(key)  # harmless no-op
        assert led.has(key) is False
        # No ledger file should have been created.
        assert not (src / ".vtc_processed.log").exists()


def test_missing_file_uses_zero_stat():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        missing = src / "gone.mkv"
        led = Ledger(RunConfig(src=src))
        key = led.key(missing)  # must not raise
        assert key.endswith("\t0\t0")


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\n{len(fns)} ledger tests passed.")


def test_forget_removes_only_the_named_files_at_every_signature():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        a, b = src / "a.mkv", src / "b.mkv"
        _write(a, b"aaaa")
        _write(b, b"bbbb")
        good = Ledger(RunConfig(src=src, tier=Tier.GOOD))
        best = Ledger(RunConfig(src=src, tier=Tier.INSANE))
        for led in (good, best):
            led.add(led.key(a))
            led.add(led.key(b))
        assert good.count() == 4
        removed = good.forget({str(a.resolve())})
        assert removed == 2                      # both signatures' lines for a.mkv
        assert good.has(good.key(a)) is False and best.has(best.key(a)) is False
        assert good.has(good.key(b)) is True and best.has(best.key(b)) is True
        assert [e["path"] for e in good.entries()] == [str(b.resolve())] * 2
        # nothing left behind beside the history
        assert sorted(p.name for p in src.iterdir()) == [".vtc_processed.log", "a.mkv", "b.mkv"]


def test_forget_unknown_path_leaves_file_untouched():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d)
        a = src / "a.mkv"
        _write(a, b"aaaa")
        led = Ledger(RunConfig(src=src))
        led.add(led.key(a))
        before = led.path.read_bytes()
        assert led.forget({"/nowhere/x.mkv"}) == 0
        assert led.path.read_bytes() == before


if __name__ == "__main__":
    _run_all()
