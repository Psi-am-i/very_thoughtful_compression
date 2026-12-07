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


# ── quit-hang regression (Simon, 7 Dec): probe_many queued EVERY file up front, and
# at interpreter shutdown concurrent.futures.thread._python_exit joins every
# ThreadPoolExecutor worker thread regardless of daemon status — which, with
# thousands of files still queued behind the gate's 1-per-gap background rate,
# drained the whole backlog (minutes) before the process could exit. Fixed two
# ways: ProbeGate.shutdown() makes every acquire() (waiting or still to come)
# return False at once, and probe_many's finally cancels the pool's own queue
# instead of draining it. Both proven here with a slow gate and a large backlog,
# using fakes — this must never call real ffprobe hundreds of times.
def _count_calls(monkeypatch):
    calls = {"n": 0}
    lock = threading.Lock()

    def fake_probe(path, ffprobe=None):
        with lock:
            calls["n"] += 1
        return MediaInfo(path=path, ok=True, vcodec="h264")

    monkeypatch.setattr(pipeline, "probe", fake_probe)
    return calls


def test_shutdown_lets_every_waiting_worker_go(monkeypatch):
    """ProbeGate.shutdown(): the same backstop as a superseded stale(), but for
    the case nothing told probe_many's own stale() the app was quitting."""
    gate = pipeline.ProbeGate()
    gate.pause()
    threading.Timer(0.3, gate.shutdown).start()
    t0 = time.monotonic()
    out, _ = _run_pass(monkeypatch, gate)
    assert out == [] and time.monotonic() - t0 < 3
    assert gate._active == 0


def test_shutdown_cancels_a_large_backlog_promptly(monkeypatch):
    """500 files behind a 1-probe-per-10s background rate. Closing the window
    (shutdown()) must return in well under the 5,000 s the old rate would have
    taken, and the queued files must never individually reach ffprobe — cancelled,
    not drained one at a time."""
    calls = _count_calls(monkeypatch)
    gate = pipeline.ProbeGate(gap=10.0)
    files = [Path(f"/x/{i}.mkv") for i in range(500)]
    threading.Timer(0.2, gate.shutdown).start()
    t0 = time.monotonic()
    out = list(pipeline.probe_many(RunConfig(src=Path("/x")), files, gate=gate))
    assert time.monotonic() - t0 < 3
    assert len(out) <= 1              # at most the one file that already held the gate's slot
    assert calls["n"] <= pipeline.PROBE_WORKERS


def test_stale_cancels_a_large_backlog_promptly(monkeypatch):
    """Same shape, but superseded via stale() (a rescan/new preview) rather than a
    shutdown — probe_many must notice and cancel the pool's queue itself, not just
    stop yielding while its workers keep running out the gate's rate underneath."""
    calls = _count_calls(monkeypatch)
    gate = pipeline.ProbeGate(gap=10.0)
    files = [Path(f"/x/{i}.mkv") for i in range(500)]
    flag = {"stale": False}
    threading.Timer(0.2, lambda: flag.update(stale=True)).start()
    t0 = time.monotonic()
    out = list(pipeline.probe_many(RunConfig(src=Path("/x")), files,
                                   stale=lambda: flag["stale"], gate=gate))
    assert time.monotonic() - t0 < 3
    assert len(out) <= 1
    assert calls["n"] <= pipeline.PROBE_WORKERS
