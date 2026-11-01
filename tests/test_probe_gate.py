"""The background probe pass yields to the user (Simon, 1 Nov): one probe at a time
while they are choosing, none while a file dialog is open or previews encode, full
speed only while the start step waits for the exact estimate. On 1 Nov the pass ran
12 probes at once and a folder dialog took 30 s or more to show a directory."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vtc import pipeline  # noqa: E402
from vtc.config import RunConfig  # noqa: E402
from vtc.ffprobe import MediaInfo  # noqa: E402


def _run_pass(monkeypatch, gate, n=24, hold=0.05, stale=None):
    """Probe n fake files through probe_many; return (infos, peak concurrency)."""
    live = peak = 0
    lock = threading.Lock()

    def fake_probe(path, ffprobe=None):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        time.sleep(hold)
        with lock:
            live -= 1
        return MediaInfo(path=path, ok=True, vcodec="h264")

    monkeypatch.setattr(pipeline, "probe", fake_probe)
    files = [Path(f"/x/{i}.mkv") for i in range(n)]
    out = list(pipeline.probe_many(RunConfig(src=Path("/x")), files, stale=stale, gate=gate))
    return out, peak


def test_without_a_gate_the_pass_runs_at_full_concurrency(monkeypatch):
    _, peak = _run_pass(monkeypatch, None)
    assert peak > 1


def test_in_the_background_one_probe_runs_at_a_time(monkeypatch):
    out, peak = _run_pass(monkeypatch, pipeline.ProbeGate(gap=0.0), n=8, hold=0.01)
    assert len(out) == 8 and peak == 1


def test_in_the_background_probes_start_at_most_once_per_gap(monkeypatch):
    """One at a time is not enough on its own: a probe takes ~0.1 s, so back to back
    they still drew 128 MB/s on 1 Nov. The gap spaces their starts."""
    t0 = time.monotonic()
    out, _ = _run_pass(monkeypatch, pipeline.ProbeGate(gap=0.2), n=5, hold=0.01)
    assert len(out) == 5 and time.monotonic() - t0 >= 0.8


def test_hurry_ignores_the_gap(monkeypatch):
    gate = pipeline.ProbeGate(gap=5.0)
    gate.hurry(seconds=30)
    t0 = time.monotonic()
    out, _ = _run_pass(monkeypatch, gate, n=12, hold=0.01)
    assert len(out) == 12 and time.monotonic() - t0 < 2


def test_hurry_runs_at_full_speed_even_while_paused(monkeypatch):
    gate = pipeline.ProbeGate()
    gate.pause()                                  # e.g. a preview still encoding
    gate.hurry(seconds=30)
    out, peak = _run_pass(monkeypatch, gate)
    assert len(out) == 24 and peak > 1


def test_paused_means_no_probes_until_resumed():
    gate = pipeline.ProbeGate()
    gate.pause()
    got = []
    t = threading.Thread(target=lambda: got.append(gate.acquire()))
    t.start()
    time.sleep(0.4)
    assert got == []                              # still waiting
    gate.resume()
    t.join(2)
    assert got == [True]
    gate.release()


def test_pauses_nest():
    gate = pipeline.ProbeGate()
    gate.pause(); gate.pause()                    # a dialog open while previews encode
    gate.resume()
    assert gate._limit() == 0
    gate.resume()
    assert gate._limit() == gate.background


def test_hurry_lapses():
    gate = pipeline.ProbeGate()
    gate.hurry(seconds=0.2)
    assert gate._limit() == gate.urgent_limit
    time.sleep(0.3)
    assert gate._limit() == gate.background


def test_a_superseded_pass_lets_its_waiting_workers_go(monkeypatch):
    """Paused and then replaced by a newer scan: probe_many must return, not leave
    its workers parked on the gate (each rescan would leak a dozen threads)."""
    gate = pipeline.ProbeGate()
    gate.pause()
    flag = {"stale": False}
    threading.Timer(0.3, lambda: flag.update(stale=True)).start()
    t0 = time.monotonic()
    out, _ = _run_pass(monkeypatch, gate, stale=lambda: flag["stale"])
    assert out == [] and time.monotonic() - t0 < 3
    assert gate._active == 0
